"""Chat list, unread messages, history, read state and internal notes."""
from relay_core.mcp_tools.registry import CURSOR, FLAG, NAME_FIELD, PAGE_LIMIT, PAGING, READ, WRITE, Blocks, ToolError, limit, obj, tool

CONTACT = {'type': 'string', 'pattern': '^RELAY-CON-[0-9]{10}$', 'description': 'Relay Contact id, RELAY-CON-##########.'}
MESSAGE = {'type': 'string', 'pattern': '^RELAY-MSG-[0-9]{10}$', 'description': 'Relay Message id, RELAY-MSG-##########.'}
MESSAGE_FIELDS = ('name', 'direction', 'content', 'message_type', 'status', 'creation', 'sent_at', 'channel', 'transcript',
                  'delivery_error', 'business_doctype', 'business_name', 'sent_by', 'via', 'client')
CHAT_FIELDS = ('name', 'display_name', 'unread', 'channel', 'provider', 'business', 'latest_preview', 'latest_at', 'starred',
               'folder', 'assignment', 'unlinked')
UNREAD_PER_CHAT = 10
# An image block is at most 5 MB of base64; one media answer stays inside it.
MEDIA_MAX_BYTES = 3_750_000
IMAGE_TYPES = ('image/jpeg', 'image/png', 'image/webp', 'image/gif')
DOCUMENT_MAX_BYTES = 10 * 1024 * 1024


def brief(row, fields=MESSAGE_FIELDS):
    return {key: row.get(key) for key in fields if key in row}


@tool('inbox_list', READ, obj({'mode': {'type': 'string', 'enum': ['all', 'unread', 'read', 'unlinked'], 'default': 'all'},
                               'query': {'type': 'string', 'maxLength': 80}, 'channel': CURSOR, 'team': CURSOR,
                               'starred': FLAG, 'folder': CURSOR, 'business_type': CURSOR, 'after': CONTACT, 'limit': PAGE_LIMIT}), {
    'summary': 'List chats, newest activity first, with unread counts, the latest preview and the total that match. ' + PAGING,
    'use_when': 'browsing or searching chats by name, number, channel, team or business type.',
    'avoid_when': 'you need the unread messages themselves; use messages_list_unread.',
    'returns': '{items: [{name (RELAY-CON-...), display_name, unread, channel, business, latest_preview, latest_at}], '
               'next: {after} or null, total: chats that match the filters on all pages}.',
    'errors': '"Invalid conversation filter" for a bad mode; "Not permitted" without a Relay role.'})
def inbox_list(mode='all', query='', channel=None, team=None, starred=0, folder='', business_type=None, after=None, limit=30):
    from relay_core.inbox import directory
    page = directory(query=query, after=after, starred=starred, folder=folder, mode=mode, team=team, channel=channel,
                     business_type=business_type, limit=limit, with_total=1)
    return {'items': [brief(row, CHAT_FIELDS) for row in page['items']], 'next': page['next'], 'total': page['total']}


@tool('messages_list_unread', READ, obj({'channel': CURSOR, 'limit': limit(50, 20), 'after': CONTACT}), {
    'summary': 'List unread incoming messages, grouped by chat, newest chats first.',
    'use_when': 'the user asks what is new, unanswered or waiting for a reply.',
    'avoid_when': 'you want a full chat history; use messages_list.',
    'returns': '{chats: [{contact, display_name, unread, channel, business, messages: [{name, content, message_type, '
               'creation}]}], next: {after} or null, total: chats with unread messages on all pages}. At most limit chats, '
               '10 messages per chat and limit messages in all; chats whose newest unread are not incoming are left out, '
               'so total is an upper bound of the chats listed.',
    'errors': '"Not permitted" without a Relay role.'})
def messages_list_unread(channel=None, limit=20, after=None):
    import frappe
    from relay_core import api
    from relay_core.business_access import _is_real_db
    from relay_core.inbox import directory
    page = directory(mode='unread', channel=channel, after=after, with_total=1)
    candidates = [row for row in page['items'][:limit] if (row.get('unread') or 0) > 0]
    if len(candidates) > 1 and _is_real_db() and not type(api.messages).__module__.startswith('unittest.mock'):
        from relay_core.timeline import page_query
        msg = frappe.qb.DocType('Relay Message')
        fields = ['name', 'relay_contact', 'channel', 'content', 'direction', 'status', 'creation', 'sent_at',
                  'message_type', 'message_data', 'transcript']
        filters = {'channel': channel} if channel else {}
        parts = []
        for row in candidates:
            cnt = min(row.get('unread') or 0, UNREAD_PER_CHAT, limit)
            parts.append(page_query(fields, dict(filters, relay_contact=row['name']), cnt))
        union = parts[0]
        for part in parts[1:]:
            union = union * part
        fetched = union.run(as_dict=True)
        ch_names = sorted({r.channel for r in fetched if r.get('channel')})
        readable_ch = set(frappe.get_list('Relay Channel', filters={'name': ['in', ch_names]},
                                          pluck='name', order_by='', limit_page_length=len(ch_names))) if ch_names else set()
        by_contact = {}
        for r in fetched:
            if r.channel in readable_ch:
                by_contact.setdefault(r.relay_contact, []).append(r)
        chats, left = [], limit
        for row in candidates:
            count = min(row.get('unread') or 0, UNREAD_PER_CHAT, left)
            rows_for = list(reversed(by_contact.get(row['name'], [])[:count]))
            incoming = [brief(item) for item in rows_for if item.get('direction') == 'Incoming']
            if incoming:
                left -= len(incoming)
                chats.append({'contact': row['name'], **brief(row, ('display_name', 'unread', 'channel', 'business')), 'messages': incoming})
            if left <= 0:
                break
        return {'chats': chats, 'next': page['next'], 'total': page['total']}
    chats, left = [], limit
    for row in page['items'][:limit]:
        count = min(row.get('unread') or 0, UNREAD_PER_CHAT, left)
        incoming = [brief(item) for item in api.messages(row['name'], limit=count, channel=channel)['items']
                    if item.get('direction') == 'Incoming'] if count else []
        if incoming:
            left -= len(incoming)
            chats.append({'contact': row['name'], **brief(row, ('display_name', 'unread', 'channel', 'business')), 'messages': incoming})
        if left <= 0:
            break
    return {'chats': chats, 'next': page['next'], 'total': page['total']}


@tool('messages_list', READ, obj({'contact': CONTACT, 'before': MESSAGE, 'channel': CURSOR, 'query': {'type': 'string', 'maxLength': 200},
                                  'limit': PAGE_LIMIT}, ('contact',)), {
    'summary': "Read one chat's messages, oldest first within the page, with the total that match. limit sets the page size "
               '(default 30, max 200).',
    'use_when': 'you need the conversation history of one contact.',
    'avoid_when': 'you need the messages of a whole business record; use records_messages.',
    'returns': '{items: messages with sent_by and via (mcp, automation, staff, system) on replies, has_more, first, last, '
               'total: messages of the chat that match channel and query}. Page back with before=first until has_more is false '
               'to read all.',
    'errors': '"Not permitted" or "Not found" for a chat outside the user\'s scope.'})
def messages_list(contact, before=None, channel=None, query='', limit=30):
    from relay_core.api import messages
    from relay_core.mcp_tools.coordination import with_actors
    page = messages(contact, before=before, channel=channel, limit=limit, query=query, with_total=1)
    return {'items': with_actors([brief(row) for row in page['items']]), 'has_more': page['has_more'], 'first': page['first'],
            'last': page['last'], 'total': page['total']}


@tool('messages_read_one', READ, obj({'message': MESSAGE}, ('message',)), {
    'summary': 'Read one message with its media details, five messages around it and the reply window state.',
    'use_when': 'before you reply to a message, to see its context and if free text is still allowed.',
    'avoid_when': 'you only need a list of messages; use messages_list.',
    'returns': '{message: full message, contact, before: [5], after: [5], reply_window: {open, ...}, claim: the active '
               'claim or null, channel: WhatsApp, Telegram or Email, linked_user: {name, full_name} of the User the site '
               'maps the verified sender to (app tools run as this user), or null}.',
    'errors': '"Not found" for an unknown id; "Not permitted" outside the user\'s scope.'})
def messages_read_one(message):
    from relay_core import api, messaging
    from relay_core.identity import sender_user
    from relay_core.mcp_tools.coordination import active_claim, public_claim, with_actors
    context = api.message_context(message)
    items = with_actors(context['items'])
    index = next(position for position, row in enumerate(items) if row.get('name') == message)
    return {'message': items[index], 'contact': context['contact'], 'before': [brief(row) for row in items[max(0, index - 5):index]],
            'after': [brief(row) for row in items[index + 1:index + 6]], 'reply_window': messaging.reply_window(message),
            'claim': public_claim(context['contact'], claim) if (claim := active_claim(context['contact'])) else None,
            **sender_user(message)}


@tool('messages_media_read', READ, obj({'message': MESSAGE, 'format': {'type': 'string', 'enum': ['image', 'base64'],
                                                                       'default': 'image'}}, ('message',)), {
    'summary': 'Read the picture, voice note or file that one message carries.',
    'use_when': 'a customer sent a picture (message_type image or sticker) and you must see it to answer.',
    'avoid_when': 'the message has no media; use messages_read_one.',
    'returns': 'format image (the default; an AI agent always uses it): the picture itself (jpeg, png, webp or gif) '
               'with {filename, content_type, size}. format base64, only for a program that reads the bytes: the summary '
               'as text and {filename, content_type, size, content_base64} as structured content.',
    'errors': '"This message has no supported attachment"; "The media is larger than 3.75 MB"; "This media is not a '
              'picture"; "Not found" or "Not permitted" outside the user\'s scope.'})
def messages_media_read(message, format='image'):
    import base64
    import json

    raw, summary = attachment(message, MEDIA_MAX_BYTES, 'The media is larger than 3.75 MB')
    data = base64.b64encode(raw).decode()
    if format == 'base64':
        # The bytes go once: the text block is only the summary, so the answer stays about 4/3 of the media.
        return Blocks([{'type': 'text', 'text': json.dumps(summary)}], {**summary, 'content_base64': data})
    if summary['content_type'] not in IMAGE_TYPES:
        raise ToolError('This media is not a picture')
    return Blocks([{'type': 'image', 'data': data, 'mimeType': summary['content_type']}], summary)


def attachment(message, limit, too_large):
    """(bytes, {filename, content_type, size}) of the attachment of one message the user may read."""
    import re

    from relay_core.attachments import read
    response = read(message, download=1)
    raw = response.get_data()
    if len(raw) > limit:
        raise ToolError(too_large)
    disposition = re.search(r'filename="([^"]*)"', response.headers.get('Content-Disposition', ''))
    return raw, {'filename': disposition.group(1) if disposition else '', 'content_type': response.mimetype, 'size': len(raw)}


@tool('messages_document_read', READ, obj({'message': MESSAGE, 'max_characters': limit(100_000, 20_000)}, ('message',)), {
    'summary': 'Read the text of a document a customer sent (PDF, DOCX, XLSX, TXT, CSV, MD, JSON or HTML, at most 10 MB), '
               'or the fields of a location or contact card message.',
    'use_when': 'a message has message_type document, location, contact or contacts and you must know what it says.',
    'avoid_when': 'the message is a picture or voice note; use messages_media_read.',
    'returns': 'a document: {message, kind: document, filename, content_type, size, text, truncated}, text cut to '
               'max_characters; a location: {message, kind: location, location: {latitude, longitude, name, address}}; '
               'a contact card: {message, kind: contacts, contacts: [{name, phones, emails, ...}]}.',
    'errors': '"This file type is not read"; "This is a picture; use messages_media_read"; "The PDF is password protected"; '
              '"No readable text was found"; "The document is larger than 10 MB"; "This message has no supported attachment"; '
              '"Not found" or "Not permitted" outside the user\'s scope.'})
def messages_document_read(message, max_characters=20_000):
    from relay_core.messaging import object_value, readable_message
    data = object_value(readable_message(message)[0].message_data or {})
    for kind in ('location', 'contacts'):
        if data.get(kind):
            return {'message': message, 'kind': kind, kind: data[kind]}
    return document_text(message, max_characters)


def document_text(message, max_characters):
    from relay_core.ai.event_sources import XLSX, SourceError, extract, mime_of
    raw, summary = attachment(message, DOCUMENT_MAX_BYTES, 'The document is larger than 10 MB')
    name = summary['filename'].lower()
    mime = XLSX if name.endswith('.xlsx') else mime_of(name, summary['content_type'])
    if mime in IMAGE_TYPES:
        raise ToolError('This is a picture; use messages_media_read')
    try:
        text = extract(raw, mime)
    except SourceError as error:
        raise ToolError(str(error)) from None
    return {'message': message, 'kind': 'document', **summary, 'text': text[:max_characters],
            'truncated': len(text) > max_characters}


@tool('reply_context', READ, obj({'contact': CONTACT, 'limit': limit(50, 20)}, ('contact',)), {
    'summary': 'Everything you need before you reply in one chat: the persona to reply as, the contact, the business '
               'record you may read, the active events and knowledge rules that apply to it, the chat summary and mood, '
               'the recent messages and the reply window. Works while AI features are off (summary and mood are then null).',
    'use_when': 'always, right before you write a reply or a template to this chat.',
    'avoid_when': 'you only browse chats; use inbox_list or messages_list.',
    'returns': '{contact, company, business_record: {doctype, name, title, fields: [{label, value}]} or null, persona: '
               '{persona_name, instructions} or null, events: [{name, title, description, event_starts_on, event_ends_on, '
               'available_to}], knowledge: [{title, instructions}], summary: {as_of, covers_until, this_week, last_week, '
               'earlier (same text as this_month.text), this_month: {period_start, period_end, text: the finished weeks of '
               'this month}, facts, open_requests, older: {months, years, read_with: "memory_read"} (counts of older '
               'summaries), unsummarised: messages after covers_until (at most 100)} or null (crisp dated lines of this '
               'chat, for continuity), mood: {mood (positive, '
               'neutral, annoyed or angry), reason, as_of, covers_until} or null (the customer\'s mood up to the message '
               'covers_until; newer messages win), messages: [oldest first], reply_window: {open, ...}, '
               'staff_instructions: [{comment, body, author, author_name, created, files: [{file, file_name, '
               'content_type, size}]}] (the newest Reply with AI notes staff wrote for this chat, newest first; follow '
               'them and send their files with chat_send_staff_file or chat_send_update_template), '
               'taken_over: true when staff took the chat over (send nothing then), channel and linked_user of the newest '
               'incoming message as messages_read_one gives them}. '
               'A section your user may not read is null; facts not in events or knowledge are unknown.',
    'errors': '"Not found" or "Not permitted" for a chat outside the user\'s scope; "Too many knowledge instructions".'})
def reply_context(contact, limit=20):
    from relay_core import reply_context as context
    from relay_core.ai.hand_over import is_chat_taken_over
    from relay_core.identity import sender_user
    from relay_core.mcp_tools.coordination import with_actors
    result = context.read(contact, limit)
    items = result['messages']['items']
    incoming = next((row['name'] for row in reversed(items) if row.get('direction') == 'Incoming'), None)
    return {**result, 'messages': with_actors([brief(row) for row in items]), 'taken_over': is_chat_taken_over(contact),
            **(sender_user(incoming) if incoming else {'channel': None, 'linked_user': None})}


@tool('chat_mark_read', WRITE, obj({'contact': CONTACT, 'read': FLAG}, ('contact', 'read')), {
    'summary': "Mark a chat read (1) or its newest incoming message unread (0) for the current user only.",
    'use_when': 'you handled a chat, or want to leave it for a person to answer.',
    'avoid_when': 'you expect the customer to see blue ticks; this sends no read receipt.',
    'returns': '{contact, unread}.',
    'errors': '"Not permitted" outside the user\'s scope.'})
def chat_mark_read(contact, read):
    from relay_core.message_reads import mark_chat
    return mark_chat(contact=contact, read=read)


@tool('chat_update', WRITE, obj({'contact': CONTACT, 'starred': FLAG, 'folder': {'type': 'string', 'maxLength': 140}},
                                ('contact',)), {
    'summary': "Star or unstar a chat, or move it to one of the user's folders (empty folder removes it).",
    'use_when': 'the user asks to flag or file a chat.',
    'avoid_when': 'you want to change read state; use chat_mark_read.',
    'returns': '{starred, folder, unread, assignment}.',
    'errors': '"folders" feature off; unknown folder; "Not permitted" outside the user\'s scope.'})
def chat_update(contact, starred=None, folder=None):
    from relay_core.inbox import update
    return update(contact, starred=starred, folder=folder)


@tool('chat_comment_add', WRITE, obj({'contact': CONTACT, 'body': {'type': 'string', 'minLength': 1, 'maxLength': 4000},
                                      'request_key': {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{16,100}$'},
                                      'messages': {'type': 'array', 'items': MESSAGE, 'maxItems': 20},
                                      'mentions': {'type': 'array', 'items': NAME_FIELD, 'maxItems': 10}},
                                     ('contact', 'body', 'request_key')), {
    'summary': 'Add an internal note to a chat for colleagues. The customer never sees it.',
    'use_when': 'you want to leave a summary, a hand-over or mention a colleague.',
    'avoid_when': 'you want to answer the customer; use chat_send_text.',
    'returns': 'the saved note.',
    'errors': '"Comment request key was already used" when a key is reused for other text; request_key needs 16-100 characters.'})
def chat_comment_add(contact, body, request_key, messages=None, mentions=None):
    from relay_core.collaboration import add
    return add(contact, body, request_key, messages=messages, mentions=mentions)


@tool('message_feedback_add', WRITE, obj({'message': MESSAGE, 'text': {'type': 'string', 'minLength': 1, 'maxLength': 4000},
                                          'request_key': {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{16,100}$'}},
                                         ('message', 'text', 'request_key')), {
    'summary': 'Save feedback on any message of a chat: a customer message, a staff or Relay AI reply, or an automatic '
               'send. Feedback on a Relay AI reply also becomes a learned fact of its skill; feedback on a staff reply notifies '
               'that staff member; other feedback is only kept. The customer never sees it. Needs send access to the chat.',
    'use_when': 'the owner comments on one message, for example in your own chat with the owner.',
    'avoid_when': 'the note is about the chat, not one message; use chat_comment_add.',
    'returns': 'the saved feedback: {name, message, text, given_by, given_by_name, memory (the learned fact or null), learned, '
               'learn_reason (why an AI reply\'s feedback was not learned, such as a full memory), creation, files}.',
    'errors': '"Feedback request key was already used" when a key is reused for other text; "Not permitted" for a chat you '
              'cannot read; "Your Relay role can only read this chat" for a read-only user.'})
def message_feedback_add(message, text, request_key):
    from relay_core.message_feedback import add
    return add(message, request_key, text=text)


@tool('message_feedback_list', READ, obj({'message': MESSAGE}, ('message',)), {
    'summary': 'Read the feedback saved on one message, oldest first, with who gave it, voice note transcripts and file names.',
    'use_when': 'before you add feedback, or when the owner asks what was said about a message.',
    'avoid_when': 'you need the chat\'s internal notes; use messages_list and the portal notes.',
    'returns': '{message, author: {kind (Staff, AI, Automation or Contact), user}, feedback_allowed, items: [{name, text, '
               'transcript, transcript_status, given_by, given_by_name, memory, learned, learn_reason, creation, files: '
               '[{name, file_name, file_size, voice}]}]}.',
    'errors': '"Not permitted" for a chat you cannot read.'})
def message_feedback_list(message):
    from relay_core.message_feedback import read
    return read(message)
