"""Conversation threads: one per contact endpoint on one business channel, such as one WhatsApp number of a person
on one of our WhatsApp numbers. A record or a chat shows each thread on its own, and a reply stays on its thread."""
import frappe

from relay_core import relay_chats
from relay_core.api import validate_reference
from relay_core.permissions import readable_contact, require_access

MAX_THREADS = 100
PROVIDERS = ('WhatsApp', 'Telegram', 'Email')
LAST_FIELDS = ['name', 'direction', 'sent_at', 'creation', 'content', 'message_data', 'transcript', 'business_doctype',
               'business_name', 'channel', 'relay_contact']


@frappe.whitelist(methods=['GET'])
def threads(contact=None, doctype=None, name=None):
    """The threads of one chat (`contact`) or one business record (`doctype`, `name`), each with its last message,
    its unread count and its first unread message. Threads on channels the user cannot read are left out."""
    require_access()
    if bool(contact) == bool(doctype or name):
        frappe.throw('Choose one chat or one business record')
    message = frappe.qb.DocType('Relay Message')
    if contact:
        validate_reference(contact, 'CON')
        readable_contact(contact)
        scope = message.relay_contact == contact
        unread = relay_chats.unread_by_thread(
            'm.relay_contact=%(contact)s AND COALESCE(m.legacy_triage, 0)=0',
            {'contact': contact},
            contacts=(contact,),
        )
    else:
        from relay_core.business_access import require_business_access
        from relay_core.business_inbox import _contact_condition, check_type, timeline_scope
        check_type(doctype)
        require_business_access(doctype, name)
        linked, scope = timeline_scope(doctype, name)
        contact_cond = _contact_condition(message, linked)
        if contact_cond is None:
            return {'items': []}
        scope = scope & contact_cond
        unread = relay_chats.thread_unread((doctype, name), contacts=tuple(linked) if isinstance(linked, list) else None)
    return {'items': thread_items(newest_by_thread(scope), unread)}


def newest_by_thread(scope):
    """{(relay_contact, channel, endpoint): newest message name} under the Relay Message permission query."""
    from pypika.functions import Max
    readable = frappe.qb.get_query('Relay Message', fields=['name', 'relay_contact', 'channel', 'sender_endpoint'], filters={},
                                   ignore_permissions=False, order_by='').where(scope).as_('readable')
    rows = (frappe.qb.from_(readable).select(readable.relay_contact, readable.channel, readable.sender_endpoint, Max(readable.name))
            .groupby(readable.relay_contact, readable.channel, readable.sender_endpoint).limit(MAX_THREADS).run())
    return {(contact, channel, endpoint or ''): newest for contact, channel, endpoint, newest in rows}


def newest_messages_by_thread(scope):
    """({(relay_contact, channel, endpoint): newest message name}, {name: row}) in one SQL query."""
    from pypika.functions import Max
    readable = frappe.qb.get_query('Relay Message', fields=['name', 'relay_contact', 'channel', 'sender_endpoint'], filters={},
                                   ignore_permissions=False, order_by='').where(scope).as_('readable')
    grouped = (frappe.qb.from_(readable)
               .select(readable.relay_contact, readable.channel, readable.sender_endpoint, Max(readable.name).as_('newest'))
               .groupby(readable.relay_contact, readable.channel, readable.sender_endpoint)
               .limit(MAX_THREADS)
               .as_('latest'))
    msg = frappe.qb.DocType('Relay Message')
    select_fields = [getattr(msg, field) for field in LAST_FIELDS]
    rows = (frappe.qb.from_(grouped)
            .join(msg).on(msg.name == grouped.newest)
            .select(grouped.relay_contact.as_('_t_contact'), grouped.channel.as_('_t_channel'),
                    grouped.sender_endpoint.as_('_t_endpoint'), *select_fields)
            .run(as_dict=True))
    newest = {}
    last_rows = {}
    for row in rows:
        key = (row._t_contact, row._t_channel, row._t_endpoint or '')
        newest[key] = row.name
        last_rows[row.name] = row
    return newest, last_rows


def thread_items(newest, unread, channels=None, people=None, last_rows=None):
    """Thread rows sorted WhatsApp, Telegram, Email, then by our channel and the contact endpoint.

    `unread` maps a thread to (unread count, first unread, newest unread), as relay_chats.unread_threads counts them."""
    if channels is None:
        channels = {row.name: row for row in frappe.get_list('Relay Channel', fields=['name', 'channel', 'label', 'title', 'address'],
                                                             limit_page_length=0)}
    if last_rows is not None:
        last = last_rows
    else:
        last = {row.name: row for row in frappe.get_all('Relay Message', filters={'name': ['in', list(newest.values())]},
                                                         fields=LAST_FIELDS)} if newest else {}
    people = dict(people) if people is not None else {}
    items = []
    for thread, name in newest.items():
        person, channel, endpoint = thread
        if channel not in channels:
            continue
        if person not in people:
            people[person] = readable_person(person)
        if people[person] is None:
            continue
        items.append(thread_item(thread, last[name], channels[channel], people[person], unread.get(thread, (0, None, None))))
    from relay_core.endpoint_labels import contact_titles, telegram_labels, telegram_usernames
    renamed = contact_titles({item['relay_contact']: item['contact_label'] for item in items})
    for item in items:
        item['contact_label'] = renamed.get(item['relay_contact']) or item['contact_label']
    telegram = [item for item in items if item['provider'] == 'Telegram']
    if telegram:
        # Each Telegram thread's public @username, from its newest incoming message, read for all threads at once.
        newest_tg = telegram_usernames({item['relay_contact'] for item in telegram}, {item['channel'] for item in telegram})
        for item in telegram:
            item['handle'] = newest_tg.get((item['relay_contact'], item['channel'], item['endpoint']), (None, ''))[1]
        labels = telegram_labels([(item['channel'], item['endpoint']) for item in telegram],
                                 {(item['channel'], item['endpoint']): item['handle'] for item in telegram if item['handle']})
        for item in telegram:
            item['endpoint_label'] = labels.get((item['channel'], item['endpoint']), '')
    return sorted(items, key=lambda item: (provider_rank(item['provider']), item['channel_label'], item['endpoint'], item['contact_label']))


def readable_person(contact):
    try:
        relay, person = readable_contact(contact)
    except frappe.PermissionError:
        return None
    return {'label': relay.display_name or person.full_name or relay.name, 'frappe_contact': relay.contact or ''}


def thread_item(thread, last, channel, person, unread):
    from relay_core.inbox import directory_preview
    contact, channel_name, endpoint = thread
    return {'key': '|'.join(thread), 'relay_contact': contact, 'contact_label': person['label'], 'frappe_contact': person['frappe_contact'],
            'channel': channel_name, 'provider': channel.channel, 'channel_label': channel.label or channel.title or channel_name,
            'channel_address': channel.address or '', 'endpoint': endpoint, 'last_message': last.name,
            'last_at': last.sent_at or last.creation, 'last_direction': last.direction, 'preview': directory_preview(last),
            'unread': unread[0], 'first_unread': unread[1], 'handle': ''}


def provider_rank(provider):
    return PROVIDERS.index(provider) if provider in PROVIDERS else len(PROVIDERS)
