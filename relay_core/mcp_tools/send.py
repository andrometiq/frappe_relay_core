"""Customer sends. Every tool here reaches a real person, so each one needs a request_key and is idempotent on it."""
from relay_core.channels.contract import MEGABYTE
from relay_core.file_limits import encoded_length
from relay_core.mcp_tools.inbox import MESSAGE
from relay_core.mcp_tools.registry import CURSOR, FLAG, NAME_FIELD, READ, REQUEST_KEY, SEND, STRING, ToolError, obj, tool

CHANNEL = {'type': 'string', 'minLength': 1, 'maxLength': 140, 'description': 'Relay Channel name from channels_list.'}
NUMBER = {'type': 'string', 'pattern': '^\\+?[0-9]{8,16}$', 'description': 'Phone number with country code, digits only.'}
TEXT = {'type': 'string', 'minLength': 1, 'maxLength': 4096, 'description': 'The text as the customer reads it.'}
HTTPS = {'type': 'string', 'pattern': '^https://', 'maxLength': 2048, 'description': 'A public https:// link to the file.'}
EMAIL = {'type': 'string', 'pattern': '^[^@\\s]+@[^@\\s]+$', 'maxLength': 254}
OTHER_DATA = obj({'latitude': {'type': 'number'}, 'longitude': {'type': 'number'}, 'name': STRING, 'address': STRING,
                  'contacts': {'type': 'array', 'items': {'type': 'object'}, 'minItems': 1, 'maxItems': 5},
                  'emoji': {'type': 'string', 'maxLength': 100}, 'sticker_message': MESSAGE})
WINDOW_ERROR = '"reply window is closed" or "Outside the ... reply window" on a channel with a reply window: send chat_send_template'
SENT = ('{action, status, message: id of the sent message or null, next_step: only when it is not sent yet or failed}. Status '
        'Submitted is sent; Rejected is NOT sent; Uncertain or Queued: follow next_step. A send that did not go out is not an '
        'error result, so read status before you tell the user. The same request_key returns the first result.')
KEY_ERROR = '"Request key was already used for different content"'
CHOICE = obj({'id': {'type': 'string', 'minLength': 1, 'maxLength': 80, 'description': 'The selection_id a tap returns.'},
              'title': {'type': 'string', 'minLength': 1, 'maxLength': 72, 'description': 'At most 20 characters for buttons.'}},
             ('id', 'title'))
# A file goes base64 in one MCP request of at most 7 MB.
FILE_MAX_BYTES = 5 * MEGABYTE
FILE_KINDS = {'image': 'photo', 'video': 'video', 'audio': 'audio', 'document': 'document'}


@tool('chat_send_text', SEND, obj({'message': MESSAGE, 'text': TEXT, 'request_key': REQUEST_KEY, 'quote': FLAG,
                                   'via': {'type': 'string', 'maxLength': 140, 'description': 'auto, or a channel name to send '
                                           'from another number of the same person.'}},
                                  ('message', 'text', 'request_key')), {
    'summary': 'Reply with text in the chat of one message, on any channel (WhatsApp, Telegram or Email). Recipient and '
               'channel come from that message; on Email the reply goes into the same thread with the same subject.',
    'use_when': 'answering a customer after the user agreed to the text. Copy message and after_message from reply_context reply_to.',
    'avoid_when': 'reply_context reply_window.open is false, or the person has no chat yet; use chat_send_template or chat_start.',
    'returns': SENT,
    'errors': WINDOW_ERROR + '; ' + KEY_ERROR + '; "Chat changed": read the chat again.'}, chat=True)
def chat_send_text(message, text, request_key, quote=1, via=None):
    if email := email_source(message):
        if via:
            raise ToolError('An email reply goes out from the mailbox the customer wrote to; leave out via')
        from relay_core.ticket_responses import send_text
        return send_text(*email, {'text': text}, request_key)
    from relay_core.messaging import send
    return send(message, 'text', {'text': text}, request_key, quote=quote, via=via)


def email_source(message):
    """(message document, channel) of a message in an email chat that the user may answer, else None."""
    from relay_core.messaging import readable_source
    source, channel, _ = readable_source(message)
    return (source, channel) if channel.channel == 'Email' else None


@tool('chat_send_media', SEND, obj({'number': NUMBER, 'channel': CHANNEL, 'media_url': HTTPS,
                                    'media_type': {'type': 'string', 'enum': ['image', 'video', 'audio', 'document']},
                                    'caption': {'type': 'string', 'maxLength': 1024}, 'filename': {'type': 'string', 'maxLength': 240},
                                    'request_key': REQUEST_KEY}, ('number', 'channel', 'media_url', 'media_type', 'request_key')), {
    'summary': 'Send an image, video, audio or document from a public HTTPS link to one WhatsApp number.',
    'use_when': 'the user asks to send a file that is reachable by an HTTPS link, while the reply window is open.',
    'avoid_when': 'the chat is on another channel (use chat_send_file) or the window is closed (use chat_send_template with a '
                  'media header).',
    'returns': SENT,
    'errors': WINDOW_ERROR + '; "media_type must be image, video, audio or document"; an unknown number needs a manager.'}, chat=True)
def chat_send_media(number, channel, media_url, media_type, request_key, caption=None, filename=None):
    from relay_core.messaging_api import send_media
    return send_media(number, media_url, media_type, caption=caption, filename=filename, key=request_key, channel=channel)


@tool('chat_send_choices', SEND, obj({'message': MESSAGE, 'body': {'type': 'string', 'minLength': 1, 'maxLength': 1024},
                                      'choices': {'type': 'array', 'items': CHOICE, 'minItems': 1, 'maxItems': 10},
                                      'button': {'type': 'string', 'minLength': 1, 'maxLength': 20,
                                                 'description': 'Label of the list button; default Choose.'},
                                      'request_key': REQUEST_KEY, 'quote': FLAG}, ('message', 'body', 'choices', 'request_key')), {
    'summary': 'Reply on WhatsApp with tap choices: 1-3 choices go as reply buttons, 4-10 as a list.',
    'use_when': 'the customer should pick one answer, on a channel with tap_buttons (channel_rules) and an open window. A tap comes back as an incoming message '
                'with the choice title as text and its id as selection_id.',
    'avoid_when': 'the channel has no tap buttons (Telegram, Email): number the options in chat_send_text; or the window is '
                  'closed: use chat_send_template.',
    'returns': SENT,
    'errors': WINDOW_ERROR + '; "Interactive choices require WhatsApp"; "Interactive choice labels are too long" (buttons 20, '
              'list 72 characters); "Choice labels and values must be unambiguous".'}, chat=True)
def chat_send_choices(message, body, choices, request_key, button=None, quote=1):
    from relay_core.messaging import send
    data = {'body': body, 'choices': [{'label': row['title'], 'value': row['id']} for row in choices],
            **({'button': button} if button else {})}
    return send(message, 'choices', data, request_key, quote=quote)


@tool('chat_send_file', SEND, obj({'message': MESSAGE, 'number': NUMBER, 'channel': CHANNEL,
                                   'filename': {'type': 'string', 'minLength': 1, 'maxLength': 120},
                                   'content_base64': {'type': 'string', 'minLength': 4, 'maxLength': encoded_length(FILE_MAX_BYTES)},
                                   'media_type': {'type': 'string', 'enum': list(FILE_KINDS)},
                                   'mime_type': {'type': 'string', 'maxLength': 100, 'description': 'Optional; must match the '
                                                 'filename extension, which decides the type.'},
                                   'caption': {'type': 'string', 'maxLength': 1024}, 'request_key': REQUEST_KEY, 'quote': FLAG},
                                  ('filename', 'content_base64', 'media_type', 'request_key')), {
    'summary': 'Send a file you hold as bytes (base64, at most 5 MB) as an image, video, audio or document into one chat, on '
               'any channel: the chat of message, or of a WhatsApp number on channel. On Email it is an attachment in the '
               'same thread and caption, which it needs, is the mail text.',
    'use_when': 'the user asks to send a file, and the reply window is open or the channel has none.',
    'avoid_when': 'the file has an HTTPS link and the chat is on WhatsApp (use chat_send_media), or the window is closed (use '
                  'chat_send_template).',
    'returns': SENT,
    'errors': WINDOW_ERROR + '; give message or number with channel; "Give caption" on Email; "This number has no chat on this channel"; "Choose a '
              'supported WhatsApp attachment format"; "A WhatsApp photo must be at most 5 MB"; "WhatsApp audio does not support '
              'captions"; "mime_type does not match the filename".'}, chat=True, large=True)
def chat_send_file(filename, content_base64, media_type, request_key, message=None, number=None, channel=None, mime_type=None,
                   caption=None, quote=1):
    import mimetypes

    from relay_core.attachments import upload
    from relay_core.messaging import send
    if bool(message) == bool(number and channel):
        raise ToolError('Give message, or number with channel')
    if mime_type and mime_type != mimetypes.guess_type(filename)[0]:
        raise ToolError('mime_type does not match the filename')
    if not message:
        message, quote = chat_message(number, channel), 0
    email = email_source(message)
    if email and not caption:
        raise ToolError('Give caption: on Email it is the text of the mail')
    file = upload(message, filename, content_base64)
    if email:
        from relay_core.email import send as send_email
        from relay_core.ticket_responses import reply_subject
        source, _ = email
        return send_email([source.sender_endpoint], reply_subject(source), caption,
                          request_key=request_key, message=message, attachment_ids=[file['name']])
    data = {'attachment': file['name'], **({'caption': caption} if caption else {})}
    return send(message, FILE_KINDS[media_type], data, request_key, quote=quote)


def chat_message(number, channel):
    """The newest message of the verified chat of number on channel, the source a reply goes from."""
    import frappe

    from relay_core import timeline
    from relay_core.messaging_api import destination_number, endpoint_key
    contact = frappe.db.get_value('Relay Contact Endpoint', {'endpoint_key': endpoint_key(channel, destination_number(number)),
                                                             'verified': 1}, 'relay_contact')
    newest = contact and timeline.newest({'relay_contact': contact, 'channel': channel})
    if not newest:
        raise ToolError('This number has no chat on this channel; send chat_send_template')
    return newest['name']


@tool('chat_send_other', SEND, obj({'message': MESSAGE, 'kind': {'type': 'string', 'enum': ['location', 'contact', 'sticker', 'reaction']},
                                    'data': OTHER_DATA, 'request_key': REQUEST_KEY}, ('message', 'kind', 'data', 'request_key')), {
    'summary': 'Reply with a location, contact card or sticker, or react to one message with an emoji (empty emoji removes it).',
    'use_when': 'the user asks for one of these message kinds on a channel that has it (channel_rules; Email has none).',
    'avoid_when': 'you send text or a file; use chat_send_text or chat_send_media.',
    'returns': SENT,
    'errors': '"Unexpected message arguments" when data has fields of another kind. data: location {latitude, longitude, name?, '
              'address?}; contact {contacts: [WhatsApp contact cards]}; sticker {sticker_message?}; reaction {emoji}.'}, chat=True)
def chat_send_other(message, kind, data, request_key):
    from relay_core.messaging import send
    return send(message, kind, data, request_key)


PARAMS = {'anyOf': [{'type': 'object', 'description': 'Variable name -> value.'},
                    {'type': 'array', 'items': {'type': 'string', 'maxLength': 4096}, 'description': 'Every value in template order.'}],
          'description': 'The template variables: an object such as {"1": "Asha", "2": "12 May"} or a list of every value in '
                         'template order. templates_list shows the {{...}} places.'}


@tool('chat_send_template', SEND, obj({'number': NUMBER, 'channel': CHANNEL, 'template': NAME_FIELD, 'language': {'type': 'string', 'maxLength': 20},
                                       'params': PARAMS, 'header_media_url': HTTPS,
                                       'business_doctype': NAME_FIELD, 'business_name': NAME_FIELD, 'request_key': REQUEST_KEY},
                                      ('number', 'channel', 'template', 'language', 'request_key')), {
    'summary': 'Send an approved template to one phone number, on a channel with templates (WhatsApp). It works when the '
               'reply window is closed and for a person who never wrote.',
    'use_when': 'you have the phone number and the window is closed or there is no chat, after the user agreed.',
    'avoid_when': 'the window is open and plain text is enough (chat_send_text); you have only a Contact and its business '
                  'record (chat_start); staff left a Reply with AI note (chat_send_update_template).',
    'returns': SENT,
    'errors': '"Template is not approved"; missing params (object of named values, or a list in template order); an unknown '
              'number needs a manager and a business record.'}, chat=True)
def chat_send_template(number, channel, template, language, request_key, params=None, header_media_url=None,
                       business_doctype=None, business_name=None):
    from relay_core.messaging_api import send_template
    return send_template(number, template, language, params=params, header_media_url=header_media_url, key=request_key,
                         business_doctype=business_doctype, business_name=business_name, channel=channel)


@tool('chat_send_email', SEND, obj({'to': {'type': 'array', 'items': EMAIL, 'minItems': 1, 'maxItems': 20},
                                    'cc': {'type': 'array', 'items': EMAIL, 'maxItems': 20}, 'subject': {'type': 'string', 'minLength': 1, 'maxLength': 300},
                                    'body': {'type': 'string', 'minLength': 1, 'maxLength': 100000}, 'channel': CHANNEL,
                                    'message': MESSAGE, 'request_key': REQUEST_KEY}, ('to', 'subject', 'body', 'channel', 'request_key')), {
    'summary': 'Send an email from a Relay mailbox; give message to reply in that email thread.',
    'use_when': 'the user asks to email a customer, or an email reply needs its own subject or cc.',
    'avoid_when': 'you answer an email as it is, or the chat is on WhatsApp or Telegram; use chat_send_text.',
    'returns': SENT,
    'errors': '"Every email recipient must have a verified business contact endpoint": only known contacts can get an email; '
              '"Not permitted" for a mailbox the user cannot use; "A reply must include its original sender".'}, chat=True)
def chat_send_email(to, subject, body, channel, request_key, cc=None, message=None):
    from relay_core.email import send
    return send(to, subject, body, cc=cc, request_key=request_key, message=message, channel_name=channel)


@tool('chat_send_telegram', SEND, obj({'chat_id': {'type': 'integer'}, 'text': TEXT, 'channel': CHANNEL, 'reply_to': {'type': 'integer', 'minimum': 1},
                                       'message_thread_id': {'type': 'integer', 'minimum': 1}, 'request_key': REQUEST_KEY},
                                      ('chat_id', 'text', 'channel', 'request_key')), {
    'summary': 'Send text to a Telegram group or chat by its Telegram chat id, optionally into a topic.',
    'use_when': 'posting into a Telegram group that has no message to reply to.',
    'avoid_when': 'you reply to a Telegram message; use chat_send_text with that message.',
    'returns': '{accepted, message}; accepted false is not sent.',
    'errors': '"This Telegram chat belongs to another bot"; "Not permitted" for an unknown group.'}, chat=True)
def chat_send_telegram(chat_id, text, channel, request_key, reply_to=0, message_thread_id=0):
    from relay_core.telegram import send
    return send(chat_id, text, reply_to=reply_to, message_thread_id=message_thread_id, request_key=request_key, channel=channel)


@tool('chat_start', SEND, obj({'contact': NAME_FIELD | {'description': 'Frappe Contact name from contacts_search, not a RELAY-CON id.'}, 'channel': CHANNEL, 'business_doctype': NAME_FIELD, 'business_name': NAME_FIELD,
                               'kind': {'type': 'string', 'enum': ['text', 'template', 'email'], 'description': 'What you send; '
                                        'give the argument of the same name. text on Telegram or in an open window, template '
                                        'on WhatsApp, email on Email.'},
                               'text': TEXT, 'template': obj({'name': NAME_FIELD, 'language': NAME_FIELD, 'components': {'type': 'array', 'items': {'type': 'object'}, 'description': 'Filled template components; only for a template with variables.'}},
                                                             ('name', 'language')),
                               'email': obj({'subject': NAME_FIELD, 'body': TEXT}, ('subject', 'body')), 'request_key': REQUEST_KEY},
                              ('contact', 'channel', 'business_doctype', 'business_name', 'kind', 'request_key')), {
    'summary': 'Start a chat with a Frappe Contact linked to a business record, from a chosen channel.',
    'use_when': 'the person has no chat yet, or you write from the record, after the user agreed.',
    'avoid_when': 'a message exists to reply to; use chat_send_text or chat_send_template.',
    'returns': SENT,
    'errors': 'kind text needs text and an open window; kind template needs template {name, language, components?}; kind email '
              'needs email {subject, body}; "Choose one verified endpoint for this business".'}, chat=True)
def chat_start(contact, channel, business_doctype, business_name, kind, request_key, text=None, template=None, email=None):
    from relay_core.conversation_start import send_business
    if not {'text': text, 'template': template, 'email': email}[kind]:
        raise ToolError(f'kind {kind} needs the {kind} argument')
    if kind == 'template':
        return send_business(contact, channel, 'whatsapp', {'operation': 'templates.send', 'arguments': template}, request_key,
                             business_doctype, business_name)
    data = {'text': text} if kind == 'text' else email
    return send_business(contact, channel, kind, data, request_key, business_doctype, business_name)


@tool('send_status', READ, obj({'message': MESSAGE, 'batch': CURSOR | {'description': 'The batch id of an older bulk send.'},
                                'action': {'type': 'string', 'pattern': '^RELAY-MA-[0-9]{10}$',
                                           'description': 'The action id of a send that has no message yet.'}}), {
    'summary': 'Read the delivery state of one sent message, of a send that has no message yet, or of a send batch.',
    'use_when': 'after a send: message gives Sent, Delivered, Read or Failed with the reason; action gives a send that was Queued, '
                'Dispatching or Uncertain.',
    'avoid_when': 'you follow a campaign; use campaigns_read.',
    'returns': '{name: message id, status, delivery_error, sent_at, direction, channel}; for action {action, status, message, '
               'error, next_step}; for batch the item results.',
    'errors': 'give exactly one of message, action or batch; "Not found" for an unknown message.'})
def send_status(message=None, batch=None, action=None):
    if [message, batch, action].count(None) != 2:
        raise ToolError('Give exactly one of message, action or batch')
    if action:
        from relay_core.mcp_tools.coordination import next_step
        from relay_core.messaging import action_snapshots
        state = action_snapshots([action])['items'][0]
        return {**state, **next_step(state['status'])}
    if batch:
        from relay_core.messaging_api import send_status as batch_status
        return batch_status(batch)
    from relay_core.api import message_context
    context = message_context(message)
    row = next(item for item in context['items'] if item.get('name') == message)
    return {key: row.get(key) for key in ('name', 'status', 'delivery_error', 'sent_at', 'direction', 'channel')}


@tool('send_retry', SEND, obj({'message': MESSAGE}, ('message',)), {
    'summary': 'Send a rejected or undelivered message of yours again. A repeat call does not send twice.',
    'use_when': 'send_status shows Failed or Rejected and the user wants it sent again.',
    'avoid_when': 'the message was delivered, or someone else sent it.',
    'returns': SENT,
    'errors': '"Only the original sender can retry a rejected or undelivered message"; automated messages cannot be retried.'}, chat=True)
def send_retry(message):
    from relay_core.messaging import retry
    return retry(message=message)

