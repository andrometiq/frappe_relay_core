"""Channels, feature state, workspace activity and business record tools."""
from relay_core.mcp_tools.registry import CURSOR, NAME_FIELD, PAGE_LIMIT, PAGING, READ, limit, obj, tool


@tool('channels_list', READ, obj({}), {
    'summary': 'List the Relay Channels (WhatsApp numbers, Telegram bots, mailboxes) of this site, with what each can send and its rules.',
    'use_when': 'a send, template or campaign needs a channel name, or you need to know if a channel has templates, '
                'tap buttons, a reply window or a file type.',
    'avoid_when': 'you need contacts or chats; use contacts_search or inbox_list.',
    'returns': '{items: [{name, channel: type, enabled, label, address, is_default}], channel_rules: {type: {text_characters, '
               'files_mb, tap_buttons, templates, reply_window_hours, bulk_campaigns, reactions, rules: [sentences]}}}.',
    'errors': '"Not permitted" when the user has no Relay role.'})
def channels_list():
    from relay_core.api import channel_options
    from relay_core.mcp_tools.channel_rules import reply_rules
    page = channel_options()
    return {**page, 'channel_rules': {kind: reply_rules(kind) for kind in sorted({row['channel'] for row in page['items']})}}


@tool('settings_read', READ, obj({}), {
    'summary': 'Read which user you are signed in as, what that user may do and which Relay features are on. Read only.',
    'use_when': 'a tool needs your own user (such as execution_user of a flow), or checking if campaigns, flows, folders or AI are available before using those tools.',
    'avoid_when': 'you want to change a setting; settings cannot be changed over MCP.',
    'returns': '{user: your login, connection: Hub link state and feature switches, capabilities: roles, enabled channels, file size limit}.',
    'errors': '"Not permitted" without a Relay role.'})
def settings_read():
    import frappe
    from relay_core import api, settings
    return {'user': frappe.session.user, 'connection': settings.connection(), 'capabilities': api.capabilities()}


@tool('account_overview', READ, obj({}), {
    'summary': 'Read the current unread queue counts and a quick look at the newest 500 messages of the last 7 days.',
    'use_when': 'the user asks what waits now or how the inbox looks today.',
    'avoid_when': 'you need exact numbers for a period (reports_activity) or the messages themselves (messages_list_unread).',
    'returns': '{activity: {days, has_more: true when there were more than 500 messages, so the counts are too low, directions, '
               'statuses, daily}, queues: {all, unread, read, unread_messages}}.',
    'errors': '"Not permitted" without a Relay role.'})
def account_overview():
    from relay_core import overview, queue_counts
    return {'activity': overview.read(), 'queues': queue_counts.read()}


@tool('records_types', READ, obj({}), {
    'summary': 'List the business record types (DocTypes such as Customer) the user can open in Relay.',
    'use_when': 'before records_list, or to fill business_doctype in another tool.',
    'avoid_when': 'you already know the DocType name.',
    'returns': '{items: [doctype name]}.',
    'errors': '"Not permitted" without a Relay role.'})
def records_types():
    from relay_core.api import business_types
    return business_types()


@tool('records_list', READ, obj({'doctype': NAME_FIELD, 'query': {'type': 'string', 'maxLength': 80}, 'after': CURSOR,
                                 'limit': PAGE_LIMIT}, ('doctype',)), {
    'summary': 'Search the business records of one type by name, with or without chats. ' + PAGING,
    'use_when': 'finding a record (for example a customer) to read its chats or to link a contact to it.',
    'avoid_when': 'you search for a person; use contacts_search.',
    'returns': '{items: [{name}], next: cursor for after or null, total: records that match on all pages}.',
    'errors': '"Not permitted" for a type that is not enabled for the user.'})
def records_list(doctype, query='', after=None, limit=30):
    from relay_core.business_inbox import records
    return records(doctype, query, after, limit=limit, with_total=1)


@tool('records_messages', READ, obj({'doctype': NAME_FIELD, 'name': NAME_FIELD, 'before': CURSOR, 'channel': CURSOR,
                                     'limit': limit(100, 50)}, ('doctype', 'name')), {
    'summary': 'Read messages across every chat linked to one business record, oldest first in the page.',
    'use_when': 'the user asks what was discussed with a customer or another business record.',
    'avoid_when': 'you know the one chat; use messages_list.',
    'returns': '{items: messages, has_more, first, last}. Page back with before=first.',
    'errors': '"Not found" or "Not permitted" for a record the user cannot read.'})
def records_messages(doctype, name, before=None, channel=None, limit=50):
    from relay_core.business_inbox import messages
    return messages(doctype, name, before=before, channel=channel, limit=limit)


@tool('memory_read', READ, obj({
        'contact': {'type': 'string', 'pattern': '^RELAY-CON-[0-9]{10}$',
                    'description': 'Relay Contact id: reads the chat of its newest message, as reply_context does.'},
        'record_doctype': NAME_FIELD, 'record_name': NAME_FIELD,
        'level': {'type': 'string', 'enum': ['week', 'month', 'year', 'day'], 'default': 'month',
                  'description': 'day is read as week.'},
        'before': {'type': 'string', 'pattern': '^[0-9]{4}-[0-9]{2}-[0-9]{2}$',
                   'description': 'The next value of the previous page: only periods that start before it.'},
        'limit': limit(12, 6)}), {
    'summary': 'Read older chat summaries, one per week, month or year, newest first; only rows whose last build '
               'succeeded. Give contact for one chat, or record_doctype and record_name for every chat of a business '
               'record. reply_context already gives this week, last week and this month; read months and years here '
               'when you need them. Needs AI features on; contact needs read access to every message of the chat, a '
               'record needs the Relay Communication Manager or Relay AI Admin role.',
    'use_when': 'you need what happened with a customer before this month, or reply_context summary.older counts rows.',
    'avoid_when': 'you need the exact messages; use messages_list or records_messages.',
    'returns': '{items: [{level, contact, period_start, period_end, summary, message_count, channel, company}], next: '
               'pass as before for older periods or null, total: rows of this level on all pages}. Summary lines are '
               '"- 03 Dec: what happened". A page never splits one period, so it may hold more than limit rows.',
    'errors': '"Not permitted" while AI features are off, for a chat the user cannot read in full, for a record '
              'without those roles or that the user cannot read; "Give contact, or record_doctype and record_name"; '
              '"Not found".'})
def memory_read(contact=None, record_doctype=None, record_name=None, level='month', before=None, limit=6):
    from relay_core.ai.contact_summary import period_rows
    return period_rows(contact, record_doctype, record_name, level, before, limit)


@tool('business_lookup_types', READ, obj({}), {
    'summary': 'List the business types the business lets you look up, with what each holds and which fields you may use.',
    'use_when': 'a customer asks for a business record you do not have, such as the nearest distributor; call it before business_lookup.',
    'avoid_when': 'you need the record linked to a chat; reply_context gives it.',
    'returns': '{items: [{business_type, description, search_fields, share_fields}]}.',
    'errors': '"Not permitted" without a Relay role.'})
def business_lookup_types():
    from relay_core.business_lookup import types
    return types()


@tool('business_lookup', READ, obj({'business_type': NAME_FIELD, 'filters': {
        'type': 'object', 'description': 'Field and value pairs, only on search_fields. Text fields match a part, any case.'},
        'query': {'type': 'string', 'maxLength': 80, 'description': 'Words to find in the text share fields.'},
        'limit': limit(10, 5)}, ('business_type',)), {
    'summary': 'Find records of one configured business type, such as distributors in a city. Returns only the share fields.',
    'use_when': 'a customer asks which business, place or person serves them; business_lookup_types names the type and fields.',
    'avoid_when': 'the type is not in business_lookup_types; tell the customer a person will help instead of guessing.',
    'returns': '{business_type, items: [{share field: value}]}, at most limit rows ordered by the first share field. '
               'Tell the customer only these values.',
    'errors': '"<type> has no agent lookup"; "Cannot search <type> by <field>; search fields: ..." for a field that is not a search field.'})
def business_lookup(business_type, filters=None, query='', limit=5):
    from relay_core.business_lookup import search
    return search(business_type, filters, query, limit)
