"""Support tickets."""
import json

from relay_core.mcp_tools.inbox import CONTACT, MESSAGE
from relay_core.mcp_tools.send import EMAIL
from relay_core.mcp_tools.registry import NAME_FIELD, PAGE_LIMIT, PAGING, READ, SAVE_KEY, WRITE, ToolError, obj, tool

DATE = {'type': 'string', 'pattern': '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'}
TICKET = {'type': 'string', 'pattern': '^TKT-[0-9]+$', 'description': 'Ticket id, TKT-#####.'}
ACTIONS = ('status', 'type', 'assign', 'claim', 'close', 'comment', 'reopen', 'take', 'tags', 'need', 'messages', 'waiting')
NEEDS_VALUE = ('status', 'type', 'comment', 'tags', 'need', 'messages', 'waiting')
NEED = {'type': 'string', 'maxLength': 200, 'description': 'One sentence that tells staff what to do for this customer.'}
FACTS = {'type': 'array', 'items': {'type': 'string', 'maxLength': 160}, 'maxItems': 3,
         'description': 'Up to 3 short lines with what is known: numbers, dates, amounts.'}
TAGS = {'type': 'array', 'items': {'type': 'string', 'minLength': 1, 'maxLength': 40}, 'maxItems': 10,
        'description': 'Labels of tags, from tags of tickets_list or tickets_read.'}
WAITING = {'type': 'string', 'enum': ['us', 'customer']}
RECENT = 30
VALUE = {'type': 'string', 'maxLength': 4000, 'description':
         'What the action needs. status: a status name from ticket_statuses of tickets_read. type: a name from ticket_types '
         'of tickets_read. tags: a JSON list with all labels the ticket shall have, such as ["Urgent"]; [] removes them. need: JSON '
         '{"need": one sentence, "facts": up to 3 short lines}; leave facts out to keep them. messages: a JSON list of message ids of the same '
         'chat that belong to this ticket too. waiting: customer when your answer asked for something nobody can go on without, else us. assign: the email of a colleague from chat_options; "" removes the owner. comment: the text. '
         'The other actions take no value.'}


@tool('tickets_list', READ, obj({'query': {'type': 'string', 'maxLength': 80}, 'ticket_status': NAME_FIELD, 'mine': {'type': 'integer', 'enum': [0, 1]},
                                 'contact': CONTACT, 'after': TICKET, 'limit': PAGE_LIMIT,
                                 'reply': {'type': 'string', 'enum': ['needed', 'waiting']},
                                 'ticket_type': {'type': 'array', 'items': NAME_FIELD, 'minItems': 1, 'maxItems': 20, 'description': 'Only tickets of one of these types.'},
                                 'tags': TAGS | {'minItems': 1, 'description': 'Only tickets that have every one of these tags.'}}), {
    'summary': 'List tickets, newest first, with the total that match. ' + PAGING,
    'use_when': 'the user asks for open, own or matching support tickets, or what to answer next: reply "needed" lists the '
                'open tickets whose customer waits for an answer, longest waiting first; "waiting" lists those that wait for '
                'the customer. query finds words of the title or text, and a ticket number or a part of one. In a customer chat, pass the chat\'s contact '
                'to see only that customer\'s tickets (those whose first message is from the contact).',
    'avoid_when': 'you know the ticket id; use tickets_read.',
    'returns': '{items: tickets, each with need, facts [{text, note: from an internal note}], tags, closed, reply (needed, waiting or empty) and waiting_since, next: '
               '{after} or null, total: tickets that match the filters on all pages, ticket_types: the valid ticket type names, types: the types to choose '
               'from [{name, description, fallback: for everything else}], tags: the labels in use, ticket_statuses: [{name, state: Open or Closed}]}.',
    'errors': '"Invalid ticket search"; "Not permitted" without a Relay role.'})
def tickets_list(query='', ticket_status=None, mine=None, contact=None, after=None, limit=30, reply=None, ticket_type=None, tags=None):
    from relay_core.ticket_settings import status_names, tag_names, type_names, types_for_ai
    from relay_core.tickets import directory
    chosen = {key: value for key, value in (('reply', reply), ('ticket_type', ticket_type), ('tags', tags)) if value}
    page = directory(query=query, ticket_status=ticket_status, mine=mine, contact=contact, after=after, limit=limit, with_total=1, **chosen)
    statuses = status_names()
    closed = {row['name'] for row in statuses if row['state'] == 'Closed'}
    return {'items': [{**without_notes(row), 'closed': row.get('ticket_status') in closed} for row in page['items']], 'next': page['next'],
            'total': page['total'], 'ticket_types': type_names(), 'types': types_for_ai(), 'tags': tag_names(), 'ticket_statuses': statuses}


def without_notes(ticket):
    """The ticket for this caller: an agent that answers the customer itself never sees the internal summary or a fact from an
    internal note."""
    from relay_core.mcp_tools.scope import is_scoped_agent
    if not is_scoped_agent():
        return ticket
    return {**{key: value for key, value in ticket.items() if key != 'brief'},
            'facts': [fact for fact in ticket.get('facts') or [] if not fact['note']]}


@tool('tickets_read', READ, obj({'name': TICKET, 'after': MESSAGE}, ('name',)), {
    'summary': 'Read one ticket: its linked messages, a page of its transcript, and what happened on it since.',
    'use_when': 'you work on a ticket or need its history.',
    'avoid_when': 'you only need the list; use tickets_list.',
    'returns': '{ticket: the ticket with need, facts, tags and messages, transcript: {items, next}, ticket_types: the valid ticket type names, types: the types '
               'to choose from [{name, description, fallback}], tags: the labels in use, ticket_statuses: '
               '[{name, state: Open or Closed}], conversation: '
               '{messages: the newest messages of its chat on the chat\'s own channel with the sender, more: older ones '
               'exist (messages_list), history: status and owner changes, waiting_since: the customer\'s first unanswered '
               'message or null, other_tickets: the other open tickets of this chat; a message with unmatched belongs to none of them yet}, comments: the internal notes, mentioned_tickets: {name, subject, ticket_status} of the '
               'tickets that the notes name and the user may read}. A scoped agent gets no history, comments or '
               'mentioned_tickets.',
    'errors': '"Not found" or "Not permitted" for a ticket outside the user\'s scope.'})
def tickets_read(name, after=None):
    from relay_core import tickets
    from relay_core.ticket_settings import status_names, tag_names, type_names, types_for_ai
    return {'ticket': without_notes(tickets.read(name)), 'transcript': tickets.transcript(name, after=after), 'ticket_types': type_names(),
            'types': types_for_ai(), 'tags': tag_names(), 'ticket_statuses': status_names(), **activity(name)}


def activity(name):
    """The chat since the ticket's first message and the team's side of it. An agent that answers the customer itself never
    sees internal notes or who changed what."""
    from relay_core import ticket_chat, ticket_refs, ticket_tags
    from relay_core.mcp_tools.scope import is_scoped_agent
    chat = ticket_chat.read(name)
    chat = {**chat, 'messages': chat['messages'][-RECENT:], 'more': chat['more'] or len(chat['messages']) > RECENT}
    if is_scoped_agent():
        chat.pop('history')
        return {'conversation': chat}
    notes = ticket_tags.comments(name)
    named = [number for number in ticket_refs.numbers(*(note['body'] for note in notes)) if number != name]
    return {'conversation': chat, 'comments': notes, 'mentioned_tickets': ticket_refs.readable(named[:ticket_refs.MAX_NAMES])}


@tool('tickets_create', WRITE, obj({'subject': {'type': 'string', 'minLength': 1, 'maxLength': 140},
                                    'messages': {'type': 'array', 'items': MESSAGE, 'minItems': 1, 'maxItems': 50},
                                    'brief': {'type': 'string', 'maxLength': 4000}, 'ticket_type': NAME_FIELD,
                                    'need': NEED, 'facts': FACTS, 'tags': TAGS,
                                    'assigned_to': EMAIL | {'description': 'User email of the first owner; default: the team rule.'}},
                                   ('subject', 'messages')), {
    'summary': 'Create a ticket from 1-50 readable messages of one business scope, or of one contact when the chat '
               'has no business record.',
    'use_when': 'a customer request needs follow-up by the team. One ticket is for one problem: make one for each. Set ticket_type to the type whose '
                'description fits (types of tickets_list); without one the ticket gets the type for everything else. Say what is needed in need.',
    'avoid_when': 'a ticket about the same problem exists; check tickets_list. To keep the problems of a chat you answer, use tickets_keep.',
    'returns': '{name, ticket_status}.',
    'errors': '"Messages must be a list of 1-50 references"; messages of different business records, or of '
              'different contacts when the chat has no business record; an unknown ticket_type, with the valid '
              'type names; "Choose an enabled agent", or "Not permitted" when assigned_to cannot reach the ticket.'}, once=True)
def tickets_create(subject, messages, brief='', ticket_type=None, assigned_to='', request_key=None, need='', facts=None, tags=None):
    from relay_core.ticket_settings import fallback_type
    from relay_core.tickets import create
    extra = {key: value for key, value in (('need', need), ('facts', facts), ('tags', tags), ('request_key', request_key)) if value}
    return create(subject, messages, brief=brief, ticket_type=ticket_type or fallback_type(), assigned_to=assigned_to, **extra)


@tool('tickets_keep', WRITE, obj({'messages': {'type': 'array', 'items': MESSAGE, 'minItems': 1, 'maxItems': 50, 'description': 'The messages about this one problem, oldest first.'},
                                  'ticket': TICKET | {'description': 'The ticket of this chat that is about the same problem, open or closed. Leave it out for a new problem.'},
                                  'subject': {'type': 'string', 'maxLength': 140, 'description': 'Short title of a new ticket.'},
                                  'need': NEED, 'facts': FACTS, 'ticket_type': NAME_FIELD, 'tags': TAGS,
                                  'brief': {'type': 'string', 'maxLength': 4000, 'description': 'What is new, for the team: the text of a new ticket, or a note on the existing one.'},
                                  'assigned_to': EMAIL | {'description': 'User email of the owner of a new ticket; default: the team rule.'},
                                  'waiting_for': WAITING | {'description': 'customer: your answer asks for something nobody can go on without. us, the default: staff still '
                                                            'owe something, also when you answer that it will come.'},
                                  'request_key': SAVE_KEY | {'description': 'Your own stable key for this one problem of this one turn (8-120 letters, digits, _ or -). '
                                                             'Reuse it to retry; the same key never makes a second ticket.'}},
                                 ('messages', 'request_key')), {
    'summary': 'Keep one problem of a customer for the team: in the ticket that is about the same problem, or in a new one.',
    'use_when': 'you answer a customer and staff must do something. Look at the chat\'s tickets first (tickets of reply_context; closed tells whether one is '
                'closed). Call it once for each problem: two problems in one message are two calls with two keys. When the customer asks for news, adds a '
                'detail or asks for the same thing again, pass that ticket, also a closed one; another item or a new order is a new problem. Give need and facts as they are now; they replace the old ones.',
    'avoid_when': 'you make a ticket for a colleague who asked for one; use tickets_create. You change a ticket on a colleague\'s word; use tickets_update.',
    'returns': '{name, ticket_status, result, came_from}. result: created; added to the open ticket; reopened, the closed ticket is open again; followed, a '
               'new ticket follows the closed one in came_from, because that was closed too long ago.',
    'errors': '"... is not a ticket of this chat"; "Not permitted" for a ticket outside your scope. An unknown type becomes the type for everything else, '
              'a tag that does not exist is left out, and a ticket whose owner cannot have it is made without one and says so in a note.'})
def tickets_keep(messages, request_key, ticket=None, subject='', need='', facts=None, ticket_type=None, tags=None, brief='', assigned_to='',
                 waiting_for='us'):
    from relay_core import ticket_problems
    return ticket_problems.keep(messages, subject=subject, need=need, facts=facts, ticket_type=ticket_type, tags=tags, brief=brief,
                                ticket=ticket, assigned_to=assigned_to, waiting_for=waiting_for, request_key=request_key)


@tool('tickets_split', WRITE, obj({'name': TICKET, 'messages': {'type': 'array', 'items': MESSAGE, 'minItems': 1, 'maxItems': 50,
                                                                'description': 'Messages of the ticket\'s chat that are about the other problem.'},
                                   'subject': {'type': 'string', 'minLength': 1, 'maxLength': 140, 'description': 'Title of the new ticket.'},
                                   'ticket_type': NAME_FIELD}, ('name', 'messages', 'subject')), {
    'summary': 'Move chosen messages of a ticket to a new ticket, because they are about another problem. Internal notes link the two.',
    'use_when': 'one ticket holds several problems. When the ticket would keep no message of the customer, the chosen ones stay in both.',
    'avoid_when': 'the other problem has its ticket already; use tickets_update with action messages on that one.',
    'returns': '{name, subject, ticket_status} of the new ticket. The same request_key gives the same ticket.',
    'errors': '"Choose messages of the chat of this ticket"; an unknown ticket_type, with the valid names; "Not permitted" without write access.'}, once=True)
def tickets_split(name, messages, subject, ticket_type=None, request_key=None):
    from relay_core import ticket_problems
    return ticket_problems.split(name, messages, subject, ticket_type, request_key)


@tool('tickets_checked', WRITE, obj({'message': MESSAGE | {'description': 'The newest message of the customer that you looked at.'}}, ('message',)), {
    'summary': 'Say that you looked at the customer\'s messages up to this one and that every problem in them has its ticket.',
    'use_when': 'you answer a customer and are done with a turn, also when it needed no ticket. Without it Relay opens the last closed ticket of the chat '
                'again after a few minutes, so that staff see the message.',
    'avoid_when': 'you could not finish the turn, or you work for a colleague.',
    'returns': '{message}.',
    'errors': '"Not permitted" for a message outside your scope.'})
def tickets_checked(message):
    from relay_core import ticket_chat
    return ticket_chat.checked(message)


def need_of(value):
    """{need, facts} of the need action."""
    try:
        given = json.loads(value)
    except ValueError:
        given = None
    if not isinstance(given, dict) or 'need' not in given or set(given) - {'need', 'facts'}:
        raise ToolError('action need takes JSON: {"need": "one sentence", "facts": ["up to 3 short lines"]}')
    return given


@tool('tickets_update', WRITE, obj({'name': TICKET, 'action': {'type': 'string', 'enum': list(ACTIONS)}, 'value': VALUE,
                                    'mentions': {'type': 'array', 'items': EMAIL, 'maxItems': 10}},
                                   ('name', 'action')), {
    'summary': 'Change a ticket: set status or type, take it for the user, assign it to someone, claim it from AI, close or reopen it, set its tags, '
               'say what is needed or whose turn it is, add messages of its chat to it, or add an internal comment. In a comment, write a ticket number such as TKT-00042 to link that ticket, and pass the '
               'emails of colleagues to notify as mentions. The customer never sees a comment.',
    'use_when': 'the user asks to move, hand over, take, close or reopen a ticket, or to leave a note on it. take makes the user the '
                'owner of a ticket without one; claim only stops the AI in its chat.',
    'avoid_when': 'you want to message the customer; use chat_send_text.',
    'returns': 'the updated ticket fields; for comment, all comments of the ticket.',
    'errors': 'status, type, comment, tags, need, messages and waiting need value. take: "... already has this ticket" names the person who was first; read the ticket again and do not assign over it. '
              'an unknown type fails with the valid names; assign without value removes the owner; '
              'mentions go with comment only; "Not permitted" when assigning without the manager role (without it, take works on a ticket that has no owner, unless the '
              'managers switched that off), or when a mentioned '
              'colleague cannot read the ticket.'})
def tickets_update(name, action, value=None, mentions=None):
    from relay_core import ticket_problems, ticket_tags, tickets
    from relay_core.mcp_tools.scope import is_scoped_agent
    from relay_core.ticket_settings import status_of
    if action in NEEDS_VALUE and not value:
        raise ToolError(f'action {action} needs value')
    if mentions and action != 'comment':
        raise ToolError('mentions go with the comment action')
    if action == 'take' and is_scoped_agent():
        raise ToolError('A ticket belongs to a person. Leave it without an owner, or assign it to a colleague.')
    handlers = {'status': lambda: tickets.update_status(name, value), 'type': lambda: tickets.update_type(name, value),
                'assign': lambda: tickets.assign(name, value or ''),
                'take': lambda: tickets.take(name), 'claim': lambda: tickets.claim(name), 'close': lambda: tickets.close_and_release(name),
                'reopen': lambda: tickets.update_status(name, status_of('Open')),
                'tags': lambda: ticket_problems.update_tags(name, value), 'need': lambda: ticket_problems.update_need(name, **need_of(value)),
                'messages': lambda: ticket_problems.add_messages(name, value),
                'waiting': lambda: ticket_problems.set_waiting(name, value),
                'comment': lambda: ticket_tags.add_comment(name, value, **({'mentions': mentions} if mentions else {}))}
    return handlers[action]()


@tool('tickets_overview', READ, obj({'period': {'type': 'string', 'enum': ['today', '7d', '30d', 'custom'], 'description': 'The days to count; custom needs start and end.'},
                                     'start': DATE | {'description': 'First day for custom, as YYYY-MM-DD.'},
                                     'end': DATE | {'description': 'Last day for custom, as YYYY-MM-DD, today or earlier.'}}), {
    'summary': 'Ticket figures: how many came in and were resolved, how fast, and the open and late work now per type and person.',
    'use_when': 'the user asks how the ticket work goes, who has how much, or what is late.',
    'avoid_when': 'you need the tickets themselves; use tickets_list, with reply "needed" for what to answer next.',
    'returns': '{metrics: {range, totals: created, resolved and average times in seconds, people, groups, messages}, todo: '
               '{types, mine, and assignees for a manager, each with open and overdue, overdue_hours}}. Only tickets the user may open count.',
    'errors': '"Invalid dashboard range" for a wrong or too long custom range.'})
def tickets_overview(period='7d', start=None, end=None):
    from relay_core import ticket_dashboard
    return {'metrics': ticket_dashboard.metrics(period, start, end), 'todo': ticket_dashboard.todo()}
