"""Support tickets."""
from relay_core.mcp_tools.inbox import CONTACT, MESSAGE
from relay_core.mcp_tools.send import EMAIL
from relay_core.mcp_tools.registry import NAME_FIELD, PAGE_LIMIT, PAGING, READ, WRITE, ToolError, obj, tool

DATE = {'type': 'string', 'pattern': '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'}
TICKET = {'type': 'string', 'pattern': '^TKT-[0-9]+$', 'description': 'Ticket id, TKT-#####.'}
ACTIONS = ('status', 'type', 'assign', 'claim', 'close', 'comment', 'reopen', 'take')
RECENT = 30
VALUE = {'type': 'string', 'maxLength': 4000, 'description':
         'What the action needs. status: a status name from ticket_statuses of tickets_read. type: a name from ticket_types '
         'of tickets_read. assign: the email of a colleague from chat_options; "" removes the owner. comment: the text. '
         'The other actions take no value.'}


@tool('tickets_list', READ, obj({'query': {'type': 'string', 'maxLength': 80}, 'ticket_status': NAME_FIELD, 'mine': {'type': 'integer', 'enum': [0, 1]},
                                 'contact': CONTACT, 'after': TICKET, 'limit': PAGE_LIMIT,
                                 'reply': {'type': 'string', 'enum': ['needed', 'waiting']}}), {
    'summary': 'List tickets, newest first, with the total that match. ' + PAGING,
    'use_when': 'the user asks for open, own or matching support tickets, or what to answer next: reply "needed" lists the '
                'open tickets whose customer waits for an answer, longest waiting first; "waiting" lists those that wait for '
                'the customer. query finds words of the title or text, and a ticket number or a part of one. In a customer chat, pass the chat\'s contact '
                'to see only that customer\'s tickets (those whose first message is from the contact).',
    'avoid_when': 'you know the ticket id; use tickets_read.',
    'returns': '{items: tickets, each with reply (needed, waiting or empty) and waiting_since, next: {after} or null, total: tickets that match the filters on all pages, '
               'ticket_types: the valid ticket type names, ticket_statuses: [{name, state: Open or Closed}]}.',
    'errors': '"Invalid ticket search"; "Not permitted" without a Relay role.'})
def tickets_list(query='', ticket_status=None, mine=None, contact=None, after=None, limit=30, reply=None):
    from relay_core.ticket_settings import status_names, type_names
    from relay_core.tickets import directory
    page = directory(query=query, ticket_status=ticket_status, mine=mine, contact=contact, after=after, limit=limit, with_total=1,
                     **({'reply': reply} if reply else {}))
    return {'items': page['items'], 'next': page['next'], 'total': page['total'], 'ticket_types': type_names(), 'ticket_statuses': status_names()}


@tool('tickets_read', READ, obj({'name': TICKET, 'after': MESSAGE}, ('name',)), {
    'summary': 'Read one ticket: its linked messages, a page of its transcript, and what happened on it since.',
    'use_when': 'you work on a ticket or need its history.',
    'avoid_when': 'you only need the list; use tickets_list.',
    'returns': '{ticket: the ticket, transcript: {items, next}, ticket_types: the valid ticket type names, ticket_statuses: '
               '[{name, state: Open or Closed}], conversation: '
               '{messages: the newest messages of its chat on the chat\'s own channel with the sender, more: older ones '
               'exist (messages_list), history: status and owner changes, waiting_since: the customer\'s first unanswered '
               'message or null}, comments: the internal notes, mentioned_tickets: {name, subject, ticket_status} of the '
               'tickets that the notes name and the user may read}. A scoped agent gets no history, comments or '
               'mentioned_tickets.',
    'errors': '"Not found" or "Not permitted" for a ticket outside the user\'s scope.'})
def tickets_read(name, after=None):
    from relay_core import tickets
    from relay_core.ticket_settings import status_names, type_names
    return {'ticket': tickets.read(name), 'transcript': tickets.transcript(name, after=after), 'ticket_types': type_names(),
            'ticket_statuses': status_names(), **activity(name)}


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
                                    'assigned_to': EMAIL | {'description': 'User email of the first owner; default: the team rule.'}},
                                   ('subject', 'messages')), {
    'summary': 'Create a ticket from 1-50 readable messages of one business scope, or of one contact when the chat '
               'has no business record.',
    'use_when': 'a customer request needs follow-up by the team. Set ticket_type to the configured type that fits; '
                'tickets_list and tickets_read name them.',
    'avoid_when': 'a ticket for these messages exists; check tickets_list.',
    'returns': '{name, ticket_status}.',
    'errors': '"Messages must be a list of 1-50 references"; messages of different business records, or of '
              'different contacts when the chat has no business record; an unknown ticket_type, with the valid '
              'type names; "Choose an enabled agent", or "Not permitted" when assigned_to cannot reach the ticket.'}, once=True)
def tickets_create(subject, messages, brief='', ticket_type=None, assigned_to='', request_key=None):
    from relay_core.tickets import create
    return create(subject, messages, brief=brief, ticket_type=ticket_type, assigned_to=assigned_to,
                  **({'request_key': request_key} if request_key else {}))


@tool('tickets_update', WRITE, obj({'name': TICKET, 'action': {'type': 'string', 'enum': list(ACTIONS)}, 'value': VALUE,
                                    'mentions': {'type': 'array', 'items': EMAIL, 'maxItems': 10}},
                                   ('name', 'action')), {
    'summary': 'Change a ticket: set status or type, take it for the user, assign it to someone, claim it from AI, close or reopen it, or add an '
               'internal comment. In a comment, write a ticket number such as TKT-00042 to link that ticket, and pass the '
               'emails of colleagues to notify as mentions. The customer never sees a comment.',
    'use_when': 'the user asks to move, hand over, take, close or reopen a ticket, or to leave a note on it. take makes the user the '
                'owner of a ticket without one; claim only stops the AI in its chat.',
    'avoid_when': 'you want to message the customer; use chat_send_text.',
    'returns': 'the updated ticket fields; for comment, all comments of the ticket.',
    'errors': 'status, type and comment need value. take: "... already has this ticket" names the person who was first; read the ticket again and do not assign over it. '
              'an unknown type fails with the valid names; assign without value removes the owner; '
              'mentions go with comment only; "Not permitted" when assigning without the manager role (without it, take works on a ticket that has no owner, unless the '
              'managers switched that off), or when a mentioned '
              'colleague cannot read the ticket.'})
def tickets_update(name, action, value=None, mentions=None):
    from relay_core import ticket_tags, tickets
    from relay_core.mcp_tools.scope import is_scoped_agent
    from relay_core.ticket_settings import status_of
    if action in ('status', 'type', 'comment') and not value:
        raise ToolError(f'action {action} needs value')
    if mentions and action != 'comment':
        raise ToolError('mentions go with the comment action')
    if action == 'take' and is_scoped_agent():
        raise ToolError('A ticket belongs to a person. Leave it without an owner, or assign it to a colleague.')
    handlers = {'status': lambda: tickets.update_status(name, value), 'type': lambda: tickets.update_type(name, value),
                'assign': lambda: tickets.assign(name, value or ''),
                'take': lambda: tickets.take(name), 'claim': lambda: tickets.claim(name), 'close': lambda: tickets.close_and_release(name),
                'reopen': lambda: tickets.update_status(name, status_of('Open')),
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
