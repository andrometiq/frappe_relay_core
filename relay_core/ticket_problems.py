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
# Whose turn it is after the answer of the AI.
WAITING_FOR = ('us', 'customer')
# What an AI sees of a chat's tickets.
SHOWN_DAYS = 30
SHOWN_TICKETS = 12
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
    """The names of the tickets that have every one of the tags; `labels` is not empty."""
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
        from relay_core.mcp_tools.scope import is_scoped_agent
        lines = fact_lines(facts)
        doc.facts = '\n'.join(beside_note(doc, lines) if is_scoped_agent() else lines)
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
def split(name, messages, subject, ticket_type=None, request_key=None):
    """Move the chosen messages of a ticket to a new ticket; both name each other in an internal note.

    The chosen messages may be any of the ticket's chat. When the ticket would keep no message of the customer, they stay in
    both: one message can hold several problems. A repeated request key returns the ticket it made; without a key, the same
    messages and title do."""
    from relay_core.messaging import request_hash
    from relay_core.ticket_tags import insert_comment
    from relay_core.tickets import insert_ticket
    key = request_hash(request_key) if request_key is not None else None
    doc = editable(name)
    names, subject = chat_messages(doc, message_names(messages)), line(subject)
    made = split_before(doc.name, names, subject, key)
    if made:
        return made
    ticket = insert_ticket({'doctype': 'Relay Ticket', 'subject': subject, 'came_from': doc.name, 'request_key': key,
                            'ticket_type': ticket_settings.check_type(ticket_type) if ticket_type else None,
                            'business_doctype': doc.get('business_doctype'), 'business_name': doc.get('business_name'),
                            'messages': [{'message': message} for message in names]})
    kept = [row.message for row in doc.messages if row.message not in names]
    moved = not any(row.message in names for row in doc.messages) or has_customer_message(kept)
    if moved and len(kept) < len(doc.messages):
        doc.set('messages', [{'message': message} for message in kept])
        doc.save()
    count = '1 message' if len(names) == 1 else f'{len(names)} messages'
    insert_comment(doc.name, f'{count} {"moved to" if moved else "also in"} {ticket["name"]}: {subject}', [])
    insert_comment(ticket['name'], f'Split from {doc.name}: {doc.subject}', [])
    return {**ticket, 'subject': subject}


def has_customer_message(names):
    return bool(frappe.get_all('Relay Message', filters={'name': ['in', names or ['']], 'direction': 'Incoming'}, pluck='name', limit_page_length=1))


def split_before(name, messages, subject, key):
    """The ticket that this split made already. The caller holds the lock of the ticket it splits."""
    chosen = {'request_key': key} if key else {'subject': subject}
    made = frappe.get_all('Relay Ticket', filters={'came_from': name, 'same_problem': 0, **chosen}, fields=['name', 'subject', 'ticket_status'], order_by='name desc')
    for row in made:
        linked = frappe.get_all('Relay Ticket Message', filters={'parenttype': 'Relay Ticket', 'parent': row.name},
                                pluck='message', order_by='idx asc', limit_page_length=0)
        if key or linked[:len(messages)] == messages:
            return dict(row)
    return None


def set_waiting(name, value):
    """Say whose turn it is after an answer of the AI: us or customer."""
    doc = editable(name)
    if value not in WAITING_FOR:
        frappe.throw('waiting_for is us or customer')
    doc.waiting_for = value
    doc.save()
    return {'name': doc.name, 'waiting_for': doc.waiting_for}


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


@frappe.whitelist(methods=['POST'])
@retry_callback
def keep(messages, subject='', need='', facts=None, ticket_type=None, tags=None, brief='', ticket=None, assigned_to='',
         waiting_for='us', *, request_key):
    """Keep one problem of a customer, as an AI that answers the chat asks for it. `messages` are the ones about this problem.

    `ticket` names the ticket of the chat that is about the same problem; without it the problem gets a new ticket. A closed
    one opens again within the reopen days of the site; after them a new ticket follows it, and both name each other.
    An unknown type becomes the type for everything else, an owner who cannot have the ticket is left out with an internal note,
    and texts that are too long are cut, so no problem is lost. `waiting_for` is `customer` when the AI asks for something that
    we cannot go on without; else we still owe something, also after the AI has answered.
    Repeating a call never makes a second ticket and never opens a closed one: with the same request key, or with messages the
    ticket already has."""
    require_access()
    names = message_names(messages)
    if waiting_for not in WAITING_FOR:
        frappe.throw('waiting_for is us or customer')
    problem = clean({'subject': subject, 'need': need, 'facts': json_list(facts, 'Facts'), 'ticket_type': ticket_type,
                     'tags': json_list(tags, 'Tags'), 'brief': brief, 'waiting_for': waiting_for})
    if not ticket:
        return {**new_ticket(names, problem, assigned_to=assigned_to, request_key=request_key), 'result': 'created', 'came_from': None}
    doc = editable(ticket)
    if chat_of(doc) != frappe.db.get_value('Relay Message', names[0], 'relay_contact'):
        frappe.throw(f'{ticket} is not a ticket of this chat')
    return continue_ticket(doc, names, problem, assigned_to=assigned_to, request_key=request_key)


def clean(problem):
    """A problem as an AI wrote it, within the limits of a ticket."""
    text = lambda key, limit: line(problem.get(key), limit)
    named = [line(value, FACT_LENGTH) for value in problem.get('facts') or [] if isinstance(value, str)]
    brief = problem.get('brief') if isinstance(problem.get('brief'), str) else ''
    kind = problem.get('ticket_type')
    return {'subject': text('subject', 140), 'waiting_for': problem.get('waiting_for') or 'us', 'need': text('need', NEED_LENGTH),
            'facts': [value.removeprefix(NOTE) for value in named if value][:MAX_FACTS],
            'ticket_type': kind if kind in ticket_settings.type_names() else ticket_settings.fallback_type(),
            'tags': known_tags(problem.get('tags') or []), 'brief': brief.strip()[:4000]}


def known_tags(labels):
    """The tags with these labels that exist and are on."""
    labels = [line(label) for label in labels if isinstance(label, str)]
    return frappe.get_all(ticket_settings.DOCTYPES['tag'], filters={'label': ['in', labels], 'enabled': 1}, pluck='name')[:MAX_TAGS] if labels else []


def chat_of(doc):
    return frappe.db.get_value('Relay Message', doc.messages[0].message, 'relay_contact') if doc.messages else None


def new_ticket(names, problem, *, assigned_to='', request_key=None, came_from=None, same_problem=False):
    from relay_core.messaging import request_hash
    from relay_core.ticket_tags import message_business
    from relay_core.tickets import insert_once
    made = request_key and frappe.db.get_value('Relay Ticket', {'request_key': request_hash(request_key)}, ['name', 'ticket_status'], as_dict=True)
    if made:
        return dict(made)
    business = message_business(names)
    values = {'doctype': 'Relay Ticket', 'subject': problem['subject'] or line(problem['need'] or problem['brief'], 140), 'brief': problem['brief'],
              'need': problem['need'], 'facts': '\n'.join(problem['facts']), 'ticket_type': problem['ticket_type'],
              'assigned_to': assigned_to or None, 'waiting_for': problem['waiting_for'],
              'tags': [{'tag': tag} for tag in problem['tags']], 'messages': [{'message': name} for name in names],
              'business_doctype': business[0], 'business_name': business[1], 'came_from': came_from, 'same_problem': int(same_problem)}
    owned = not assigned_to or can_have(values)
    made = insert_once(values if owned else {**values, 'assigned_to': None}, request_key)
    if not owned:
        comment(made['name'], f'{assigned_to} cannot have this ticket: there is no such user, it is switched off or it may not see the chat. '
                              'Choose an owner here, and correct the owner in the settings of the AI.')
    return made


def can_have(values):
    """Whether the chosen owner of a new ticket may own it."""
    from relay_core.tickets import check_owner
    try:
        check_owner(frappe.get_doc(values))
        return True
    except (frappe.ValidationError, frappe.PermissionError):
        frappe.clear_messages()
        return False


def continue_ticket(doc, names, problem, *, assigned_to='', request_key=None):
    """The problem goes on in its ticket. The caller holds the ticket lock."""
    from relay_core import ticket_chat
    result = 'added'
    if ticket_settings.is_closed(doc):
        if all_linked(doc, names):
            return state_of(doc, result)  # A repeated call: staff closed the ticket after the first one.
        if not ticket_chat.may_open_again(doc):
            return follow_ticket(doc, names, problem, assigned_to, request_key)
        ticket_chat.open_again(doc, names[-1])
        result = 'reopened'
    if add_problem(doc, names, problem):
        comment(doc.name, problem['brief'] or problem['need'])
    return state_of(doc, result)


def state_of(doc, result):
    return {'name': doc.name, 'ticket_status': doc.ticket_status, 'result': result, 'came_from': doc.get('came_from')}


def all_linked(doc, names):
    return set(names) <= {row.message for row in doc.messages}


def follow_ticket(closed, names, problem, assigned_to, request_key):
    """A new ticket for the problem of a ticket that stays closed, or the open one that follows it already. A ticket that was
    only split from the closed one is about another problem."""
    followers = [editable(name) for name in frappe.get_all('Relay Ticket', filters={'came_from': closed.name, 'same_problem': 1},
                                                            pluck='name', order_by='name desc')]
    follower = next((doc for doc in followers if not ticket_settings.is_closed(doc) or all_linked(doc, names)), None)
    if follower:
        return continue_ticket(follower, names, problem)
    made = new_ticket(names, problem, assigned_to=assigned_to, request_key=request_key, came_from=closed.name, same_problem=True)
    comment(closed.name, f'The customer asked again: {made["name"]}')
    comment(made['name'], f'Same problem as the closed ticket {closed.name}')
    return {**made, 'result': 'followed', 'came_from': closed.name}


def open_statuses():
    return [row['name'] for row in ticket_settings.status_names() if row['state'] == 'Open']


def add_problem(doc, names, problem):
    """Link the messages and refresh what the ticket says. Returns whether the ticket did not have the messages before."""
    linked = {row.message for row in doc.messages}
    chat = frappe.db.get_value('Relay Message', doc.messages[0].message, ['relay_contact', 'channel'], as_dict=True)
    own = [name for name in names if name not in linked and belongs(name, doc, chat)]
    room = len(own) if doc.get('conversation_key') else max(MAX_MESSAGES - len(linked), 0)
    added = link(doc, own[:room])
    describe(doc, problem)
    doc.save()
    return bool(added) or not linked.intersection(names)


def belongs(name, doc, chat):
    """Another channel or business record of the same customer is a chat of its own; the note still tells the team."""
    from relay_core.business_access import reference
    message = frappe.get_doc('Relay Message', name)
    return ((message.relay_contact, message.channel) == (chat.relay_contact, chat.channel)
            and (not doc.get('business_name') or reference(message) == (doc.business_doctype, doc.business_name)))


def beside_note(doc, facts):
    """New facts from an AI that does not see internal notes, with the newest fact of a note."""
    notes = [NOTE + fact['text'] for fact in read_facts(doc.get('facts')) if fact['note']][-1:]
    return facts[:MAX_FACTS - len(notes)] + notes


def describe(doc, problem):
    """Refresh need and facts, with the title when the AI wrote it, add tags and fill a missing type. The type a person chose
    stays, and so does the newest fact from an internal note, which an AI that answers customers never sees."""
    doc.waiting_for = problem['waiting_for']
    if problem['need']:
        if problem['subject'] and problem['need'] != doc.get('need') and titled_by_ai(doc):
            doc.subject = problem['subject']
        doc.need = problem['need']
    if problem['facts']:
        doc.facts = '\n'.join(beside_note(doc, problem['facts']))
    if problem['ticket_type'] and (not doc.get('ticket_type') or doc.ticket_type == ticket_settings.fallback_type()):
        doc.ticket_type = problem['ticket_type']
    tags = [row.tag for row in doc.get('tags') or []]
    for tag in problem['tags']:
        if tag not in tags and len(tags) < MAX_TAGS:
            tags.append(tag)
            doc.append('tags', {'tag': tag})


def titled_by_ai(doc):
    """The ticket is the AI's work, so its title is too: no screen changes a title."""
    from relay_core.permissions import AI_AGENT
    return bool(doc.get('owner')) and AI_AGENT in frappe.get_roles(doc.owner)


# The AI's own conversation ticket (episode). It holds the AI while staff work, so it is the one the hand-over names; a second
# problem of the same message gets a ticket that comes from it.

def asked(run):
    """The problems of a run's decision to hand the chat over."""
    decision = json.loads((run.get('decision') if run else None) or '{}')
    problems = decision.get('problems') if isinstance(decision, dict) and decision.get('handoff') else None
    return [problem for problem in problems or [] if isinstance(problem, dict)]


def own_problem(run, ticket):
    """The problem that the conversation ticket itself takes: the first one without another ticket."""
    return next((clean(problem) for problem in asked(run) if problem.get('ticket') in (None, '', ticket)), None)


def only_follow_ups(run, message):
    """Whether every problem of the decision goes on in a ticket of the chat, so the conversation needs no ticket of its own."""
    problems = asked(run)
    return bool(problems) and all(in_chat(problem.get('ticket'), message, run.get('ticket')) for problem in problems)


def in_chat(name, message, episode):
    from relay_core.tickets import contact_tickets
    return bool(name) and name != episode and name in contact_tickets(message.relay_contact)


def keep_others(run, message, owner):
    """File the problems that the conversation ticket does not take. Repeating it adds nothing."""
    taken = only_follow_ups(run, message)
    for index, problem in enumerate(asked(run)):
        if in_chat(problem.get('ticket'), message, run.ticket):
            continue_ticket(editable(problem['ticket']), [message.name], clean(problem), assigned_to=owner, request_key=f'{run.name}-{index}')
        elif taken or problem.get('ticket') not in (None, '', run.ticket):
            new_ticket([message.name], clean(problem), assigned_to=owner, request_key=f'{run.name}-{index}', came_from=run.ticket)
        else:
            taken = True


def for_ai(message, *, check=False):
    """The open tickets of the message's chat and those closed in the last 30 days, for the AI to choose from. It answers the
    customer, so it gets no summary and no internal note. `check` leaves out tickets the session user may not read."""
    from relay_core import ticket_chat
    since = frappe.utils.add_days(frappe.utils.now_datetime(), -SHOWN_DAYS)
    names = [row.name for row in ticket_chat.chat_tickets(message, since)]
    if check:
        names = [row.name for row in ticket_chat.readable(names)]
    rows = frappe.get_all('Relay Ticket', filters=[['name', 'in', names or ['']]], order_by='creation desc', limit_page_length=0,
                          fields=['name', 'subject', 'ticket_type', 'ticket_status', 'need', 'facts', 'ai_disabled', 'active_scope_key'])
    rows = [row for row in rows if row.ai_disabled or not row.active_scope_key]
    opened = open_statuses()
    rows.sort(key=lambda row: row.ticket_status not in opened)
    return [{'ticket': row.name, 'subject': row.subject, 'type': row.ticket_type, 'closed': row.ticket_status not in opened,
             'need': row.need or '', 'facts': [fact['text'] for fact in read_facts(row.facts) if not fact['note']]}
            for row in rows[:SHOWN_TICKETS]]


def open_parts(ticket):
    """The open tickets that hold a problem of this conversation ticket: split from it, or sharing a message with it."""
    return frappe.db.sql("""SELECT DISTINCT t.name FROM `tabRelay Ticket` t LEFT JOIN `tabRelay Ticket Message` l
            ON l.parent=t.name AND l.parenttype='Relay Ticket'
        WHERE t.name<>%(ticket)s AND t.ticket_status IN %(open)s AND (t.came_from=%(ticket)s OR l.message IN
            (SELECT own.message FROM `tabRelay Ticket Message` own WHERE own.parent=%(ticket)s AND own.parenttype='Relay Ticket'))""",
                         {'ticket': ticket, 'open': tuple(open_statuses()) or ('',)}, pluck=True)


def conversation_ticket(ticket):
    """The closed conversation ticket that still holds the AI because this ticket, a part of it, was open."""
    rows = frappe.db.sql("""SELECT DISTINCT e.name FROM `tabRelay Ticket` e JOIN `tabRelay Ticket Status` s ON s.name=e.ticket_status
            LEFT JOIN `tabRelay Ticket Message` l ON l.parent=e.name AND l.parenttype='Relay Ticket'
        WHERE e.active_scope_key IS NOT NULL AND e.ai_disabled=1 AND s.state='Closed' AND e.name<>%(ticket)s AND (e.name=%(from)s OR l.message IN
            (SELECT own.message FROM `tabRelay Ticket Message` own WHERE own.parent=%(ticket)s AND own.parenttype='Relay Ticket'))""",
                         {'ticket': ticket.name, 'from': ticket.get('came_from') or ''}, pluck=True)
    return rows[0] if rows else None


def comment(name, text):
    from relay_core.ticket_tags import insert_comment
    if text.strip():
        insert_comment(name, text[:4000], [])
