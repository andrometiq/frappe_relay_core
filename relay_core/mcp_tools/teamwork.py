"""Who handles a chat, whether the automation answers it, saved replies, unfinished sends and the message report."""
import frappe

from relay_core.mcp_tools.inbox import CONTACT
from relay_core.mcp_tools.registry import CURSOR, FLAG, READ, WRITE, ToolError, obj, tool

DATE = {'type': 'string', 'pattern': '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'}
MAX_DAYS = 31
REPORT, REPORT_SECONDS = 'relay_mcp_report:', 60
ASSIGNMENT = 'Relay Conversation Assignment'


@tool('chat_options', READ, obj({'kind': {'type': 'string', 'enum': ['colleague', 'team', 'folder'], 'description': 'What to list.'},
                                 'contact': CONTACT | {'description': 'The chat (RELAY-CON-...); needed for kind colleague.'},
                                 'query': {'type': 'string', 'maxLength': 80, 'description': 'Part of the name.'}}, ('kind',)), {
    'summary': 'List the colleagues who can read a chat, the teams, or your own chat folders, each as a value to pass on and a label.',
    'use_when': 'you have a person, team or folder by name and need its value for chat_assign, chat_comment_add mentions or chat_update.',
    'avoid_when': 'you look for a customer; use contacts_search.',
    'returns': '{items: [{value, label}]}, at most 30 colleagues or teams; narrow it with query.',
    'errors': '"Kind colleague needs contact"; "Not permitted" for a chat you cannot read, or folders that are switched off.'})
def chat_options(kind, contact=None, query=''):
    if kind == 'colleague':
        if not contact:
            raise ToolError('Kind colleague needs contact')
        from relay_core.collaboration import colleagues
        return {'items': colleagues(contact, query)}
    if kind == 'team':
        from relay_core.teams import filter_options
        return {'items': filter_options(query)}
    from relay_core.chat_folders import folders
    return {'items': [{'value': row['name'], 'label': row['folder_name']} for row in folders()
                      if query.lower() in row['folder_name'].lower()]}


@tool('chat_assign', WRITE, obj({'contact': CONTACT, 'assigned_to': {'type': 'string', 'maxLength': 140,
                                                                     'description': 'User email from chat_options; "" removes the person.'},
                                 'team': {'type': 'string', 'maxLength': 140,
                                          'description': 'Team value from chat_options; "" removes the team.'}}, ('contact',)), {
    'summary': 'Give a chat to a colleague, a team or both. What you leave out stays as it is. Communication managers only.',
    'use_when': 'the user says who must handle a chat.',
    'avoid_when': 'the work is a support case with a ticket; use tickets_update. You only want to tell a colleague something: use '
                  'chat_comment_add with mentions.',
    'returns': '{contact, team, assigned_to, assigned_by}. team stays empty while teams are switched off.',
    'errors': '"Give assigned_to or team"; "Not permitted" for users who are not managers.'})
def chat_assign(contact, assigned_to=None, team=None):
    if assigned_to is None and team is None:
        raise ToolError('Give assigned_to or team')
    from relay_core import teams
    now = frappe.db.get_value(ASSIGNMENT, {'relay_contact': contact}, ['team', 'assigned_to'], as_dict=True) or {}
    return teams.assign(contact, now.get('team') if team is None else team,
                        now.get('assigned_to') if assigned_to is None else assigned_to)


@tool('chat_automation_set', WRITE, obj({'contact': CONTACT, 'paused': FLAG | {'description': '1 stops the Relay AI and automation '
                                                                              'in this chat, 0 lets them answer again.'}},
                                        ('contact', 'paused')), {
    'summary': 'Stop or start the Relay AI and automation in one chat. Communication managers only.',
    'use_when': 'the user wants a person to take a chat over, or to hand it back to the AI.',
    'avoid_when': 'you only need the chat while you answer it; chat_claim pauses the automation and chat_release resumes it.',
    'returns': '{paused, generation}.',
    'errors': '"Not permitted" for users who are not managers.'})
def chat_automation_set(contact, paused):
    from relay_core.automation.service import takeover
    return takeover(contact, paused)


@tool('saved_replies_list', READ, obj({'query': {'type': 'string', 'maxLength': 80, 'description': 'Part of the title.'},
                                       'after': CURSOR}), {
    'summary': 'List the saved replies of the team: texts staff agreed on for common questions, 30 per page.',
    'use_when': 'the user asks for the saved reply on something, or a common question may already have an agreed answer. Send it '
                'with chat_send_text on any channel; keep its facts and fit greeting and sign-off to the persona.',
    'avoid_when': 'you need a message for a closed reply window; use templates_list.',
    'returns': '{items: [{name, title, body, reply_type, language, published}], next: cursor for after or null}.',
    'errors': '"Not permitted" without a Relay role.'})
def saved_replies_list(query='', after=None):
    from relay_core.canned_replies import directory
    return {key: value for key, value in directory(query, after).items() if key != 'can_configure'}


@tool('sends_pending', READ, obj({'contact': CONTACT, 'before': {'type': 'string', 'pattern': '^RELAY-MA-[0-9]{10}$',
                                                                 'description': 'The next value of the previous page.'}}, ('contact',)), {
    'summary': 'List your own sends in a chat that are not delivered to the channel yet or were refused, newest first.',
    'use_when': 'a send answered Queued, Dispatching, Uncertain or Rejected, or you are not sure an earlier send went out.',
    'avoid_when': 'you follow one sent message; use send_status.',
    'returns': '{items: [{action, status: Sending, Queued, Unconfirmed or Failed, content, channel, creation, error}], next}. '
               'Retry a Failed one with send_retry; never send an Unconfirmed one again under a new request_key.',
    'errors': '"Not permitted" or "Not found" for a chat outside the user\'s scope.'})
def sends_pending(contact, before=None):
    from relay_core.messaging import pending_messages
    page = pending_messages(contact, before)
    return {'items': [{'action': row['action'],
                       **{key: row.get(key) for key in ('status', 'content', 'channel', 'creation', 'error')}}
                      for row in page['items']], 'next': page['next']}


@tool('reports_activity', READ, obj({'since': DATE | {'description': 'First day, as YYYY-MM-DD.'},
                                     'until': DATE | {'description': 'Last day, included. Default: today.'},
                                     'channel': CURSOR | {'description': 'Only this Relay Channel id.'}}, ('since',)), {
    'summary': 'Count the messages of up to 31 days exactly: incoming, outgoing and failed, per channel and per day, and how many '
               'chats had messages. Counts only what the user may see.',
    'use_when': 'the user asks how many messages, chats or failures there were in a period, or compares channels or days.',
    'avoid_when': 'you need unread or open counts now (account_overview), or the result of one campaign (campaigns_read).',
    'returns': '{since, until, incoming, outgoing, failed, chats, chats_with_incoming, channels: [{channel, type, label, incoming, '
               'outgoing, failed}], days: [{date, incoming, outgoing, failed}]}. failed is part of outgoing. Days without '
               'messages are left out. The same question within a minute returns the same counts.',
    'errors': '"Choose a period of 1 to 31 days", so read a longer one month by month; "Not permitted" without a Relay role.'})
def reports_activity(since, until=None, channel=None):
    from relay_core.permissions import require_access
    require_access()
    first, last = period(since, until)
    key = f'{REPORT}{frappe.session.user}:{first}:{last}:{channel or ""}'
    saved = frappe.cache.get_value(key)
    if saved is None:
        saved = activity(first, last, channel)
        frappe.cache.set_value(key, saved, expires_in_sec=REPORT_SECONDS)
    return saved


def activity(first, last, channel):
    rows = grouped(first, last, channel)
    names = {row['name']: row for row in frappe.get_list('Relay Channel', fields=['name', 'channel', 'label'], limit_page_length=0)}
    return {'since': str(first), 'until': str(last), **totals(rows), **chats(first, last, channel),
            'channels': [{'channel': name, 'type': names.get(name, {}).get('channel'), 'label': names.get(name, {}).get('label'),
                          **totals(row for row in rows if row['channel'] == name)} for name in sorted({row['channel'] for row in rows})],
            'days': [{'date': day, **totals(row for row in rows if str(row['day']) == day)}
                     for day in sorted({str(row['day']) for row in rows})]}


def period(since, until):
    try:
        first, last = frappe.utils.getdate(since), frappe.utils.getdate(until)
    except (ValueError, frappe.ValidationError):
        raise ToolError('Give real dates as YYYY-MM-DD') from None
    if not 0 <= (last - first).days < MAX_DAYS:
        raise ToolError(f'Choose a period of 1 to {MAX_DAYS} days: since is the first day and until the last')
    return first, last


def scoped(first, last, channel, fields):
    """The messages of the period that the user may list."""
    from relay_core.timeline import timeline_time
    query = frappe.qb.get_query('Relay Message', fields=fields, filters={'channel': channel} if channel else {},
                                ignore_permissions=False, order_by='', limit=0)
    return query.where((timeline_time() >= str(first)) & (timeline_time() < str(frappe.utils.add_days(last, 1))))


def grouped(first, last, channel):
    from pypika.functions import Count, Date
    from relay_core.timeline import timeline_time
    rows = scoped(first, last, channel, ['channel', 'direction', 'status']).select(Date(timeline_time()).as_('day')).as_('scoped')
    keys = [rows.channel, rows.direction, rows.status, rows.day]
    return frappe.qb.from_(rows).select(*keys, Count('*').as_('messages')).groupby(*keys).run(as_dict=True)


def chats(first, last, channel):
    from pypika import Case
    from pypika.functions import Count
    rows = scoped(first, last, channel, ['relay_contact', 'direction']).as_('scoped')
    incoming = Case().when(rows.direction == 'Incoming', rows.relay_contact)
    total, wrote = frappe.qb.from_(rows).select(Count(rows.relay_contact).distinct(), Count(incoming).distinct()).run()[0]
    return {'chats': total, 'chats_with_incoming': wrote}


def totals(rows):
    rows = list(rows)
    return {'incoming': sum(row['messages'] for row in rows if row['direction'] == 'Incoming'),
            'outgoing': sum(row['messages'] for row in rows if row['direction'] == 'Outgoing'),
            'failed': sum(row['messages'] for row in rows if row['direction'] == 'Outgoing' and row['status'] == 'Failed')}
