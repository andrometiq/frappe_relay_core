"""Safe display metadata derived only from the permission-checked channel."""
import json
import re
from email.utils import getaddresses


def mailbox_addresses(channel):
    values = [channel.get('mailbox_address') or '', channel.get('mailbox_aliases') or '']
    return sorted({address.casefold() for _, address in getaddresses([value.replace('\n', ',') for value in values])
                   if '@' in address})


def business_choice_label(message):
    """Historical routing tokens are transport metadata, never conversation text."""
    data = message.get('message_data') or {}
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            data = {}
    text = data.get('text') if isinstance(data, dict) else None
    if any(re.fullmatch(r'relay-business:[a-f0-9]{32}', str(value or '').strip())
           for value in (text, message.get('content'))):
        return 'Chose: ' + message['business_doctype'] if message.get('business_doctype') else 'Business choice received'


def decorate_messages(rows, channels):
    for row in rows:
        label = business_choice_label(row)
        if label:
            row['content'] = label
            row['message_data'] = {'kind': 'text', 'text': label}
        channel = channels[row['channel']]
        row['channel_title'] = channel.get('title') or channel.get('channel') or 'Channel'
        if channel.get('channel') != 'Email':
            continue
        context = row.get('provider_context') or {}
        if isinstance(context, str):
            try:
                context = json.loads(context)
            except (ValueError, TypeError):
                context = {}
        context = dict(context) if isinstance(context, dict) else {}
        # Overwrite any inbound claim; neither From/To nor Reply-To proves ownership.
        context['mailbox_addresses'] = mailbox_addresses(channel)
        row['provider_context'] = context
    return rows


def add_senders(rows, prefetched_origins=None, accounts_out=None):
    """Name who sent each outgoing row as `sender`: {'user', 'name', 'image'} for a person, or {'automated': 1, 'name': 'Automation'}.
    Rows must already be permission-checked; this adds only the sender's display card and the message feedback."""
    outgoing = [row['name'] for row in rows if row.get('direction') == 'Outgoing' and row.get('name')]
    found = origins(outgoing, prefetched=prefetched_origins) if outgoing else {}
    users = {name: person(origin) for name, origin in found.items()}
    from relay_core.user_profiles import user_cards
    staff_users = sorted({user for user in users.values() if user}) if users else []
    if staff_users:
        card_list = user_cards(staff_users, accounts_out=accounts_out) if accounts_out is not None else user_cards(staff_users)
        cards = {card['user']: card for card in card_list}
    else:
        cards = {}
    for row in rows:
        if row.get('name') not in users:
            continue
        user = users[row['name']]
        card = cards.get(user) or {}
        row['sender'] = {'user': user, 'name': card.get('name') or user, 'image': card.get('image') or ''} if user \
            else {'automated': 1, 'name': 'Automation'}
    from relay_core.message_feedback import add_feedback
    return add_feedback(rows, found)


def senders(outgoing):
    """{message name: user who sent it, or None for Automation} of outgoing messages."""
    return {name: person(origin) for name, origin in origins(outgoing).items()}


def person(origin):
    return None if origin['automatic'] else origin['user']


def origins(outgoing, prefetched=None):
    """{message name: {'user', 'automatic', 'run'}} of outgoing messages.

    The send action's owner is the person who pressed Send, unless the action is an automatic delivery (automation, flow,
    business event, routing, ticket notice, automatic email) or an AI handoff notice. A message without an action is an
    old-app import by its author, or else the system's own (Hub campaign imports, business prompts): Automation.
    `run` is the automation run that wrote the message; a handoff notice and a fixed channel step message have none."""
    import frappe
    from relay_core.messaging import automatic_delivery
    # A sent message keeps its send action's request key as source_key; that key is the action's unique index.
    if prefetched is not None:
        stored = {name: prefetched[name] for name in outgoing if name in prefetched}
    else:
        stored = {row.name: row for row in frappe.get_all('Relay Message', filters={'name': ['in', outgoing]}, fields=['name', 'source_key', 'legacy_author'], order_by='')}
    keys = [row.get('source_key') for row in stored.values() if row.get('source_key')]
    actions = {row.request_key: row for row in frappe.get_all('Relay Message Action', filters={'request_key': ['in', keys]},
                                                              fields=['request_key', 'owner', 'payload'], order_by='')} if keys else {}
    found = {}
    for name in outgoing:
        message = stored.get(name) or {}
        action = actions.get(message.get('source_key'))
        payload = action_payload(action.payload) if action else {}
        user = action.owner if action else message.get('legacy_author')
        notice = payload.get('handoff_notice') or payload.get('channel_step')
        found[name] = {'user': None if user in (None, '', 'Guest') else user, 'automatic': bool(automatic_delivery(payload) or notice),
                       'run': None if notice else payload.get('automation_run')}
    return found


def action_payload(value):
    if isinstance(value, dict):
        return value
    try:
        payload = json.loads(value or '{}')
    except (TypeError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}
