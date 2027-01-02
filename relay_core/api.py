"""Permission-checked Core endpoints. Provider sends remain a Hub concern."""
import re
import frappe
from relay_core.business_access import document_name
from relay_core import ai_features, features, locks
from relay_core.permissions import (require_access, readable_contact, contact_query, can_manage,
                                    can_configure, sees_all_teams)


def validate_reference(value, prefix):
    document_name(value)
    if prefix == 'CH':
        return
    pattern = r'TKT-[0-9]{5,12}' if prefix == 'TKT' else r'RELAY-' + prefix + r'-[0-9]{10}'
    if not re.fullmatch(pattern, value):
        frappe.throw('Invalid Relay record reference')


PAGE_MAX = 200


def page_size(limit, maximum=PAGE_MAX):
    """A requested page size: a whole number from 1 to `maximum`."""
    if isinstance(limit, bool) or not str(limit).isdigit() or not 1 <= int(limit) <= maximum:
        frappe.throw(f'Page size must be 1 to {maximum}')
    return int(limit)


def list_count(doctype, filters, or_filters=None):
    """The rows a `frappe.get_list` with these filters reads under the user's permissions, in one COUNT query."""
    return frappe.get_list(doctype, filters=filters, or_filters=or_filters, fields=[{'COUNT': 'name', 'as': 'rows'}],
                           order_by='')[0].rows


@frappe.whitelist(methods=["GET", "POST"])
def channel_settings(name):
    require_access()
    validate_reference(name, 'CH')
    doc = frappe.get_doc('Relay Channel', name)
    doc.check_permission('read')
    # Never expose Password fields or a provider endpoint to communication users.
    return {key: doc.get(key) for key in ('name', 'channel', 'account', 'enabled')}


@frappe.whitelist(methods=["POST"])
def update_channel(name, account, enabled=0):
    require_access(configure=True)
    validate_reference(name, 'CH')
    doc = frappe.get_doc('Relay Channel', name)
    doc.check_permission('write')
    if not isinstance(account, str) or not account.strip() or len(account.strip()) > 140 or any(ord(c) < 32 for c in account):
        frappe.throw('Account must be a non-empty name of at most 140 characters')
    if type(enabled) not in (str, int, bool) or str(enabled) not in ('0', '1', 'True', 'False'):
        frappe.throw('Enabled must be 0 or 1')
    doc.account = account.strip()
    doc.enabled = int(enabled in (1, True, '1', 'True'))
    doc.save()
    return channel_settings(name)


@frappe.whitelist(methods=["GET", "POST"])
def messages(contact, before=None, after=None, channel=None, limit=50, sender_endpoint=None, query='', since=None, with_total=0):
    """One page of a chat's messages; `with_total` adds `total`, the chat's messages that match the channel, endpoint and query."""
    require_access()
    if sum(bool(value) for value in (before, after, since)) > 1:
        frappe.throw('Use one history cursor at a time')
    validate_reference(contact, 'CON')
    for value, prefix in ((channel, 'CH'), (before, 'MSG'), (after, 'MSG'), (since, 'MSG')):
        if value is not None:
            validate_reference(value, prefix)
    if isinstance(limit, bool) or not isinstance(limit, (str, int)) or not str(limit).isdigit() or int(limit) < 1:
        frappe.throw('Limit must be a positive integer')
    limit = min(int(limit), PAGE_MAX)
    readable_contact(contact)
    filters = {'relay_contact': contact}
    if not isinstance(query, str) or len(query) > 200 or any(ord(c) < 32 for c in query):
        frappe.throw('Message search must contain at most 200 printable characters')
    if sender_endpoint is not None:
        if not isinstance(sender_endpoint, str) or not 1 <= len(sender_endpoint) <= 200 or any(ord(c)<32 for c in sender_endpoint):
            frappe.throw('Invalid conversation endpoint')
        filters['sender_endpoint'] = sender_endpoint
    if channel:
        filters['channel'] = channel
    from relay_core.timeline import page_query
    watermark = page_query(['name'], filters, 1, contact=contact, ingestion=True, search=query).run(as_dict=True) if not since else []
    rows = page_query(
        ['name', 'channel', 'content', 'direction', 'status', 'creation', 'sent_at', 'provider_context',
         'message_type', 'message_data', 'reactions', 'edited_at', 'transcript', 'transcript_status', 'delivery_error', 'provider_id', 'sender_endpoint', 'send_group', 'legacy_author',
         'relay_contact', 'business_doctype', 'business_name', 'source_key'],
        filters, limit+1, before, since or after, contact, ingestion=bool(since), search=query).run(as_dict=True)
    more = len(rows) > limit
    rows = rows[:limit]
    prefetched_origins = {row.name: {'source_key': row.pop('source_key', None), 'legacy_author': row.get('legacy_author')} for row in rows}
    channel_names = sorted({row.channel for row in rows if row.get('channel')})
    channels = {}
    if channel_names:
        if len(channel_names) == 1:
            channels[channel_names[0]] = frappe.get_doc('Relay Channel', channel_names[0])
            channels[channel_names[0]].check_permission('read')
        else:
            fetched = frappe.get_list(
                'Relay Channel',
                filters={'name': ['in', channel_names]},
                fields=['name', 'channel', 'label', 'title', 'address', 'enabled', 'account',
                        'mailbox_address', 'mailbox_aliases'],
                order_by='',
                limit_page_length=0,
            )
            channels = {row.name: row for row in fetched}
            missing = [ch for ch in channel_names if ch not in channels]
            for ch in missing:
                doc = frappe.get_doc('Relay Channel', ch)
                doc.check_permission('read')
                channels[ch] = doc
    from relay_core.message_display import add_senders, decorate_messages
    add_senders(decorate_messages(rows, channels), prefetched_origins=prefetched_origins)
    if not after and not since:
        rows.reverse()
    cursor = rows[-1].name if since and rows else since if since else watermark[0].name if watermark else 'RELAY-MSG-0000000000'
    page = {'items': rows, 'has_more': more, 'ingestion_cursor': cursor,
        'first': rows[0].name if rows else None, 'last': rows[-1].name if rows else None}
    if frappe.utils.cint(with_total):
        from relay_core.queue_counts import count
        page['total'] = count(page_query(['name'], filters, None, contact=contact, search=query))
    return page


@frappe.whitelist(methods=["GET"])
def contacts(query='', before=None, after=None, limit=50):
    """Permission-filtered, database searched keyset page; never counts all rows."""
    require_access()
    if not isinstance(query, str) or len(query) > 80 or any(ord(c) < 32 for c in query):
        frappe.throw('Search must contain at most 80 printable characters')
    if before and after:
        frappe.throw('Use one contact cursor at a time')
    for cursor in (before, after):
        if cursor is not None:
            validate_reference(cursor, 'CON')
    if isinstance(limit, bool) or not isinstance(limit, (str, int)) or not str(limit).isdigit() or int(limit) < 1:
        frappe.throw('Limit must be a positive integer')
    limit = min(int(limit), 50)
    filters = {}
    if before or after:
        filters['name'] = ['<' if before else '>', before or after]
    # Escape LIKE metacharacters, then allow gaps between literal characters.
    # This is subsequence matching, not typo correction. Values remain bound by Frappe.
    needle = query.strip()
    pattern = '%' + '%'.join('\\' + c if c in '%_\\' else c for c in needle) + '%'
    options = dict(filters=filters, fields=['name', 'contact', 'display_name'],
                   order_by='name desc' if before else 'name asc', limit=limit + 1)
    if needle:
        options['or_filters'] = [[field, 'like', pattern] for field in ('display_name', 'name')]
    from pypika.terms import LiteralValue
    search = frappe.qb.get_query('Relay Contact', ignore_permissions=False, **options)
    scope = contact_query()
    if scope:
        search = search.where(LiteralValue('(' + scope + ')'))
    rows = search.run(as_dict=True)
    more = len(rows) > limit
    rows = rows[:limit]
    if before:
        rows.reverse()
    from relay_core.endpoint_labels import contact_titles
    renamed = contact_titles({row['name']: row.get('display_name') for row in rows})
    items = [dict(row, id=row['name'], **({'display_name': renamed[row['name']]} if row['name'] in renamed else {})) for row in rows]
    return {'items': items,
            'previous': {'before': items[0]['id']} if items and (more if before else bool(after)) else None,
            'next': {'after': items[-1]['id']} if items and (bool(before) if before else more) else None}


@frappe.whitelist(methods=['GET'])
def business_types():
    require_access()
    from relay_core.business_access import allowed_types
    return sorted(allowed_types())


@frappe.whitelist(methods=['GET'])
def business_records(doctype, query=''):
    require_access()
    if not isinstance(doctype, str) or not isinstance(query, str) or len(query)>80:
        frappe.throw('Invalid record search')
    from relay_core.business_access import enabled_business_types
    if doctype not in enabled_business_types():
        frappe.throw('Business type is not configured', frappe.PermissionError)
    from relay_core.business_inbox import check_type
    from relay_core.business_groups import title_field
    check_type(doctype)
    field = title_field(doctype)
    pattern = '%' + query.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
    from pypika.terms import LiteralValue
    from relay_core.team_access import covered_query
    qb = frappe.qb.get_query(doctype, fields=list(dict.fromkeys(['name', field])),
        or_filters=[['name', 'like', pattern], [field, 'like', pattern]], order_by='name asc', limit=30)
    covered = covered_query(doctype, frappe.session.user)
    if covered is not None:
        qb = qb.where(LiteralValue(f'`tab{doctype}`.name IN ({covered})'))
    rows = qb.run(as_dict=True)
    return [frappe._dict(name=row.name, value=row.name, label=row.get(field) or row.name, description='') for row in rows]


@frappe.whitelist(methods=['GET'])
def message_context(message, channel=None):
    require_access();validate_reference(message,'MSG')
    doc=frappe.get_doc('Relay Message',message);doc.check_permission('read');readable_contact(doc.relay_contact)
    frappe.get_doc('Relay Channel',doc.channel).check_permission('read')
    if channel and channel != doc.channel:
        frappe.throw('Message belongs to another channel')
    earlier=messages(doc.relay_contact,before=message,limit=25,channel=channel)
    later=messages(doc.relay_contact,after=message,limit=25,channel=channel)
    fields=['name','channel','content','direction','status','creation','sent_at','provider_context','message_type','message_data','reactions','edited_at','transcript','transcript_status','delivery_error','provider_id','sender_endpoint','send_group','legacy_author']
    row={key:doc.get(key) for key in fields}
    from relay_core.message_display import add_senders, decorate_messages
    add_senders(decorate_messages([row], {doc.channel: frappe.get_doc('Relay Channel', doc.channel)}))
    return {'contact':doc.relay_contact,'items':earlier['items']+[row]+later['items'],'first':earlier['first'] or message,'has_more':earlier['has_more'],'has_newer':later['has_more'],'last':later['last'] or message,'anchor':message}


@frappe.whitelist(methods=['GET'])
def quoted_message(message):
    """Resolve only the source message's original channel/conversation quote."""
    from relay_core.automation.provenance import context_of
    from relay_core.message_updates import provider_key
    require_access(); validate_reference(message, 'MSG')
    source = frappe.get_doc('Relay Message', message)
    source.check_permission('read'); readable_contact(source.relay_contact)
    frappe.get_doc('Relay Channel', source.channel).check_permission('read')
    reference = context_of(source).get('reply_to_message_id')
    if not reference:
        return {'message': None}
    key = provider_key(source.channel, source.sender_endpoint, str(reference))
    name = frappe.db.get_value('Relay Message', {'provider_message_key': key, 'relay_contact': source.relay_contact}, 'name')
    if name:
        frappe.get_doc('Relay Message', name).check_permission('read')
    return {'message': name}


@frappe.whitelist(methods=['GET'])
def message_snapshots(contact, names):
    """Refresh visible edits, reactions and delivery states without moving history."""
    require_access(); readable_contact(contact)
    names=frappe.parse_json(names) if isinstance(names,str) else names
    if not isinstance(names,list) or len(names)>50:frappe.throw('Refresh at most 50 messages')
    for name in names:validate_reference(name,'MSG')
    rows=frappe.get_list('Relay Message',filters={'relay_contact':contact,'name':['in',names]},
        fields=['name','relay_contact','business_doctype','business_name','channel','content','direction','status','creation','sent_at','provider_context',
                'message_type','message_data','reactions','edited_at','transcript','transcript_status','delivery_error','provider_id','sender_endpoint','send_group','legacy_author','source_key'],
        order_by='',page_length=50)
    prefetched_origins = {row.name: {'source_key': row.pop('source_key', None), 'legacy_author': row.get('legacy_author')} for row in rows}
    distinct_channels = sorted({row.channel for row in rows if row.get('channel')})
    channels = {}
    if distinct_channels:
        if len(distinct_channels) == 1:
            doc = frappe.get_doc('Relay Channel', distinct_channels[0])
            doc.check_permission('read')
            channels[distinct_channels[0]] = doc
        else:
            fetched = frappe.get_list(
                'Relay Channel',
                filters={'name': ['in', distinct_channels]},
                fields=['name', 'channel', 'label', 'title', 'address', 'enabled', 'account',
                        'mailbox_address', 'mailbox_aliases'],
                order_by='',
                limit_page_length=0,
            )
            channels = {row.name: row for row in fetched}
            for ch in distinct_channels:
                if ch not in channels:
                    doc = frappe.get_doc('Relay Channel', ch)
                    doc.check_permission('read')
                    channels[ch] = doc
    from relay_core.message_display import add_senders, decorate_messages
    add_senders(decorate_messages(rows, channels), prefetched_origins=prefetched_origins)
    return {'items':rows}


@frappe.whitelist(methods=['GET'])
def capabilities():
    require_access()
    from relay_core.channels import SUPPORTED_CHANNELS, catalog, enabled
    channels=enabled()
    manage=can_manage()
    from relay_core.hub_channels import site_channels_by_medium
    enabled_names=[item.name for item in channels]
    all_accounts=site_channels_by_medium()
    numbers={medium:all_accounts.get(medium, []) for medium in enabled_names}
    enabled_features={item.name:item.get_features() for item in channels}
    teams=False
    from relay_core.contact_import import allowed as contact_transfer_allowed
    from relay_core.file_limits import get_max_bytes
    from relay_core.onboarding.progress import capability as onboarding
    return {'onboarding':onboarding(), 'contact_transfer': contact_transfer_allowed(frappe.session.user, frappe.get_roles()), 'manage':manage, 'teams':manage and teams, 'teams_enabled':teams, 'folders':features.is_enabled('folders'),
            'billing':frappe.has_permission('Relay WhatsApp Billing Month', 'read'),
            'multi_team':sees_all_teams(), 'configure':can_configure(),
            'ai':ai_features.is_enabled(),
            'skills':ai_features.is_enabled() and frappe.has_permission('Relay AI Skill', 'write'),
            'knowledge':frappe.has_permission('Relay AI Playbook', 'write'),
            'persona':frappe.has_permission('Relay AI Persona', 'write'),
            'events':frappe.has_permission('Relay AI Event', 'write'),
            'business_events':frappe.has_permission('Relay Business Event Rule', 'write'),
            'flows':manage and features.is_enabled('flows'),
            'enabled_channels':enabled_names,
            'supported_channels':list(SUPPORTED_CHANNELS),
            'channel_catalog':catalog(accounts_by_medium=all_accounts, features_by_medium=enabled_features),
            'max_file_bytes':get_max_bytes(),
            'channels':enabled_features,
            'whatsapp_numbers':numbers.get('WhatsApp',[]),
            'inbox_channels':[dict(row,medium=medium) for medium,rows in numbers.items() for row in rows]}


@frappe.whitelist(methods=['GET'])
def conversation_channels(contact):
    """Bounded verified channel metadata, independent of the loaded history page."""
    require_access()
    validate_reference(contact, 'CON')
    readable_contact(contact)
    endpoints = frappe.get_all('Relay Contact Endpoint',
        filters={'relay_contact': contact, 'verified': 1}, fields=['channel'],
        group_by='channel', limit_page_length=100)
    names = [row.channel for row in endpoints]
    if not names:
        return {'items': []}
    channels = frappe.get_list('Relay Channel', filters={'name': ['in', names], 'enabled': 1},
        fields=['name', 'channel'], order_by='channel asc', limit_page_length=100)
    if not channels:
        return {'items': []}
    ch_names = [row.name for row in channels]
    from pypika.functions import Count
    from relay_core.inbox import _unread_query
    msg = frappe.qb.DocType('Relay Message')
    unseen = _unread_query(['channel'], contact).where(msg.channel.isin(ch_names)).as_('unseen')
    unread_by_ch = {ch: int(cnt) for ch, cnt in frappe.qb.from_(unseen).select(unseen.channel, Count('*')).groupby(unseen.channel).run()}
    translation_channels = set()
    if frappe.conf.get('relay_automation_enabled') and ai_features.is_enabled():
        translation_channels = set(frappe.get_all(
            'Relay Automation Policy',
            filters={'channel': ['in', ch_names], 'enabled': 1, 'allow_translation': 1},
            pluck='channel',
            order_by='',
            limit_page_length=100,
        ))
    return {'items': [{'value': row.name, 'label': row.channel, 'unread': unread_by_ch.get(row.name, 0),
                       'translation_enabled': row.name in translation_channels} for row in channels]}


@frappe.whitelist(methods=['GET'])
def contact_details(contact):
    """Read permitted business links and channel endpoint provenance for a Contact."""
    require_access()
    from relay_core.business_access import require_person
    require_person(contact)
    person = frappe.get_doc('Contact', contact)
    relay = frappe.db.get_value('Relay Contact', {'contact': contact}, 'name')
    # A visible conversation shows its contact's name and phone without Contact read.
    if relay:
        readable_contact(relay)
    from relay_core.business_access import readable_links
    from relay_core.business_types import type_label
    links = [{'doctype': doctype, 'doctype_label': type_label(doctype), 'name': name}
             for doctype, name in readable_links([(row.link_doctype, row.link_name) for row in person.links])]
    endpoints, primary = [], None
    if relay:
        from relay_core.business_access import primary_record
        primary = primary_record(relay)
        rows = frappe.get_all('Relay Contact Endpoint', filters={'relay_contact': relay},
                             fields=['name', 'channel', 'endpoint', 'verified', 'creation', 'modified'],
                             order_by='', limit_page_length=100)
        from relay_core.business_access import _is_real_db
        if rows and _is_real_db():
            distinct_ch = sorted({getattr(row, 'channel', None) for row in rows if getattr(row, 'channel', None)})
            readable_channels = dict(frappe.get_list(
                'Relay Channel', filters={'name': ['in', distinct_ch]},
                fields=['name', 'channel'], as_list=True, order_by='', limit_page_length=100,
            )) if distinct_ch else {}
            for row in rows:
                provider = readable_channels.get(row.channel)
                if provider is not None:
                    row.provider = provider
                    endpoints.append(row)
        else:
            for row in rows:
                channel = frappe.get_doc('Relay Channel', row.channel)
                if channel.has_permission('read'):
                    row.provider = channel.channel
                    endpoints.append(row)
        from relay_core.endpoint_labels import telegram_labels
        labels = telegram_labels([(row.channel, row.endpoint) for row in endpoints if row.provider == 'Telegram'])
        for row in endpoints:
            if row.provider == 'Telegram':
                row.endpoint_label = labels.get((row.channel, row.endpoint), '')
    from relay_core.contacts import can_manage_links
    can_edit_links = bool(person.has_permission('write') or can_manage_links(person.name))
    return {'name': person.name, 'label': person.full_name or person.name,
            'phone': person.mobile_no or person.phone or '', 'relay_contact': relay,
            'links': links, 'primary': primary, 'endpoints': endpoints,
            'can_edit_links': can_edit_links, 'can_set_primary': can_edit_links and bool(relay)}


@frappe.whitelist(methods=['GET'])
def channel_options():
    """Safe local channel readiness; provider receipt health lives in Activity."""
    require_access()
    from relay_core.settings import value
    rows = frappe.get_list('Relay Channel', filters={'account': value('relay_hub_account')},
        fields=['name', 'channel', 'enabled', 'label', 'address', 'is_default'], order_by='channel asc', page_length=100)
    return {'items': rows}


@frappe.whitelist(methods=['GET'])
def contact_directory(query='', after=None, business_type=None, business_name=None, unlinked=0, limit=30, with_total=0):
    """Contacts by name, `limit` per page; `business_type` keeps the contacts linked to a record of that type.
    `with_total` adds `total`, the contacts that match on every page."""
    require_access()
    limit = page_size(limit)
    if after is not None and (not isinstance(after, str) or len(after) > 140):
        frappe.throw('Invalid contact search')
    filters, or_filters = contact_filters(query, business_type, business_name, unlinked)
    from relay_core.business_access import people_query
    page = {}
    if frappe.utils.cint(with_total):
        from relay_core.queue_counts import count
        page['total'] = count(people_query(filters=filters, or_filters=or_filters, fields=['name'], order_by='', distinct=True))
    rows = people_query(filters=[['Contact', 'name', '>', after], *filters] if after else filters, or_filters=or_filters,
        fields=['name', 'full_name', 'mobile_no'], order_by='name asc', limit=limit + 1, distinct=True).run(as_dict=True)
    return {'items': rows[:limit], 'next': rows[limit - 1].name if len(rows) > limit else None, **page}


def contact_filters(query='', business_type=None, business_name=None, unlinked=0):
    """The Contacts list filters as people_query `filters` and `or_filters`, checked against the user's access."""
    if not isinstance(query, str) or len(query) > 80:
        frappe.throw('Invalid contact search')
    if business_type and business_type not in business_types():
        frappe.throw('Business type is not accessible', frappe.PermissionError)
    if str(unlinked) not in ('0', '1'):
        frappe.throw('Invalid contact filter')
    if business_name:
        if not isinstance(business_name, str) or len(business_name) > 140:
            frappe.throw('Invalid business record')
        if not business_type:
            frappe.throw('Choose a business type first')
        from relay_core.business_access import business_document
        business_document(business_type, business_name)
    filters, or_filters = [], []
    if query.strip():
        pattern = '%' + query.strip().replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        or_filters = [['Contact', field, 'like', pattern] for field in ('name', 'full_name', 'mobile_no', 'phone', 'email_id')]
    if business_type:
        filters.append(['Dynamic Link', 'link_doctype', '=', business_type])
    if business_name:
        filters.append(['Dynamic Link', 'link_name', '=', business_name])
    if str(unlinked) == '1':
        from relay_core.contacts import unlinked_people
        filters.append(unlinked_people())
    return filters, or_filters


@frappe.whitelist(methods=['GET'])
def contact_profile(contact):
    require_access()
    doc, person = readable_contact(contact)
    from relay_core.business_access import candidates, primary_record, readable_links
    from relay_core.contacts import contact_emails
    links = candidates(doc.name)
    readable = readable_links(links)
    email = person.email_id or contact_emails([person.name]).get(person.name, '')
    from relay_core.endpoint_labels import contact_titles
    display_name = contact_titles({doc.name: doc.display_name}).get(doc.name) or doc.display_name
    return {'name': doc.name, 'display_name': display_name, 'contact': doc.contact,
            'primary': primary_record(doc.name, links), 'link_count': len(readable),
            'phone': (person.mobile_no or person.phone or '').strip(), 'email': email}


@frappe.whitelist(methods=['GET'])
def contact_preferences(contact, business_doctype, business_name):
    require_access()
    from relay_core.conversation_start import business_contact
    business_contact(contact, business_doctype, business_name)
    return {'items': frappe.get_list('Relay Channel Preference', filters={
        'contact': contact, 'business_doctype': business_doctype, 'business_name': business_name},
        fields=['name', 'endpoint', 'consent', 'priority'], order_by='priority asc, name asc', page_length=100)}


@frappe.whitelist(methods=['POST'])
def save_contact_preference(contact, business_doctype, business_name, endpoint, consent, priority=10):
    document_name(endpoint)
    require_access(configure=True)
    from relay_core.conversation_start import business_contact
    from relay_core.channel_preferences import scope_key
    business_contact(contact, business_doctype, business_name)
    binding = frappe.get_doc('Relay Contact Endpoint', endpoint)
    readable_contact(binding.relay_contact)
    frappe.get_doc('Relay Channel', binding.channel).check_permission('read')
    if frappe.db.get_value('Relay Contact', binding.relay_contact, 'contact') != contact:
        frappe.throw('Endpoint does not belong to this person', frappe.PermissionError)
    if consent not in ('Granted', 'Denied') or not str(priority).isdigit() or not 1 <= int(priority) <= 100:
        frappe.throw('Choose consent and a priority from 1 to 100')
    if consent == 'Granted' and not binding.verified:
        frappe.throw('Review the revoked identity before granting consent')
    scope = scope_key(contact, business_doctype, business_name)
    with locks.lock('relay-preference:' + scope, timeout=10):
        name = frappe.db.get_value('Relay Channel Preference', {'scope_key': scope, 'endpoint': endpoint}, 'name')
        doc = frappe.get_doc('Relay Channel Preference', name) if name else frappe.new_doc('Relay Channel Preference')
        doc.update(dict(contact=contact, business_doctype=business_doctype, business_name=business_name,
                        endpoint=endpoint, consent=consent, priority=int(priority)))
        doc.save()
    return {'name': doc.name, 'endpoint': doc.endpoint, 'consent': doc.consent, 'priority': doc.priority}


@frappe.whitelist(methods=['GET'])
def preview_document(doctype, name, action):
    """Filled template text, PDF file name and recipient contacts of a Relay Document Action."""
    from relay_core.document_actions import preview
    return preview(doctype, name, action)


@frappe.whitelist(methods=['POST'])
def send_document(doctype, name, action, contacts=None, request_key=None):
    """Send a Relay Document Action for one document: its template, variables and PDF.

    `contacts` (optional) is a list of Contact names of the business record; the default is the
    action's recipients. Repeating a `request_key` returns the earlier sends instead of sending again."""
    from relay_core.document_actions import send
    return send(doctype, name, action, contacts, request_key)
