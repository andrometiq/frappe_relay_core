"""One ticket for one problem: what is needed, its facts and tags, and the messages that belong to it.

A message belongs to every ticket that links it. A message that no ticket links belongs to the whole chat: all open tickets
of the chat show it, and any answer in the chat answers it (ticket_chat)."""
import json

import frappe

from relay_core import ticket_settings
from relay_core.api import validate_reference
from relay_core.inbound import retry_callback
from relay_core.permissions import require_access

NEED_LENGTH = 200
MAX_FACTS = 3
FACT_LENGTH = 160
MAX_TAGS = 10
MAX_MESSAGES = 50
# The stored mark of a fact that comes from an internal note.
NOTE = 'note: '


def line(value, limit=None):
    """One line of plain text without extra spaces."""
    text = ' '.join(value.split()) if isinstance(value, str) else ''
    return text[:limit].rstrip() if limit else text


def check_need(value):
    need = line(value)
    if value and not isinstance(value, str) or len(need) > NEED_LENGTH:
        frappe.throw(f'What is needed must be one sentence of at most {NEED_LENGTH} characters')
    return need


def fact_lines(values):
    """The stored lines of facts given as texts or as {text, note}."""
    values = json_list(values, 'Facts')
    lines = []
    for value in values:
        note = isinstance(value, dict) and bool(value.get('note'))
        text = line(value.get('text') if isinstance(value, dict) else value)
        if text:
            lines.append((NOTE if note and not text.startswith(NOTE) else '') + text)
    if len(lines) > MAX_FACTS or any(len(text) > FACT_LENGTH for text in lines):
        frappe.throw(f'Write at most {MAX_FACTS} facts of at most {FACT_LENGTH} characters')
    return lines


def json_list(value, label):
    try:
        value = json.loads(value) if isinstance(value, str) and value else value or []
    except ValueError:
        value = None
    if not isinstance(value, list):
        frappe.throw(f'{label} must be a list')
    return value


def read_facts(stored):
    """The facts of a ticket as [{text, note}]."""
    lines = [text for text in (stored or '').split('\n') if text.strip()]
    return [{'text': text.removeprefix(NOTE), 'note': text.startswith(NOTE)} for text in lines]


def validate(doc):
    """The limits hold for every way a ticket is saved."""
    doc.need = check_need(doc.get('need'))
    doc.facts = '\n'.join(fact_lines((doc.get('facts') or '').split('\n')))
    tags = [row.tag for row in doc.get('tags') or []]
    if len(tags) > MAX_TAGS or len(set(tags)) != len(tags):
        frappe.throw(f'Choose at most {MAX_TAGS} different tags')


def find_tags(labels):
    """The names of the tags with these labels. An unknown label becomes a new tag when the user may add tags. An AI that
    answers customers only uses the tags that exist, so for it an unknown label is left out."""
    labels = list(dict.fromkeys(filter(None, (line(label) for label in json_list(labels, 'Tags')))))
    if len(labels) > MAX_TAGS:
        frappe.throw(f'Choose at most {MAX_TAGS} different tags')
    if not labels:
        return []
    from relay_core.mcp_tools.scope import is_scoped_agent
    from relay_core.permissions import AI_AGENT
    names = []
    for label in labels:
        name = frappe.db.get_value(ticket_settings.DOCTYPES['tag'], {'label': label}, 'name')
        if not name:
            if ticket_settings.can_create_tags():
                name = add_tag(label)
            elif is_scoped_agent() or AI_AGENT in frappe.get_roles():
                continue
            else:
                frappe.throw(f'There is no tag "{label}", and you may not add one', frappe.PermissionError)
        names.append(name)
    return list(dict.fromkeys(names))


def add_tag(label):
    """A new tag, or the one a colleague added in the same moment."""
    doctype = ticket_settings.DOCTYPES['tag']
    frappe.db.savepoint('ticket_tag')
    try:
        return frappe.get_doc({'doctype': doctype, 'label': label, 'colour': 'gray', 'enabled': 1}).insert().name
    except (frappe.DuplicateEntryError, frappe.UniqueValidationError):
        frappe.db.rollback(save_point='ticket_tag')
        frappe.clear_messages()
        return frappe.db.get_value(doctype, {'label': label}, 'name', for_update=True)


def set_tags(doc, names):
    """Tags that are switched off stay on the tickets that have them, and no other ticket gets them."""
    kept = {row.tag for row in doc.get('tags') or []}
    off = [name for name in names if name not in kept and not frappe.db.get_value(ticket_settings.DOCTYPES['tag'], name, 'enabled')]
    if off:
        frappe.throw(f'The tag "{off[0]}" is switched off')
    doc.set('tags', [{'tag': name} for name in names])


def add_tags(rows):
    """Put `tags` as [{name, label, colour}] on ticket rows."""
    tags = tags_of([row['name'] for row in rows])
    for row in rows:
        row['tags'] = tags.get(row['name'], [])


def tags_of(names):
    if not names:
        return {}
    links = frappe.get_all(ticket_settings.TAG_ROWS, filters={'parenttype': 'Relay Ticket', 'parent': ['in', list(names)]},
                           fields=['parent', 'tag'], order_by='idx asc', limit_page_length=0)
    known = {row.name: dict(row) for row in frappe.get_all(ticket_settings.DOCTYPES['tag'], fields=['name', 'label', 'colour'],
             filters={'name': ['in', list({link.tag for link in links})]}, limit_page_length=0)} if links else {}
    found = {}
    for link in links:
        if link.tag in known:
            found.setdefault(link.parent, []).append(known[link.tag])
    return found


def with_tags(labels):
    """The names of the tickets that have every one of the tags."""
    labels = list(dict.fromkeys(filter_list(labels)))
    tags = frappe.get_all(ticket_settings.DOCTYPES['tag'], filters={'label': ['in', labels]}, pluck='name')
    if len(tags) < len(labels):
        return []
    return frappe.db.sql(f"""SELECT parent FROM `tab{ticket_settings.TAG_ROWS}` WHERE parenttype='Relay Ticket' AND tag IN %(tags)s
        GROUP BY parent HAVING COUNT(DISTINCT tag)=%(count)s""", {'tags': tuple(tags), 'count': len(tags)}, pluck=True)


def filter_list(value):
    """1-20 names of a list filter, sent as a list or as JSON."""
    values = json_list(value, 'Ticket filter')
    if not 1 <= len(values) <= 20 or any(not isinstance(item, str) or len(item) > 140 for item in values):
        frappe.throw('Invalid ticket filter')
    return values


@frappe.whitelist(methods=['POST'])
@retry_callback
def update_tags(name, tags):
    """Set the tags of a ticket; an empty list removes them."""
    doc = editable(name)
    set_tags(doc, find_tags(tags))
    doc.save()
    return {'name': doc.name, 'tags': tags_of([doc.name]).get(doc.name, [])}


@frappe.whitelist(methods=['POST'])
@retry_callback
def update_need(name, need, facts=None):
    """Set what is needed and, when given, the facts."""
    doc = editable(name)
    doc.need = check_need(need)
    if facts is not None:
        doc.facts = '\n'.join(fact_lines(facts))
    doc.save()
    return {'name': doc.name, 'need': doc.need, 'facts': read_facts(doc.facts)}


def editable(name):
    require_access()
    validate_reference(name, 'TKT')
    doc = frappe.get_doc('Relay Ticket', name, for_update=True)
    doc.check_permission('write')
    return doc


def message_names(messages):
    names = json_list(messages, 'Messages')
    if not 1 <= len(names) <= MAX_MESSAGES or len(set(map(str, names))) != len(names):
        frappe.throw(f'Choose 1 to {MAX_MESSAGES} different messages')
    for name in names:
        validate_reference(name, 'MSG')
    return names


def chat_messages(doc, names):
    """The chosen messages, oldest first, when the user may read them and each is of the ticket's chat and record."""
    from relay_core.business_access import reference
    from relay_core.permissions import readable_contact
    if not doc.messages:
        frappe.throw('This ticket has no chat')
    first = frappe.db.get_value('Relay Message', doc.messages[0].message, ['relay_contact', 'channel'], as_dict=True)
    rows = []
    for name in names:
        message = frappe.get_doc('Relay Message', name)
        message.check_permission('read')
        readable_contact(message.relay_contact)
        if ((message.relay_contact, message.channel) != (first.relay_contact, first.channel) or doc.get('business_name')
                and (reference(message) or (None, None)) != (doc.business_doctype, doc.business_name)):
            frappe.throw('Choose messages of the chat of this ticket')
        rows.append(message)
    return [row.name for row in sorted(rows, key=lambda row: (row.sent_at or row.creation, row.name))]


@frappe.whitelist(methods=['POST'])
@retry_callback
def split(name, messages, subject, ticket_type=None):
    """Move the chosen messages of a ticket to a new ticket; both name each other in an internal note.

    The chosen messages may be any of the ticket's chat. When they are all that the ticket links, they stay in both: one
    message can hold two problems. A second tap with the same messages returns the ticket of the first."""
    from relay_core.ticket_tags import insert_comment
    from relay_core.tickets import insert_ticket
    doc = editable(name)
    names = chat_messages(doc, message_names(messages))
    made = split_before(doc.name, names)
    if made:
        return made
    subject = line(subject)
    ticket = insert_ticket({'doctype': 'Relay Ticket', 'subject': subject, 'came_from': doc.name,
                            'ticket_type': ticket_settings.check_type(ticket_type) if ticket_type else None,
                            'business_doctype': doc.get('business_doctype'), 'business_name': doc.get('business_name'),
                            'messages': [{'message': message} for message in names]})
    kept = [row.message for row in doc.messages if row.message not in names]
    if kept and len(kept) < len(doc.messages):
        doc.set('messages', [{'message': message} for message in kept])
        doc.save()
    count = '1 message' if len(names) == 1 else f'{len(names)} messages'
    insert_comment(doc.name, f'{count} moved to {ticket["name"]}: {subject}', [])
    insert_comment(ticket['name'], f'Split from {doc.name}: {doc.subject}', [])
    return {**ticket, 'subject': subject}


def split_before(name, messages):
    """The ticket that an earlier split of the same messages made."""
    made = frappe.get_all('Relay Ticket', filters={'came_from': name}, fields=['name', 'subject', 'ticket_status'], order_by='name desc')
    for row in made:
        linked = frappe.get_all('Relay Ticket Message', filters={'parenttype': 'Relay Ticket', 'parent': row.name},
                                pluck='message', order_by='idx asc', limit_page_length=0)
        if linked[:len(messages)] == messages:
            return dict(row)
    return None


@frappe.whitelist(methods=['POST'])
@retry_callback
def add_messages(name, messages):
    """Say that messages of the chat belong to this ticket, for example one that the AI could not match."""
    doc = editable(name)
    link(doc, chat_messages(doc, message_names(messages)))
    doc.save()
    return {'name': doc.name, 'messages': [row.message for row in doc.messages]}


def link(doc, names):
    """Link the messages that the ticket does not have yet. Returns how many were new."""
    linked = {row.message for row in doc.messages}
    added = [name for name in names if name not in linked]
    if len(linked) + len(added) > MAX_MESSAGES and not doc.get('conversation_key'):
        frappe.throw(f'A ticket links at most {MAX_MESSAGES} messages')
    for name in added:
        doc.append('messages', {'message': name})
    return len(added)
