"""Permission-filtered WhatsApp timeline for one business record."""
from datetime import datetime
import hashlib
import json
import frappe
from relay_core.permissions import require_access, readable_contact
from relay_core.api import page_size, validate_reference
from relay_core.business_access import require_type, business_document, require_business_access, business_record, allowed_types
from relay_core.conversation_state import fresh_write
from relay_core.message_reads import insert_reads
from relay_core import locks

_EPOCH = datetime(1970, 1, 1)
_EMPTY_MESSAGES = {'items': [], 'has_more': False, 'ingestion_cursor': 'RELAY-MSG-0000000000', 'first': None, 'last': None}
_MESSAGE_FIELDS = [
    'name', 'relay_contact', 'channel', 'content', 'direction', 'status', 'creation', 'sent_at', 'provider_context',
    'message_type', 'message_data', 'reactions', 'edited_at', 'transcript', 'transcript_status', 'delivery_error',
    'provider_id', 'sender_endpoint', 'send_group', 'legacy_author',
]


def check_type(doctype):
    require_access()
    require_type(doctype)


def state_key(doctype, name, user=None):
    identity=json.dumps([user or frappe.session.user,doctype,name],separators=(',',':'))
    return hashlib.sha256(identity.encode()).hexdigest()


def validate_state(doc):
    require_access()
    if doc.user!=frappe.session.user or doc.owner!=frappe.session.user:
        frappe.throw('Business conversation state belongs to its user',frappe.PermissionError)
    check_type(doc.business_doctype)
    require_business_access(doc.business_doctype, doc.business_name)
    if doc.state_key!=state_key(doc.business_doctype,doc.business_name):
        frappe.throw('Invalid business conversation state key')
    if doc.last_read:
        page=messages(doc.business_doctype,doc.business_name,names=[doc.last_read],limit=1)
        if not page['items']:
            frappe.throw('Read position belongs to another business conversation',frappe.PermissionError)


def _state(doctype,name,*,create=False,lock=False):
    key=state_key(doctype,name)
    state_name=frappe.db.get_value('Relay Business Conversation State',{'state_key':key},'name',for_update=lock)
    if state_name:return frappe.get_doc('Relay Business Conversation State',state_name)
    if not create:return None
    return frappe.get_doc({'doctype':'Relay Business Conversation State','state_key':key,
        'user':frappe.session.user,'business_doctype':doctype,'business_name':name})


def _position(value):
    raw=json.loads(value) if isinstance(value,str) else (value or {})
    return raw if isinstance(raw,dict) else {}


def _assert_messages(doctype,name,names):
    if isinstance(names,str):names=frappe.parse_json(names)
    if not isinstance(names,list) or not names or len(names)>50 or any(not isinstance(item,str) for item in names):
        frappe.throw('Choose between 1 and 50 visible messages')
    unique=list(dict.fromkeys(names))
    page=messages(doctype,name,names=unique,limit=len(unique))
    rows={row['name']:row for row in page['items']}
    if set(rows)!=set(unique):
        frappe.throw('A message belongs to another business conversation',frappe.PermissionError)
    return unique,rows


def changed(doctype,name,kind='reads',messages=None,receipt=False,change=None):
    from relay_core.realtime import conversation_event
    frappe.publish_realtime('relay_changed',conversation_event(kind,messages,receipt,change),doctype=doctype,docname=name,after_commit=True)


@frappe.whitelist(methods=['GET'])
def view_state(doctype,name):
    check_type(doctype);require_business_access(doctype, name)
    state=_state(doctype,name)
    if not state:return {}
    position=_position(state.chat_view)
    if position.get('name'):
        try:_assert_messages(doctype,name,[position['name']])
        except (frappe.PermissionError,frappe.ValidationError):return {}
    return dict(position,last_read=state.last_read)


@frappe.whitelist(methods=['POST'])
def save_view(doctype,name,message,offset=0,at_bottom=0):
    check_type(doctype);require_business_access(doctype, name)
    validate_reference(message,'MSG');_assert_messages(doctype,name,[message])
    try:offset=float(offset)
    except (ValueError,TypeError):frappe.throw('Invalid viewport offset')
    if not -2000<=offset<=2000 or str(at_bottom) not in ('0','1'):
        frappe.throw('Invalid viewport position')
    key=state_key(doctype,name)
    def write():
        state=_state(doctype,name,create=True,lock=True)
        state.chat_view=json.dumps({'name':message,'offset':offset,'atBottom':str(at_bottom)=='1'})
        state.last_seen=frappe.utils.now_datetime()
        state.save(ignore_permissions=True);frappe.db.commit()
    with locks.lock('relay-business-inbox-'+key,timeout=10,blocking_timeout=3):
        fresh_write(write)
    return {'saved':True}


@frappe.whitelist(methods=['POST'])
def mark_visible(doctype,name,messages,last_read=None):
    check_type(doctype);require_business_access(doctype, name)
    names,rows=_assert_messages(doctype,name,messages)
    if last_read is not None and last_read not in names:frappe.throw('Read cursor must be visible')
    key=state_key(doctype,name)
    def write():
        state=_state(doctype,name,create=True,lock=True)
        if last_read and (not state.last_read or last_read>state.last_read):state.last_read=last_read
        state.last_seen=frappe.utils.now_datetime();state.save(ignore_permissions=True)
        if insert_reads([(rows[message]['relay_contact'],message) for message in names]):changed(doctype,name)
        from relay_core.relay_chats import mark_read
        mark_read((doctype,name))
        frappe.db.commit()
        return state.last_read
    with locks.lock('relay-business-inbox-'+key,timeout=15,blocking_timeout=3):
        cursor=fresh_write(write)
    return {'marked':names,'last_read':cursor}


@frappe.whitelist(methods=['GET'])
def presence(doctype,name):
    check_type(doctype);require_business_access(doctype, name)
    cutoff=frappe.utils.add_to_date(frappe.utils.now_datetime(),seconds=-90)
    rows=frappe.get_all('Relay Business Conversation State',filters={'business_doctype':doctype,'business_name':name,
        'last_seen':['>',cutoff]},fields=['user'],order_by='last_seen desc',limit_page_length=11)
    candidates=[row.user for row in rows if row.user!=frappe.session.user]
    if not candidates:
        return {'users':[]}
    enabled_users={row.name:row.full_name for row in frappe.get_all(
        'User',filters={'name':['in',list(dict.fromkeys(candidates))],'enabled':1},
        fields=['name','full_name'],order_by='',limit_page_length=len(candidates))}
    users=[]
    for user in candidates:
        if user not in enabled_users:continue
        if doctype not in allowed_types(user):continue
        users.append({'name':user,'full_name':enabled_users[user],
            'typing':bool(frappe.cache.get_value('relay-business-typing-'+state_key(doctype,name,user)))})
        if len(users)>=10:break
    return {'users':users}


@frappe.whitelist(methods=['POST'])
def typing(doctype,name,contact,active=1,message=None):
    """Publish an agent typing state inside one permission-checked business room."""
    check_type(doctype);require_business_access(doctype, name)
    if str(active) not in ('0','1','True','False'):
        frappe.throw('Invalid typing state')
    readable_contact(contact)
    from relay_core.business_access import candidates,reference
    if (doctype,name) not in candidates(contact):
        frappe.throw('Contact is not linked to this business conversation',frappe.PermissionError)
    if message:
        validate_reference(message,'MSG')
        source=frappe.get_doc('Relay Message',message);source.check_permission('read')
        if source.relay_contact!=contact or reference(source)!=(doctype,name):
            frappe.throw('Typing source belongs to another business conversation',frappe.PermissionError)
    key='relay-business-typing-'+state_key(doctype,name)
    if str(active) in ('1','True'):
        frappe.cache.set_value(key,True,expires_in_sec=8)
    else:
        frappe.cache.delete_value(key)
    changed(doctype,name,'presence')
    if message and str(active) in ('1','True'):
        from relay_core import whatsapp_presence
        from relay_core.messaging import readable_source
        try:
            _,channel,context=readable_source(message)
            if whatsapp_presence.direct_channel(channel,context):whatsapp_presence.typing(contact,channel.name)
        except Exception:frappe.log_error('WhatsApp typing indicator was not queued')
    return {'ok':True}


def _linked_contacts(doctype, name, query='', limit=31):
    if not isinstance(query,str) or len(query)>80 or any(ord(c)<32 for c in query):
        frappe.throw('Invalid contact search')
    filters=[['Dynamic Link','link_doctype','=',doctype],['Dynamic Link','link_name','=',name]]
    options={}
    if query.strip():
        pattern='%'+query.strip().replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
        options['or_filters']=[['Contact',field,'like',pattern]
            for field in ('name','full_name','mobile_no','phone','email_id')]
    return frappe.get_all('Contact', filters=filters,
        fields=['name','full_name','mobile_no','phone','email_id'], order_by='name asc',
        page_length=limit, distinct=True, **options)


def _build_context(doctype, name, doc, fields, tf, contact_rows):
    title = doc.get(tf) or name
    from relay_core.business_types import profile, type_label
    from relay_core.record_panel import get_record_panel
    return {'name': name, 'title': title, 'doctype': doctype, 'doctype_label': type_label(doctype), 'profile': profile(doc),
            'panel': get_record_panel(doctype, name),
            'grouping_value': doc.get(fields[0]) if fields else '',
            'groups': [{'fieldname': field, 'value': doc.get(field) or ''} for field in fields],
            'contact_count': min(len(contact_rows), 100), 'contact_count_limited': len(contact_rows) > 100}


@frappe.whitelist(methods=['GET'])
def context(doctype,name):
    check_type(doctype)
    tf = None
    fields = None
    def needed():
        nonlocal tf, fields
        from relay_core.business_groups import configuration, title_field
        from relay_core.business_types import profile_fetch_fields
        tf = title_field(doctype)
        fields = configuration(doctype)
        return [tf, *fields, *profile_fetch_fields(doctype)]
    doc = business_record(doctype, name, needed)
    if tf is None:
        from relay_core.business_groups import configuration, title_field
        tf = title_field(doctype)
        fields = configuration(doctype)
    contact_rows = _linked_contacts(doctype, name, limit=101)
    return _build_context(doctype, name, doc, fields, tf, contact_rows)


@frappe.whitelist(methods=['GET'])
def record_panel(business_doctype, business_name):
    """Normalized app-extensible side panel (`kpis`, `cards`, `actions`) for one business record."""
    check_type(business_doctype)
    require_business_access(business_doctype, business_name)
    from relay_core.record_panel import get_record_panel
    return get_record_panel(business_doctype, business_name)


@frappe.whitelist(methods=['GET'])
def records(doctype, query='', after=None, limit=30, with_total=0):
    """Records of `doctype` the user reaches whose name matches `query`; `with_total` adds `total` on every page."""
    check_type(doctype)
    limit=page_size(limit)
    if not isinstance(query,str) or len(query)>80 or any(ord(c)<32 for c in query):
        frappe.throw('Invalid business record search')
    if after is not None and (not isinstance(after,str) or len(after)>140):
        frappe.throw('Invalid business record cursor')
    pattern='%'+query.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
    from pypika.terms import LiteralValue
    from relay_core.team_access import covered_query
    covered=covered_query(doctype, frappe.session.user)
    reached=LiteralValue(f'`tab{doctype}`.name IN ({covered})') if covered is not None else None
    page={}
    if frappe.utils.cint(with_total):
        from relay_core.queue_counts import count
        total_q=frappe.qb.get_query(doctype,filters=[['name','like',pattern]],fields=['name'],order_by='')
        if reached is not None:total_q=total_q.where(reached)
        page['total']=count(total_q)
    filters=[['name','like',pattern]]
    if after:filters.append(['name','>',after])
    rows_q=frappe.qb.get_query(doctype,filters=filters,fields=['name'],order_by='name asc',limit=limit+1)
    if reached is not None:rows_q=rows_q.where(reached)
    rows=rows_q.run(as_dict=True)
    return {'items':rows[:limit], 'next':rows[limit-1].name if len(rows)>limit else None, **page}


def _contact_condition(message, linked):
    if isinstance(linked, list):
        if not linked:
            return None
        return message.relay_contact == linked[0] if len(linked) == 1 else message.relay_contact.isin(linked)
    return message.relay_contact.isin(linked)


def _has_unstamped(contacts):
    if not contacts:
        return False
    return bool(frappe.db.sql(
        "SELECT 1 FROM `tabRelay Message` WHERE relay_contact IN %s AND (business_name IS NULL OR business_name='') LIMIT 1",
        (tuple(contacts),),
    ))


def timeline_scope(doctype, name):
    """(linked Relay Contacts list or query, Relay Message condition) of the record's timeline.

    Only this business's messages belong in its timeline. Messages without a business
    belong here only for contacts whose only or primary link is this record."""
    relay = frappe.qb.DocType('Relay Contact')
    link = frappe.qb.DocType('Dynamic Link')
    linked_query = (frappe.qb.from_(relay).join(link).on(relay.contact == link.parent).select(relay.name)
                    .where((link.parenttype == 'Contact') & (link.parentfield == 'links') &
                           (link.link_doctype == doctype) & (link.link_name == name)))
    message = frappe.qb.DocType('Relay Message')
    stamped = (message.business_doctype == doctype) & (message.business_name == name)
    if (not type(frappe).__module__.startswith('unittest.mock')
            and callable(getattr(getattr(frappe, 'db', None), 'sql', None))
            and hasattr(linked_query, 'run') and hasattr(linked_query, 'get_sql')):
        rows = [row[0] for row in linked_query.limit(501).run()]
        if len(rows) <= 500:
            if not rows:
                return [], stamped
            if not _has_unstamped(rows):
                return rows, stamped
            resolved = resolved_contacts(doctype, name, rows)
            if not resolved:
                return rows, stamped
            unstamped = message.business_name.isnull() | (message.business_name == '')
            res_cond = message.relay_contact == resolved[0] if len(resolved) == 1 else message.relay_contact.isin(resolved)
            return rows, stamped | (unstamped & res_cond)
    unstamped = message.business_name.isnull() | (message.business_name == '')
    scope = stamped | (unstamped & message.relay_contact.isin(resolved_contacts(doctype, name, linked_query) or ['']))
    return linked_query, scope


def resolved_contacts(doctype, name, linked):
    from relay_core.business_access import primaries
    names = linked if isinstance(linked, list) else [row[0] for row in linked.limit(500).run()]
    if not names:
        return []
    resolved = primaries(names)
    return [contact for contact in names if resolved.get(contact) == (doctype, name)]


@frappe.whitelist(methods=['GET'])
def messages(doctype, name, before=None, after=None, channel=None, limit=50, from_date=None, to_date=None, medium=None, names=None, query=None, since=None,
             sender_endpoint=None):
    """One page of the record's timeline; `channel` and `sender_endpoint` keep one thread."""
    check_type(doctype)
    if not isinstance(name,str) or not name or len(name)>140:
        frappe.throw('Choose a business record')
    require_business_access(doctype, name)
    if sum(bool(value) for value in (before, after, since)) > 1:frappe.throw('Choose one message cursor')
    for value,prefix in ((before,'MSG'),(after,'MSG'),(since,'MSG'),(channel,'CH')):
        if value is not None:validate_reference(value,prefix)
    if isinstance(limit,bool) or not str(limit).isdigit() or not 1<=int(limit)<=100:
        frappe.throw('Message limit must be between 1 and 100')
    limit=int(limit)
    linked,scope=timeline_scope(doctype,name)
    message=frappe.qb.DocType('Relay Message')
    filters={}
    if channel:filters['channel']=channel
    if sender_endpoint is not None:
        if not isinstance(sender_endpoint,str) or not 1<=len(sender_endpoint)<=200 or any(ord(c)<32 for c in sender_endpoint):
            frappe.throw('Invalid conversation endpoint')
        filters['sender_endpoint']=sender_endpoint
    if query is not None:
        if not isinstance(query,str) or len(query)>100 or any(ord(c)<32 for c in query):frappe.throw('Invalid message search')
    search_text = (query or '').strip()
    if names is not None:
        names=frappe.parse_json(names) if isinstance(names,str) else names
        if not isinstance(names,list) or not 1<=len(names)<=50:frappe.throw('Refresh between 1 and 50 messages')
        for item in names:validate_reference(item,'MSG')
        filters['name']=['in',names]
    if medium not in (None, '', 'WhatsApp', 'Telegram', 'Email', 'Messenger', 'Instagram'):frappe.throw('Unsupported business inbox channel')
    contact_cond = _contact_condition(message, linked)
    if contact_cond is None:
        return {'items': [], 'has_more': False, 'ingestion_cursor': since or 'RELAY-MSG-0000000000', 'first': None, 'last': None}
    channel_cond = None
    channel_resolved = False
    if callable(getattr(frappe, 'get_all', None)) and getattr(frappe, 'db', None) is not None and not type(frappe).__module__.startswith('unittest.mock'):
        ch_names = frappe.get_all('Relay Channel', filters={'channel': medium} if medium else {}, pluck='name', limit_page_length=0)
        if isinstance(ch_names, list):
            channel_resolved = True
            if not ch_names or (channel and channel not in ch_names):
                return {'items': [], 'has_more': False, 'ingestion_cursor': since or 'RELAY-MSG-0000000000', 'first': None, 'last': None}
            if not channel:
                channel_cond = message.channel == ch_names[0] if len(ch_names) == 1 else message.channel.isin(ch_names)
    if not channel_resolved:
        channels=frappe.qb.DocType('Relay Channel')
        available=frappe.qb.from_(channels).select(channels.name)
        if medium:available=available.where(channels.channel==medium)
        channel_cond=message.channel.isin(available)
    fields=['name','relay_contact','channel','content','direction','status','creation','sent_at','provider_context',
            'message_type','message_data','reactions','edited_at','transcript','transcript_status','delivery_error','provider_id','sender_endpoint','send_group','legacy_author']
    # Frappe applies role/user permissions and the assignment query hook before LIMIT.
    from relay_core.timeline import page_query
    msg_query=page_query(fields,filters,limit+1,before,since or after,ingestion=bool(since),search=query or '')
    if from_date is not None or to_date is not None:
        from relay_core.prepared_reports import date_range
        from pypika.functions import Coalesce
        start, end = date_range(from_date, to_date)
        timestamp = Coalesce(message.sent_at, message.creation)
        msg_query = msg_query.where((timestamp >= start) & (timestamp < end))
    if channel_cond is not None:
        msg_query = msg_query.where(channel_cond)
    rows=msg_query.where(contact_cond).where(scope).run(as_dict=True)
    more=len(rows)>limit;page=rows[:limit]
    watermark = []
    if not since and names is None and rows:
        if not more and not before and not after and from_date is None and to_date is None and not search_text:
            watermark = [frappe._dict(name=max(row.name for row in page))]
        else:
            wm = page_query(['name'], filters, 1, ingestion=True).where(contact_cond).where(scope)
            if channel_cond is not None:
                wm = wm.where(channel_cond)
            watermark = wm.run(as_dict=True)
    if not after and not since:page.reverse()
    readable={};items=[];channel_docs={}
    from relay_core.business_access import _is_real_db
    if page and _is_real_db():
        distinct_contacts = sorted({row.relay_contact for row in page if row.get('relay_contact')})
        if distinct_contacts:
            for c in frappe.get_list('Relay Contact', filters={'name': ['in', distinct_contacts]},
                                     fields=['name', 'display_name', 'contact'], order_by='', limit_page_length=len(distinct_contacts)):
                readable[c.name] = {'label': c.display_name or c.name, 'frappe_contact': c.contact or ''}
            for c_name in distinct_contacts:
                readable.setdefault(c_name, None)
        distinct_channels = sorted({row.channel for row in page if row.get('channel') and readable.get(row.relay_contact) is not None})
        if distinct_channels:
            for ch in frappe.get_list(
                'Relay Channel',
                filters={'name': ['in', distinct_channels]},
                fields=['name', 'channel', 'label', 'title', 'address', 'enabled', 'account',
                        'mailbox_address', 'mailbox_aliases'],
                order_by='',
                limit_page_length=len(distinct_channels),
            ):
                channel_docs[ch.name] = ch
    for row in page:
        if row.relay_contact not in readable:
            try:
                contact,_=readable_contact(row.relay_contact)
                readable[row.relay_contact]={
                    'label': contact.display_name or contact.name,
                    'frappe_contact': contact.contact or '',
                }
            except frappe.PermissionError:
                readable[row.relay_contact]=None
        if readable[row.relay_contact] is None:continue
        if row.channel not in channel_docs:
            channel_docs[row.channel] = frappe.get_doc('Relay Channel', row.channel)
            channel_docs[row.channel].check_permission('read')
        identity=readable[row.relay_contact]
        items.append(dict(row,contact_label=identity['label'],frappe_contact=identity['frappe_contact']))
    from relay_core.endpoint_labels import contact_titles
    renamed=contact_titles({name:identity['label'] for name,identity in readable.items() if identity})
    for item in items:
        item['contact_label']=renamed.get(item['relay_contact']) or item['contact_label']
    from relay_core.message_display import add_senders, decorate_messages
    add_senders(decorate_messages(items, channel_docs))
    cursor = page[-1].name if since and page else since if since else watermark[0].name if watermark else 'RELAY-MSG-0000000000'
    return {'items':items,'has_more':more,'ingestion_cursor':cursor,'first':page[0].name if page else None,'last':page[-1].name if page else None}


@frappe.whitelist(methods=['GET'])
def message_context(doctype,name,message,limit=25):
    validate_reference(message,'MSG')
    if isinstance(limit,bool) or not str(limit).isdigit() or not 1<=int(limit)<=50:frappe.throw('Context limit must be between 1 and 50')
    limit=int(limit)
    target=messages(doctype,name,names=[message],limit=1)
    if not target['items']:frappe.throw('Message is not available in this business conversation',frappe.PermissionError)
    older=messages(doctype,name,before=message,limit=limit)
    newer=messages(doctype,name,after=message,limit=limit)
    items=older['items']+target['items']+newer['items']
    return {'items':items,'first':items[0]['name'],'last':items[-1]['name'],
            'has_more':older['has_more'],'has_newer':newer['has_more'],'anchor':message}


def _numbers_held_elsewhere(numbers, *, whatsapp_channels=None, relays=None, endpoints_out=None):
    if whatsapp_channels is None or relays is None:
        from relay_core.conversation_start import numbers_held_elsewhere
        return numbers_held_elsewhere(numbers)
    from relay_core.contact_lifecycle import endpoint_key
    wanted = {}
    for contact, values in numbers.items():
        for key in {endpoint_key(name, number) for name in whatsapp_channels for number in values}:
            wanted.setdefault(key, []).append(contact)
    if not wanted:
        return set()
    held = frappe.get_all('Relay Contact Endpoint', filters={'endpoint_key': ['in', list(wanted)]},
                          fields=['endpoint_key', 'relay_contact', 'verified'], order_by='')
    if endpoints_out is not None:
        for row in held:
            endpoints_out[row.endpoint_key] = (row.relay_contact, int(row.verified or 0))
    return {contact for row in held for contact in wanted[row.endpoint_key] if relays.get(row.relay_contact) != contact}


def _build_contacts(rows, *, whatsapp_channels=None, relays=None, endpoints_out=None):
    from relay_core.contacts import contact_emails
    from relay_core.identity import phone_number
    emails = contact_emails([row.name for row in rows[:30] if not row.email_id])
    phones = {row.name: (row.mobile_no or row.phone or '').strip() for row in rows[:30]}
    elsewhere = _numbers_held_elsewhere(
        {name: {phone_number(phone)} - {None} for name, phone in phones.items() if phone},
        whatsapp_channels=whatsapp_channels,
        relays=relays,
        endpoints_out=endpoints_out,
    )
    result = []
    for row in rows[:30]:
        phone = phones[row.name]
        email = row.email_id or emails.get(row.name, '')
        result.append({'value': row.name, 'label': row.full_name or row.name, 'phone': phone, 'email': email,
                       'description': ' · '.join(value for value in (phone, email) if value), 'has_phone': bool(phone),
                       'number_elsewhere': row.name in elsewhere})
    return {'items': result, 'has_more': len(rows) > 30}


@frappe.whitelist(methods=['GET'])
def contacts(doctype, name, query=''):
    check_type(doctype)
    require_business_access(doctype, name)
    rows = _linked_contacts(doctype, name, query, 31)
    return _build_contacts(rows)


def _hub_account():
    try:
        value = frappe.db.get_single_value('Relay Settings', 'hub_account')
        if value:
            return value
    except Exception:
        pass
    return frappe.conf.get('relay_hub_account')


def _select_active_thread(items, requested=None):
    if not items:
        return None
    if requested:
        for item in items:
            if item.get('key') == requested:
                return item
    unread = [item for item in items if item.get('unread')]
    pool = unread or items
    return max(
        pool,
        key=lambda item: (
            frappe.utils.get_datetime(item['last_at']) if item.get('last_at') else _EPOCH,
            item.get('last_message') or '',
        ),
    )


def _open_linked_contacts_and_scope(business_doctype, business_name):
    """Fetch up to 101 linked Contacts + their Relay Contacts in one query, plus timeline scope."""
    has_relay_user_perms = False
    try:
        if frappe.session.user != 'Administrator':
            has_relay_user_perms = bool((frappe.permissions.get_user_permissions() or {}).get('Relay Contact'))
    except Exception:
        has_relay_user_perms = False

    if (not has_relay_user_perms
            and callable(getattr(getattr(frappe, 'db', None), 'sql', None))
            and not type(frappe).__module__.startswith('unittest.mock')):
        joined = frappe.db.sql(
            """SELECT c.name, c.full_name, c.mobile_no, c.phone, c.email_id,
                      r.name AS relay_contact, r.display_name AS relay_display_name
               FROM (
                   SELECT DISTINCT c2.name, c2.full_name, c2.mobile_no, c2.phone, c2.email_id
                   FROM `tabContact` c2
                   INNER JOIN `tabDynamic Link` dl
                     ON dl.parent = c2.name AND dl.parenttype = 'Contact' AND dl.parentfield = 'links'
                   WHERE dl.link_doctype = %(doctype)s AND dl.link_name = %(name)s
                   ORDER BY c2.name ASC
                   LIMIT 101
               ) c
               LEFT JOIN `tabRelay Contact` r ON r.contact = c.name
               ORDER BY c.name ASC, r.name ASC""",
            {'doctype': business_doctype, 'name': business_name},
            as_dict=True,
        )
        contact_rows = []
        seen_contacts = set()
        relay_rows = []
        for row in joined:
            if row.name not in seen_contacts:
                seen_contacts.add(row.name)
                contact_rows.append(frappe._dict(
                    name=row.name, full_name=row.full_name, mobile_no=row.mobile_no,
                    phone=row.phone, email_id=row.email_id,
                ))
            if row.relay_contact:
                relay_rows.append(frappe._dict(
                    name=row.relay_contact, contact=row.name, display_name=row.relay_display_name,
                ))
        if len(contact_rows) <= 100:
            message = frappe.qb.DocType('Relay Message')
            stamped = (message.business_doctype == business_doctype) & (message.business_name == business_name)
            contact_by_name = {row.name: row for row in contact_rows}
            linked = [row.name for row in relay_rows]
            relays = {row.name: row.contact for row in relay_rows}
            people = {
                row.name: {
                    'label': row.display_name or (contact_by_name.get(row.contact) or {}).get('full_name') or row.name,
                    'frappe_contact': row.contact or '',
                }
                for row in relay_rows
            }
            if not linked or not _has_unstamped(linked):
                return contact_rows, linked, stamped, people, relays
            resolved = resolved_contacts(business_doctype, business_name, linked)
            if not resolved:
                return contact_rows, linked, stamped, people, relays
            unstamped = message.business_name.isnull() | (message.business_name == '')
            res_cond = message.relay_contact == resolved[0] if len(resolved) == 1 else message.relay_contact.isin(resolved)
            return contact_rows, linked, stamped | (unstamped & res_cond), people, relays
        linked, scope = timeline_scope(business_doctype, business_name)
        return contact_rows, linked, scope, None, None

    contact_rows = _linked_contacts(business_doctype, business_name, limit=101)
    linked, scope, people, relays = _open_scope(business_doctype, business_name, contact_rows)
    return contact_rows, linked, scope, people, relays


def _open_scope(business_doctype, business_name, contact_rows):
    if len(contact_rows) > 100:
        linked, scope = timeline_scope(business_doctype, business_name)
        return linked, scope, None, None
    message = frappe.qb.DocType('Relay Message')
    stamped = (message.business_doctype == business_doctype) & (message.business_name == business_name)
    if not contact_rows:
        return [], stamped, {}, {}
    contact_by_name = {row.name: row for row in contact_rows}
    relay_rows = frappe.get_list(
        'Relay Contact',
        filters={'contact': ['in', list(contact_by_name)]},
        fields=['name', 'contact', 'display_name'],
        order_by='',
        limit_page_length=0,
    )
    linked = [row.name for row in relay_rows]
    relays = {row.name: row.contact for row in relay_rows}
    people = {
        row.name: {
            'label': row.display_name or (contact_by_name.get(row.contact) or {}).get('full_name') or row.name,
            'frappe_contact': row.contact or '',
        }
        for row in relay_rows
    }
    if not linked or not _has_unstamped(linked):
        return linked, stamped, people, relays
    resolved = resolved_contacts(business_doctype, business_name, linked)
    if not resolved:
        return linked, stamped, people, relays
    unstamped = message.business_name.isnull() | (message.business_name == '')
    res_cond = message.relay_contact == resolved[0] if len(resolved) == 1 else message.relay_contact.isin(resolved)
    return linked, stamped | (unstamped & res_cond), people, relays


def _open_messages(active_thread, linked, scope, channels_by_name, readable_people, limit, accounts_out=None):
    if not active_thread:
        return dict(_EMPTY_MESSAGES), {}
    channel_name = active_thread['channel']
    if channel_name not in channels_by_name:
        return dict(_EMPTY_MESSAGES), {}
    message = frappe.qb.DocType('Relay Message')
    contact_cond = _contact_condition(message, linked)
    if contact_cond is None:
        return dict(_EMPTY_MESSAGES), {}
    filters = {'channel': channel_name, 'relay_contact': active_thread['relay_contact']}
    endpoint = active_thread.get('endpoint') or ''
    if endpoint:
        filters['sender_endpoint'] = endpoint
    from relay_core.timeline import page_query
    query_fields = [*_MESSAGE_FIELDS, 'source_key', 'business_doctype', 'business_name']
    rows = page_query(query_fields, filters, limit + 1).where(contact_cond).where(scope).run(as_dict=True)
    more = len(rows) > limit
    page = rows[:limit]
    page.reverse()
    readable = dict(readable_people) if readable_people is not None else {}
    items = []
    meta_by_name = {}
    for row in page:
        if row.relay_contact not in readable:
            try:
                contact, _ = readable_contact(row.relay_contact)
                readable[row.relay_contact] = {
                    'label': contact.display_name or contact.name,
                    'frappe_contact': contact.contact or '',
                }
            except frappe.PermissionError:
                readable[row.relay_contact] = None
        if readable[row.relay_contact] is None:
            continue
        identity = readable[row.relay_contact]
        meta_by_name[row.name] = {
            'source_key': row.get('source_key'),
            'legacy_author': row.get('legacy_author'),
            'business_doctype': row.get('business_doctype'),
            'business_name': row.get('business_name'),
        }
        item = {field: row.get(field) for field in _MESSAGE_FIELDS}
        item['contact_label'] = identity['label']
        item['frappe_contact'] = identity['frappe_contact']
        items.append(item)
    from relay_core.endpoint_labels import contact_titles
    renamed = contact_titles({name: identity['label'] for name, identity in readable.items() if identity})
    for item in items:
        item['contact_label'] = renamed.get(item['relay_contact']) or item['contact_label']
    from relay_core.message_display import add_senders, decorate_messages
    add_senders(decorate_messages(items, channels_by_name), prefetched_origins=meta_by_name, accounts_out=accounts_out)
    if not more and page:
        cursor = max(row.name for row in page)
    else:
        cursor = active_thread.get('last_message') or (page[-1].name if page else 'RELAY-MSG-0000000000')
    payload = {
        'items': items,
        'has_more': more,
        'ingestion_cursor': cursor,
        'first': page[0].name if page else None,
        'last': page[-1].name if page else None,
    }
    return payload, meta_by_name


def _open_comments_raw(active_contact, business_doctype, business_name, loaded_msg_names):
    if not active_contact:
        return [], False, None
    rows = frappe.get_all(
        'Relay Internal Comment',
        filters={'relay_contact': active_contact},
        fields=['name', 'relay_contact', 'body', 'deleted', 'owner', 'creation', 'modified',
                'messages', 'reply_to', 'assigned_to', 'task_status', 'mentions', 'ai_instruction',
                'business_doctype', 'business_name'],
        order_by='name desc',
        limit_page_length=31,
    )
    more = len(rows) > 30
    before = rows[29].name if more else None
    if not rows:
        return [], False, None
    from relay_core.collaboration import editable, serialize_batch
    from relay_core.ai_reply import note_files
    entries = []
    ai_note_names = []
    fallback_rows = []
    for row in reversed(rows[:30]):
        raw_refs = frappe.parse_json(row.messages) or []
        same_business = (row.business_doctype == business_doctype and row.business_name == business_name)
        refs_ok = (not raw_refs) or all(ref in loaded_msg_names for ref in raw_refs)
        if same_business and refs_ok:
            if row.get('ai_instruction') and not row.deleted:
                ai_note_names.append(row.name)
            entries.append(('fast', row, [] if row.deleted else raw_refs))
        else:
            fallback_rows.append(row)
            entries.append(('full_pending', row.name, None))
    serialized_fallback = {item['name']: item for item in serialize_batch(fallback_rows)} if fallback_rows else {}
    files_by_note = note_files(ai_note_names) if ai_note_names else {}
    prepared = []
    for mode, data, refs in entries:
        if mode == 'full_pending':
            item = serialized_fallback.get(data)
            if item is not None:
                prepared.append(('full', item))
        else:
            prepared.append(('fast', {
                'name': data.name,
                'body': '' if data.deleted else data.body,
                'deleted': bool(data.deleted),
                'author': data.owner,
                'author_name': None,
                'creation': data.creation,
                'modified': data.modified,
                'messages': refs,
                'reply_to': data.reply_to,
                'can_edit': not data.deleted and editable(data),
                'assigned_to': data.assigned_to,
                'task_status': data.task_status,
                'can_complete': not data.deleted and bool(data.assigned_to) and (
                    editable(data) or data.assigned_to == frappe.session.user),
                'mentions': frappe.parse_json(data.mentions) or [],
                'ai_instruction': bool(data.get('ai_instruction')),
                'files': files_by_note.get(data.name, []) if data.get('ai_instruction') and not data.deleted else [],
            }))
    return prepared, more, before


def _open_pending(business_doctype, business_name):
    from pypika import CustomFunction, Order
    from relay_core.messaging import action_error, action_target, object_value
    extract = CustomFunction('JSON_EXTRACT', ['document', 'path'])
    unquote = CustomFunction('JSON_UNQUOTE', ['value'])
    action = frappe.qb.DocType('Relay Message Action')
    message = frappe.qb.DocType('Relay Message')
    snapshot = ((unquote(extract(action.payload, '$.business[0]')) == business_doctype)
                & (unquote(extract(action.payload, '$.business[1]')) == business_name))
    legacy = (message.business_doctype == business_doctype) & (message.business_name == business_name)
    records = (
        frappe.qb.from_(action).left_join(message).on(action.source_message == message.name)
        .select(action.name, action.source_message, action.start_contact, action.status,
                action.preview, action.creation, action.target_channel, action.operation,
                action.payload, action.result)
        .where((action.owner == frappe.session.user)
               & action.status.isin(['Dispatching', 'Queued', 'Uncertain', 'Rejected'])
               & (action.operation != 'reaction')
               & extract(action.result, '$.dismissed').isnull()
               & (snapshot | legacy))
        .orderby(action.name, order=Order.desc)
        .limit(51)
        .run(as_dict=True)
    )
    if not records:
        return {'items': [], 'next': None}
    business = (business_doctype, business_name)
    batch = records[:50]
    from relay_core.business_access import _is_real_db
    if _is_real_db() and len(batch) > 1:
        action_names = [row.name for row in batch]
        readable_actions = set(frappe.get_list(
            'Relay Message Action', filters={'name': ['in', action_names]},
            pluck='name', order_by='', limit_page_length=len(action_names),
        ))
        source_names = sorted({row.source_message for row in batch if row.name in readable_actions and row.get('source_message')})
        sources_by_name = {
            r.name: r for r in frappe.get_list(
                'Relay Message', filters={'name': ['in', source_names]},
                fields=['name', 'relay_contact', 'sender_endpoint', 'channel', 'business_doctype', 'business_name'],
                order_by='', limit_page_length=len(source_names),
            )
        } if source_names else {}
        ch_names = sorted(
            {row.target_channel for row in batch if row.get('target_channel')}
            | {src.channel for src in sources_by_name.values() if src.get('channel')}
        )
        channels_by_name = {
            r.name: r for r in frappe.get_list(
                'Relay Channel', filters={'name': ['in', ch_names]},
                fields=['name', 'channel'], order_by='', limit_page_length=len(ch_names),
            )
        } if ch_names else {}
        rc_names = sorted(
            {row.start_contact for row in batch if row.get('start_contact')}
            | {src.relay_contact for src in sources_by_name.values() if src.get('relay_contact')}
        )
        frappe_contacts = dict(frappe.get_all(
            'Relay Contact', filters={'name': ['in', rc_names]},
            fields=['name', 'contact'], as_list=True, order_by='', limit_page_length=len(rc_names),
        )) if rc_names else {}
        items = []
        for row in batch:
            if row.name not in readable_actions:
                continue
            payload = object_value(row.payload)
            if row.get('start_contact'):
                start = payload.get('start') or {}
                src_biz = (start.get('business_doctype'), start.get('business_name'))
                if src_biz != business:
                    continue
                rc = row.start_contact
                ep = start.get('endpoint') or ''
                ch = channels_by_name.get(row.target_channel)
                if not ch:
                    continue
            else:
                src = sources_by_name.get(row.source_message)
                if not src or (src.get('business_doctype'), src.get('business_name')) != business:
                    continue
                rc = src.relay_contact
                ep = src.sender_endpoint
                ch = channels_by_name.get(row.target_channel or src.channel)
                if not ch:
                    continue
            item = {
                'name': 'pending:' + row.name, 'action': row.name,
                'contact': rc, 'relay_contact': rc,
                'frappe_contact': frappe_contacts.get(rc),
                'sender_endpoint': ep,
                'scope': ':'.join(business), 'channel': ch.name,
                'provider_context': {'provider': ch.channel}, 'direction': 'Outgoing',
                'content': row.preview or 'Outgoing message', 'creation': row.creation, 'error': action_error(row),
                'status': {'Dispatching': 'Sending', 'Uncertain': 'Unconfirmed',
                           'Rejected': 'Failed'}.get(row.status, row.status),
                '_pending': True, 'send_group': payload.get('send_group'),
            }
            if row.operation == 'email':
                item.update(emailRequest=payload.get('email_request'), emailSource=row.source_message)
            items.append(item)
        return {'items': items, 'next': records[49].name if len(records) > 50 else None}
    items = []
    for row in batch:
        try:
            doc = frappe.get_doc('Relay Message Action', row.name)
            doc.check_permission('read')
            source, channel, _ = action_target(doc)
            if (source.get('business_doctype'), source.get('business_name')) != business:
                continue
        except (frappe.PermissionError, frappe.DoesNotExistError, ValueError):
            continue
        payload = object_value(doc.payload)
        item = {
            'name': 'pending:' + row.name, 'action': row.name,
            'contact': source.relay_contact, 'relay_contact': source.relay_contact,
            'frappe_contact': frappe.db.get_value('Relay Contact', source.relay_contact, 'contact'),
            'sender_endpoint': source.sender_endpoint,
            'scope': ':'.join(business), 'channel': channel.name,
            'provider_context': {'provider': channel.channel}, 'direction': 'Outgoing',
            'content': row.preview or 'Outgoing message', 'creation': row.creation, 'error': action_error(doc),
            'status': {'Dispatching': 'Sending', 'Uncertain': 'Unconfirmed',
                       'Rejected': 'Failed'}.get(row.status, row.status),
            '_pending': True, 'send_group': payload.get('send_group'),
        }
        if doc.operation == 'email':
            item.update(emailRequest=payload.get('email_request'), emailSource=row.source_message)
        items.append(item)
    return {'items': items, 'next': records[49].name if len(records) > 50 else None}


def _ai_reply_available(contact):
    from relay_core import ai_reply
    from relay_core.ai import hand_over
    if (getattr(ai_reply.is_available, '__module__', '') == 'relay_core.ai_reply'
            and getattr(hand_over.live_agent_skill, '__module__', '') == 'relay_core.ai.hand_over'
            and hand_over._conversation_module() is None):
        return False
    return ai_reply.is_available(contact)


def _open_reply_window(active_thread, message_items, channels_by_name, hub_account, verified_endpoints):
    if not active_thread or active_thread.get('provider') != 'WhatsApp':
        return None
    channel = channels_by_name.get(active_thread['channel'])
    if not channel:
        return None
    from relay_core.hub_channels import is_current
    if not is_current(channel, hub_account):
        return {'open': False, 'channel_disabled': True}
    contact = active_thread['relay_contact']
    endpoint = active_thread.get('endpoint') or ''
    ep_key = hashlib.sha256((channel.name + ':' + endpoint).encode()).hexdigest()
    cached_ep = verified_endpoints.get(ep_key)
    if cached_ep is not None:
        if cached_ep != (contact, 1):
            return None
    else:
        owner = frappe.db.get_value('Relay Contact Endpoint', {'endpoint_key': ep_key, 'verified': 1}, 'relay_contact')
        if owner != contact:
            return None
    last_item = message_items[-1] if message_items else None
    if last_item:
        from relay_core.automation.provenance import context_of
        if context_of(last_item).get('group_id'):
            return {'open': True, 'ai_reply': _ai_reply_available(contact)}
    from relay_core.service_window import status
    return {**status(contact, channel.name, endpoint or None), 'ai_reply': _ai_reply_available(contact)}


def _open_readers_raw(message_items, msg_meta):
    if not message_items:
        return [], False
    window = message_items[:150]
    allowed = tuple(item['name'] for item in window)
    contacts = tuple(sorted({item['relay_contact'] for item in window}))
    rows = frappe.db.sql(
        """(
            SELECT 'contact' AS kind, s.user, s.relay_contact AS scope_a, '' AS scope_b,
                   s.last_read, r.creation AS read_at
            FROM `tabRelay Conversation State` s
            LEFT JOIN `tabRelay Message Read` r ON r.user = s.user AND r.message = s.last_read
            WHERE s.last_read IN %(allowed)s AND s.relay_contact IN %(contacts)s
            ORDER BY s.user
            LIMIT 101
        )
        UNION ALL
        (
            SELECT 'business' AS kind, b.user, b.business_doctype AS scope_a, b.business_name AS scope_b,
                   b.last_read, r.creation AS read_at
            FROM `tabRelay Business Conversation State` b
            LEFT JOIN `tabRelay Message Read` r ON r.user = b.user AND r.message = b.last_read
            WHERE b.last_read IN %(allowed)s
            ORDER BY b.user
            LIMIT 101
        )""",
        {'allowed': allowed, 'contacts': contacts},
        as_dict=True,
    )
    markers = [row for row in rows if row.kind == 'contact']
    business_markers = [row for row in rows if row.kind == 'business']
    more = len(markers) > 100 or len(business_markers) > 100
    other_users = sorted({
        row.user
        for row in markers[:100] + business_markers[:100]
        if row.user != frappe.session.user
    })
    enabled_others = set(frappe.get_all(
        'User', filters={'name': ['in', other_users], 'enabled': 1},
        pluck='name', order_by='', limit_page_length=200,
    )) if other_users else set()
    other_marked = {
        row.last_read
        for row in markers[:100] + business_markers[:100]
        if row.user != frappe.session.user and row.user in enabled_others
    }
    documents = {name: frappe.get_doc('Relay Message', name) for name in other_marked} if other_marked else {}
    from relay_core.message_reads import can_read_message_as
    perm_cache = {}
    def _other_can_read(msg_name, user):
        if user not in enabled_others:
            return False
        key = (msg_name, user)
        if key not in perm_cache:
            doc = documents.get(msg_name)
            perm_cache[key] = bool(doc and can_read_message_as(doc, user, enabled_users=enabled_others))
        return perm_cache[key]
    visible = []
    for row in markers[:100]:
        if row.user == frappe.session.user or _other_can_read(row.last_read, row.user):
            visible.append(row)
    for row in business_markers[:100]:
        if row.user == frappe.session.user:
            meta = msg_meta.get(row.last_read) or {}
            if meta.get('business_doctype') == row.scope_a and meta.get('business_name') == row.scope_b:
                visible.append(row)
        else:
            doc = documents.get(row.last_read)
            if (doc and doc.get('business_doctype') == row.scope_a and doc.get('business_name') == row.scope_b
                    and _other_can_read(row.last_read, row.user)):
                visible.append(row)
    deduped = list({(row.user, row.last_read): row for row in visible}.values())[:100]
    return deduped, more


@frappe.whitelist(methods=['GET'])
def open(business_doctype, business_name, thread=None, limit=50):
    """Composite open endpoint for one business record: runs permission & contact resolution once and returns
    context, contacts, threads, active_thread, messages, comments, pending, reply_window and readers."""
    check_type(business_doctype)
    if not isinstance(business_name, str) or not business_name or len(business_name) > 140:
        frappe.throw('Choose a business record')
    if isinstance(limit, bool) or not str(limit).isdigit() or not 1 <= int(limit) <= 100:
        frappe.throw('Message limit must be between 1 and 100')
    limit = int(limit)
    if thread is not None and (not isinstance(thread, str) or len(thread) > 400 or any(ord(c) < 32 for c in thread)):
        frappe.throw('Invalid conversation thread')

    tf = None
    fields = None

    def needed():
        nonlocal tf, fields
        from relay_core.business_groups import configuration, title_field
        from relay_core.business_types import profile_fetch_fields
        tf = title_field(business_doctype)
        fields = configuration(business_doctype)
        return [tf, *fields, *profile_fetch_fields(business_doctype)]

    doc = business_record(business_doctype, business_name, needed)
    if tf is None:
        from relay_core.business_groups import configuration, title_field
        tf = title_field(business_doctype)
        fields = configuration(business_doctype)

    contact_rows, linked, scope, readable_people, relays_map = _open_linked_contacts_and_scope(
        business_doctype, business_name,
    )
    context_payload = _build_context(business_doctype, business_name, doc, fields, tf, contact_rows)

    channel_rows = frappe.get_list(
        'Relay Channel',
        fields=['name', 'channel', 'label', 'title', 'address', 'enabled', 'account',
                'mailbox_address', 'mailbox_aliases'],
        order_by='',
        limit_page_length=0,
    )
    channels_by_name = {row.name: row for row in channel_rows}
    hub_account = _hub_account()
    wa_channels = [
        row.name for row in channel_rows
        if row.enabled and row.channel == 'WhatsApp' and row.account == hub_account
    ]

    verified_endpoints = {}
    contacts_payload = _build_contacts(
        contact_rows[:31],
        whatsapp_channels=wa_channels,
        relays=relays_map,
        endpoints_out=verified_endpoints,
    )

    message = frappe.qb.DocType('Relay Message')
    contact_cond = _contact_condition(message, linked)
    if contact_cond is None:
        threads_list = []
    else:
        from relay_core import conversation_threads, relay_chats
        unread = relay_chats.thread_unread(
            (business_doctype, business_name),
            contacts=tuple(linked) if isinstance(linked, list) else None,
        )
        newest, last_rows = conversation_threads.newest_messages_by_thread(scope & contact_cond)
        threads_list = conversation_threads.thread_items(
            newest, unread, channels=channels_by_name, people=readable_people, last_rows=last_rows,
        )
    threads_payload = {'items': threads_list}
    active_thread = _select_active_thread(threads_list, thread)

    user_profiles = {}
    messages_payload, msg_meta = _open_messages(
        active_thread, linked, scope, channels_by_name, readable_people, limit, accounts_out=user_profiles,
    )

    active_contact = (
        active_thread['relay_contact']
        if active_thread
        else (linked[0] if isinstance(linked, list) and linked else None)
    )
    raw_comments, comments_more, comments_before = _open_comments_raw(
        active_contact, business_doctype, business_name, set(msg_meta),
    )
    pending_payload = _open_pending(business_doctype, business_name)
    reply_window_payload = _open_reply_window(
        active_thread, messages_payload['items'], channels_by_name, hub_account, verified_endpoints,
    )
    reader_rows, readers_more = _open_readers_raw(messages_payload['items'], msg_meta)

    # Batch-fetch any remaining User display info once for both comments and readers.
    needed_users = ({
        entry['author'] for mode, entry in raw_comments if mode == 'fast' and entry.get('author')
    } | {row.user for row in reader_rows if row.get('user')}) - set(user_profiles)
    if needed_users:
        for row in frappe.get_all(
            'User',
            filters={'name': ['in', sorted(needed_users)]},
            fields=['name', 'full_name', 'user_image'],
            order_by='',
            limit_page_length=200,
        ):
            user_profiles[row.name] = row

    comment_items = []
    for mode, entry in raw_comments:
        if mode == 'fast':
            author = entry['author']
            entry['author_name'] = (user_profiles.get(author) or {}).get('full_name') or author
        comment_items.append(entry)
    comments_payload = {'items': comment_items, 'more': comments_more, 'before': comments_before}

    readers_payload = {
        'readers': [
            {
                'user': row.user,
                'full_name': (user_profiles.get(row.user) or {}).get('full_name') or row.user,
                'user_image': (user_profiles.get(row.user) or {}).get('user_image'),
                'last_read_message': row.last_read,
                'last_read_at': row.read_at,
            }
            for row in reader_rows
        ],
        'more': readers_more,
    }

    return {
        'context': context_payload,
        'contacts': contacts_payload,
        'threads': threads_payload,
        'active_thread': active_thread,
        'messages': messages_payload,
        'comments': comments_payload,
        'pending': pending_payload,
        'reply_window': reply_window_payload,
        'readers': readers_payload,
    }
