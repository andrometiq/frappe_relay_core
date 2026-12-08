"""Sends for a staff Reply with AI note: its files while the reply window is open, an update template after it closed."""
import base64
import mimetypes

import frappe

from relay_core.mcp_tools.inbox import MESSAGE
from relay_core.mcp_tools.registry import REQUEST_KEY, SEND, ToolError, obj, tool

FILE = {'type': 'string', 'minLength': 4, 'maxLength': 140,
        'description': 'The file id of a Reply with AI note, from reply_context staff_instructions[].files[].file.'}
TEXT = {'type': 'string', 'minLength': 1, 'maxLength': 1024}
NOT_A_NOTE_FILE = 'Send only a file of a Reply with AI note of this chat (reply_context staff_instructions)'
LABELS = {'text': 'text', 'document': 'document header', 'image': 'image header', 'video': 'video header'}


def note_file(message, file):
    from relay_core.ai_reply import instruction_file
    try:
        return instruction_file(message, file)
    except frappe.PermissionError:
        raise ToolError(NOT_A_NOTE_FILE) from None


def file_bytes(document) -> bytes:
    content = document.get_content(encodings=())
    return content.encode() if isinstance(content, str) else content


@tool('chat_send_staff_file', SEND, obj({'message': MESSAGE, 'file': FILE, 'caption': {'type': 'string', 'maxLength': 1024},
                                         'request_key': REQUEST_KEY}, ('message', 'file', 'request_key')), {
    'summary': 'Send a file that staff attached to a Reply with AI note of this chat into the chat of message.',
    'use_when': 'a staff instruction lists files to share and the 24-hour reply window is open.',
    'avoid_when': 'the window is closed (use chat_send_update_template), or the file is not on a staff note of this chat.',
    'returns': '{name: action, status, message}, as chat_send_file returns it.',
    'errors': f'"{NOT_A_NOTE_FILE}"; "The reply window is closed: send chat_send_update_template"; the chat_send_file '
              'errors, such as "Choose a supported WhatsApp attachment format".'}, chat=True)
def chat_send_staff_file(message, file, request_key, caption=None):
    from relay_core.ai_reply import is_window_open
    from relay_core.mcp_tools.send import chat_send_file
    document = note_file(message, file)
    if not is_window_open(message):
        raise ToolError('The reply window is closed: send chat_send_update_template')
    kind = (mimetypes.guess_type(document.file_name)[0] or '').partition('/')[0]
    # Staff attached the file for this chat; the agent sends it without its own File permission.
    return chat_send_file(document.file_name, base64.b64encode(file_bytes(document)).decode(),
                          kind if kind in ('image', 'video', 'audio') else 'document', request_key, message=message,
                          caption=caption)


@tool('chat_send_update_template', SEND, obj({
    'message': MESSAGE, 'text': TEXT, 'file': FILE, 'request_key': REQUEST_KEY,
    'params': {'type': ['object', 'array'], 'description': 'Values of the template variables before the last body '
               'variable: a list in template order, or an object by variable name.'}}, ('message', 'text', 'request_key')), {
    'summary': 'Send a staff update on WhatsApp after the 24-hour window closed: the approved update template that '
               'Relay Settings names for the file kind (none, document, image or video), with text in its last body '
               'variable and the file of a Reply with AI note in its header.',
    'use_when': 'a staff instruction must reach the customer and reply_context reply_window.open is false.',
    'avoid_when': 'the window is open; use chat_send_text and chat_send_staff_file.',
    'returns': '{name: action, status, message, template}. The same request_key returns the first result.',
    'errors': f'"{NOT_A_NOTE_FILE}"; "The reply window is open: send chat_send_text or chat_send_staff_file"; "No '
              '<kind> update template is set in Relay Settings"; "Choose an approved template"; "Missing Body value 1" '
              'when params lacks a variable.'}, chat=True)
def chat_send_update_template(message, text, request_key, file=None, params=None):
    from relay_core import messaging, ticket_responses
    from relay_core.ai_reply import is_window_open, update_template
    source, channel, _ = messaging.readable_source(message)
    if channel.channel != 'WhatsApp' or source.direction != 'Incoming':
        raise ToolError('Give a customer message of a WhatsApp chat; on other channels send chat_send_text')
    if is_window_open(message):
        raise ToolError('The reply window is open: send chat_send_text or chat_send_staff_file')
    document = note_file(message, file) if file else None
    kind = header_kind(document.file_name) if document else 'text'
    name, language = update_template(kind)
    if not name:
        raise ToolError(f'No {LABELS[kind]} update template is set in Relay Settings; ask a Relay manager to set it')
    raw = file_bytes(document) if document else None
    components = template_components(channel.name, name, language, kind, text, params,
                                     header_media(channel, document.file_name, raw, kind) if document else None)
    result = ticket_responses.send_template(source, channel, {'name': name, 'language': language,
                                                              'components': components}, request_key)
    if document:
        from relay_core.document_sends import keep_copy
        keep_copy(result, document.file_name, raw)
    return {**result, 'template': name}


def header_kind(file_name: str) -> str:
    """The template header kind (image, video or document) WhatsApp accepts for the file type."""
    from relay_core.bulk_sheet import HEADER_KINDS
    from relay_core.channels import channel
    mime = mimetypes.guess_type(file_name)[0]
    media = channel('WhatsApp').features['media']
    kind = next((header for header, registry_kind in HEADER_KINDS.items() if mime in media[registry_kind]), None)
    if not kind:
        raise ToolError('This file type cannot go in a WhatsApp template header')
    return kind


def header_media(channel, file_name: str, raw: bytes, kind: str) -> dict:
    """The header parameter of the file, uploaded through the chat's WhatsApp number."""
    from relay_core.bulk_sheet import HEADER_KINDS
    from relay_core.document_sends import upload
    from relay_core.file_limits import get_media_max_bytes, size_error
    if error := size_error(len(raw), get_media_max_bytes('WhatsApp', HEADER_KINDS[kind]), 'The file'):
        raise ToolError(error)
    media_id = upload(channel, file_name, raw, kind, mimetypes.guess_type(file_name)[0])
    return {'id': media_id, **({'filename': file_name} if kind == 'document' else {})}


def template_components(channel, name, language, kind, text, params, header):
    """The template's send components: text in the last body variable, params in the others, the file in the header."""
    from relay_core.bulk_sheet import build_components, template_fields
    from relay_core.messaging_api import template_values
    from relay_core.whatsapp_templates import definition
    found = definition(name, language, channel)
    if not found:
        raise ToolError(f'Template {name} ({language}) is not on this WhatsApp number; ask a Relay manager to check '
                        'Relay Settings')
    try:
        fields = template_fields(found)
    except ValueError as error:
        raise ToolError(f'Template {name} cannot be sent: {error}') from None
    media = next((field['media'] for field in fields if field.get('media')), None)
    body = [field for field in fields if field['component'] == 'body']
    if media != (None if kind == 'text' else kind) or not body:
        raise ToolError(f'Template {name} must have a {LABELS[kind]} and a body variable for the text')
    others = [field for field in fields if not field.get('media') and field is not body[-1]]
    try:
        values = {**template_values(others, params, None), body[-1]['key']: text, 'header_media': header}
    except ValueError as error:
        raise ToolError(str(error)) from None
    return build_components(fields, values, header)
