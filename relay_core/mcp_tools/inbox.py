"""Chat list, unread messages, history, read state and internal notes."""
from relay_core.mcp_tools.channel_rules import reply_rules, send_tools
from relay_core.mcp_tools.reach import channel_types, reachable
from relay_core.mcp_tools.registry import (CURSOR, FLAG, NAME_FIELD, PAGE_LIMIT, PAGING, READ, REQUEST_KEY, WRITE, Blocks, ToolError,
                                           limit, obj, tool)

CONTACT = {'type': 'string', 'pattern': '^RELAY-CON-[0-9]{10}$', 'description': 'Relay Contact id, RELAY-CON-##########.'}
MESSAGE = {'type': 'string', 'pattern': '^RELAY-MSG-[0-9]{10}$', 'description': 'Relay Message id, RELAY-MSG-##########.'}
MESSAGE_FIELDS = ('name', 'direction', 'content', 'message_type', 'status', 'creation', 'sent_at', 'channel', 'transcript',
                  'delivery_error', 'business_doctype', 'business_name', 'sent_by', 'via', 'client')
CHAT_FIELDS = ('name', 'display_name', 'unread', 'channel', 'provider', 'business', 'latest_preview', 'latest_at', 'starred',
               'folder', 'assignment', 'unlinked')
UNREAD_PER_CHAT = 10
# A list gives at most this much of one message; an email can have 100,000 characters.
LIST_CHARACTERS = 10_000
# An image block is at most 5 MB of base64; one media answer stays inside it.
MEDIA_MAX_BYTES = 3_750_000
IMAGE_TYPES = ('image/jpeg', 'image/png', 'image/webp', 'image/gif')
DOCUMENT_MAX_BYTES = 10 * 1024 * 1024


def brief(row, fields=MESSAGE_FIELDS):
    return {key: row.get(key) for key in fields if key in row}


def listed(row, fields=MESSAGE_FIELDS):
    """A message of a list: a very long text is cut and marked."""
    subject = email_subject(row)
    row = {**brief(row, fields), **({'subject': subject} if subject else {})}
    if len(row.get('content') or '') > LIST_CHARACTERS:
        row.update(content=row['content'][:LIST_CHARACTERS], content_truncated=True)
    return row


def email_subject(row):
    from relay_core.messaging import object_value
    content = object_value(row.get('message_data') or {})
    return ((content.get('email') or content).get('subject') or object_value(row.get('provider_context') or {}).get('subject')
            if isinstance(content, dict) else None)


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
    'returns': '{chats: [{contact, display_name, unread, channel, provider: type of that channel, business, messages: [{name, '
               'channel, channel_type, content, message_type, sent_at: when the customer wrote}]}], next: {after} or null, total: chats with unread messages on all pages}. At most limit chats, '
               '10 messages per chat and limit messages in all; call again with next until it is null. Chats whose newest '
               'unread are not incoming are left out, so total is an upper bound of the chats listed.',
    'errors': '"Not permitted" without a Relay role.'})
def messages_list_unread(channel=None, limit=20, after=None):
    from relay_core.inbox import directory
    page = directory(mode='unread', channel=channel, after=after, limit=limit, with_total=1)
    newest = newest_of(page['items'], channel)
    chats, left, rest = [], limit, page['next']
    for position, row in enumerate(page['items']):
        count = min(row.get('unread') or 0, UNREAD_PER_CHAT, left)
        incoming = unread_of(row['name'], count, channel, newest.get(row['name'])) if count else []
        if incoming:
            left -= len(incoming)
            chats.append({'contact': row['name'], **brief(row, ('display_name', 'unread', 'channel', 'provider', 'business')), 'messages': incoming})
        if left <= 0 and position + 1 < len(page['items']):
            rest = {'after': row['name']}  # The chats after this one come with the next call.
            break
    types = channel_types({message['channel'] for chat in chats for message in chat['messages'] if message.get('channel')})
    for message in (message for chat in chats for message in chat['messages']):
        message['channel_type'] = types.get(message.get('channel'))
    return {'chats': chats, 'next': rest, 'total': page['total']}


def newest_of(chats, channel):
    """{contact: its newest messages, oldest first} of a page of chats in one query. Empty for one chat, which unread_of reads."""
    import frappe

    from relay_core.business_access import _is_real_db
    from relay_core.message_display import business_choice_label
    from relay_core.timeline import page_query
    chats = [row for row in chats if row.get('unread')]
    if len(chats) < 2 or not _is_real_db():
        return {}
    fields = ['name', 'relay_contact', 'channel', 'content', 'direction', 'status', 'creation', 'sent_at', 'message_type', 'message_data',
              'provider_context', 'transcript', 'delivery_error', 'business_doctype', 'business_name']
    filters = {'channel': channel} if channel else {}
    pages = [page_query(fields, {**filters, 'relay_contact': row['name']}, min(row['unread'], UNREAD_PER_CHAT)) for row in chats]
    union = pages[0]
    for page in pages[1:]:
        union = union * page
    rows = union.run(as_dict=True)
    readable = set(frappe.get_list('Relay Channel', filters={'name': ['in', sorted({row.channel for row in rows if row.channel})]},
                                   pluck='name', order_by='', limit_page_length=0)) if rows else set()
    found = {}
    for row in sorted(rows, key=lambda row: (row.sent_at or row.creation, row.name)):
        if row.channel in readable:
            row.content = business_choice_label(row) or row.content
            found.setdefault(row.relay_contact, []).append(row)
    return found


def unread_of(contact, count, channel, newest=None):
    """The newest `count` customer messages, also when replies were sent between them. `newest` holds the last messages when they
    are read already."""
    from relay_core import api
    rows = [row for row in newest or [] if row.get('direction') == 'Incoming']
    for size in (count, UNREAD_PER_CHAT * 5):
        if len(rows) >= count:
            break
        rows = [row for row in api.messages(contact, limit=size, channel=channel)['items'] if row.get('direction') == 'Incoming']
    return [listed(row) for row in rows[-count:]]


@tool('messages_list', READ, obj({'contact': CONTACT, 'before': MESSAGE, 'channel': CURSOR, 'query': {'type': 'string', 'maxLength': 200},
                                  'limit': PAGE_LIMIT}, ('contact',)), {
    'summary': "Read one chat's messages, oldest first within the page, with the total that match. limit sets the page size "
               '(default 30, max 200).',
    'use_when': 'you need the conversation history of one contact.',
    'avoid_when': 'you need the messages of a whole business record; use records_messages.',
    'returns': '{items: messages with sent_by and via (mcp, automation, staff, system) on replies, has_more, first, last, '
               'total: messages of the chat that match channel and query}. Page back with before=first until has_more is false '
               'to read all. A text over 10,000 characters is cut, with content_truncated true; messages_read_one gives it whole.',
    'errors': '"Not permitted" or "Not found" for a chat outside the user\'s scope.'})
def messages_list(contact, before=None, channel=None, query='', limit=30):
    from relay_core.api import messages
    from relay_core.mcp_tools.coordination import with_actors
    page = messages(contact, before=before, channel=channel, limit=limit, query=query, with_total=1)
    return {'items': with_actors([listed(row) for row in page['items']]), 'has_more': page['has_more'], 'first': page['first'],
            'last': page['last'], 'total': page['total']}


@tool('messages_read_one', READ, obj({'message': MESSAGE}, ('message',)), {
    'summary': 'Read one message with its media details, five messages around it and the reply window state.',
    'use_when': 'before you reply to a message, to see its context and if free text is still allowed.',
    'avoid_when': 'you only need a list of messages; use messages_list.',
    'returns': '{message: full message, contact, before: [5], after: [5], reply_window: {open, ...}, claim: the active '
               'claim or null, channel: WhatsApp, Telegram or Email, channel_rules: what this channel can send and its rules, '
               'linked_user: {name, full_name} of the User the site '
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
            **with_rules(sender_user(message))}


def with_rules(sender):
    return {**sender, 'channel_rules': reply_rules(sender['channel'])}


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
    'returns': '{contact, company, business_record: {doctype, name, title, fields: [{label, value}]}, persona: '
               '{persona_name, instructions}: write as this, events: [{name, title, description, event_starts_on, '
               'event_ends_on, available_to}], knowledge: [{title, instructions}], skills: [{title, mode, instructions, '
               'reply_style}] the Relay AI follows in this chat, summary: {as_of, covers_until, this_week, last_week, '
               'this_month, facts, open_requests, older: counts of older summaries for memory_read, unsummarised: messages '
               'after covers_until}, mood: {mood, reason}, messages: [oldest first], reply_window: {open, ...}, '
               'staff_instructions: [{comment, body, author_name, created, files}]: newest Reply with AI notes of staff; '
               'follow them and send their files with chat_send_staff_file or chat_send_update_template, taken_over: true '
               'when staff took the chat over (send nothing then), channel, linked_user, channel_rules: what this channel '
               'can send and its rules, reply_to: {message, after_message, channel, address, send_with: [tools '
               'that reach the customer now]} to copy into the send, reachable: the same per channel of the person: '
               '[{channel, type, address, message, send_with}]; an empty send_with is closed now, tickets: '
               '[{ticket, subject, type, closed, need, facts}] of this chat for tickets_keep, never quote them, ticket_types, ticket_tags}. A section your user may not read, or that is switched '
               'off, is null; facts not in events, knowledge or the record are unknown.',
    'errors': '"Not found" or "Not permitted" for a chat outside the user\'s scope; "Too many knowledge instructions".'})
def reply_context(contact, limit=20):
    from relay_core import reply_context as context
    from relay_core.ai.hand_over import is_chat_taken_over
    from relay_core.identity import sender_user
    from relay_core.mcp_tools.coordination import with_actors
    result = context.read(contact, limit)
    items = result['messages']['items']
    incoming = result.pop('last_incoming', None)
    taken_over = is_chat_taken_over(contact)
    sender = with_rules(sender_user(incoming['name']) if incoming else {'channel': None, 'linked_user': None})
    return {**result, 'messages': with_actors([listed(row) for row in items]), 'taken_over': taken_over, **sender,
            'reply_to': reply_to(items, incoming, sender['channel'], result.get('reply_window') or {}, taken_over),
            'reachable': reachable(contact), 'skills': skills_of(incoming['name']) if incoming else None,
            **tickets_of(incoming['name'] if incoming else None)}


def tickets_of(message):
    """What an agent needs to keep each problem of the chat in its own ticket."""
    import frappe

    from relay_core import ticket_problems, ticket_settings
    chat = frappe.db.get_value('Relay Message', message, ['relay_contact', 'channel', 'business_name'], as_dict=True) if message else None
    return {'tickets': ticket_problems.for_ai(chat, check=True) if chat else [], 'ticket_types': ticket_settings.types_for_ai(),
            'ticket_tags': ticket_settings.tag_names()}


def reply_to(items, incoming, channel_type, window, taken_over):
    """The arguments of a reply in this chat; None before the customer wrote."""
    if not incoming:
        return None
    return {'message': incoming['name'], 'after_message': max(row['name'] for row in items), 'channel': incoming['channel'],
            'address': incoming['sender_endpoint'],
            'send_with': [] if taken_over else send_tools(channel_type, window.get('open'))}


def skills_of(message):
    """The AI skills that serve the chat of a message, as far as the user may read them; null while AI features are off."""
    import frappe

    from relay_core import ai_features
    from relay_core.ai.matching import candidates
    if not ai_features.is_enabled() or not frappe.has_permission('Relay AI Skill', 'read'):
        return None
    try:
        skills = candidates(frappe.get_doc('Relay Message', message), without_business=True)
    except ValueError:  # More skills than the Relay AI itself would consider.
        return None
    return [brief(skill.as_dict(), ('name', 'title', 'mode', 'target', 'instructions', 'reply_style')) for skill in skills
            if skill.has_permission('read')]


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


def note_key(request_key):
    """Core notes take keys of 16-100 characters; a shorter or longer key of the agent gets a fixed one."""
    import hashlib
    return request_key if 16 <= len(request_key) <= 100 else hashlib.sha256(request_key.encode()).hexdigest()


@tool('chat_comment_list', READ, obj({'contact': CONTACT, 'before': {'type': 'string', 'pattern': '^RELAY-NOTE-[0-9]{10}$',
                                                                     'description': 'The next value of the previous page.'}},
                                     ('contact',)), {
    'summary': 'Read the internal notes colleagues left on a chat, oldest first, 30 per page from the newest. The customer never sees them.',
    'use_when': 'before you take a chat over, or when the user asks what the team said about a customer.',
    'avoid_when': 'you need the messages with the customer; use messages_list.',
    'returns': '{items: [{name, body, author, author_name, creation, messages, mentions, assigned_to, task_status}], next: pass '
               'as before for older notes, or null}.',
    'errors': '"Not found" or "Not permitted" for a chat outside the user\'s scope.'})
def chat_comment_list(contact, before=None):
    from relay_core.collaboration import comments
    page = comments(contact, before=before)
    fields = ('name', 'body', 'deleted', 'author', 'author_name', 'creation', 'messages', 'reply_to', 'mentions', 'assigned_to',
              'task_status', 'ai_instruction')
    return {'items': [brief(row, fields) for row in page['items']], 'next': page['before']}


@tool('chat_comment_add', WRITE, obj({'contact': CONTACT, 'body': {'type': 'string', 'minLength': 1, 'maxLength': 4000,
                                                                   'description': 'The note, in plain text.'},
                                      'request_key': REQUEST_KEY,
                                      'messages': {'type': 'array', 'items': MESSAGE, 'maxItems': 20,
                                                   'description': 'Messages of this chat the note is about.'},
                                      'mentions': {'type': 'array', 'items': NAME_FIELD, 'maxItems': 10,
                                                   'description': 'User emails to notify; chat_options kind colleague lists them.'}},
                                     ('contact', 'body', 'request_key')), {
    'summary': 'Add an internal note to a chat for colleagues. The customer never sees it.',
    'use_when': 'you want to leave a summary, a hand-over or mention a colleague.',
    'avoid_when': 'you want to answer the customer; use chat_send_text.',
    'returns': 'the saved note.',
    'errors': '"Comment request key was already used" when a key is reused for other text; "A selected colleague cannot '
              'access this conversation".'})
def chat_comment_add(contact, body, request_key, messages=None, mentions=None):
    from relay_core.collaboration import add
    return add(contact, body, note_key(request_key), messages=messages, mentions=mentions)


@tool('message_feedback_add', WRITE, obj({'message': MESSAGE, 'text': {'type': 'string', 'minLength': 1, 'maxLength': 4000,
                                                                       'description': 'The feedback, in plain text.'},
                                          'request_key': REQUEST_KEY},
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
    return add(message, note_key(request_key), text=text)


@tool('message_feedback_list', READ, obj({'message': MESSAGE}, ('message',)), {
    'summary': 'Read the feedback saved on one message, oldest first, with who gave it, voice note transcripts and file names.',
    'use_when': 'before you add feedback, or when the owner asks what was said about a message.',
    'avoid_when': 'you need the chat\'s internal notes; use chat_comment_list.',
    'returns': '{message, author: {kind (Staff, AI, Automation or Contact), user}, feedback_allowed, items: [{name, text, '
               'transcript, transcript_status, given_by, given_by_name, memory, learned, learn_reason, creation, files: '
               '[{name, file_name, file_size, voice}]}]}.',
    'errors': '"Not permitted" for a chat you cannot read.'})
def message_feedback_list(message):
    from relay_core.message_feedback import read
    return read(message)
