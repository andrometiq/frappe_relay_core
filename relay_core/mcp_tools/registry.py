"""Tool registry of the user-facing MCP: definitions, argument checks, safety rules and safe tool errors."""
import html
import json
import re
from collections.abc import Callable
from dataclasses import dataclass

from frappe.exceptions import DoesNotExistError, DuplicateEntryError, MandatoryError, UniqueValidationError, ValidationError
from frappe.exceptions import PermissionError as FrappePermissionError

READ, WRITE, SEND = 'R', 'W', 'S'
SAFETY = {READ: 'read', WRITE: 'internal write', SEND: 'customer send or live change'}
DOC_PARTS = (('use_when', 'Use when'), ('avoid_when', 'Do not use when'), ('returns', 'Returns'), ('errors', 'Common errors'))
NAME = re.compile(r'^[a-z]+(_[a-z]+)+$')
# A Relay Template Manager calls these without a Relay writer role.
TEMPLATE_TOOLS = frozenset({'templates_create', 'templates_update', 'templates_delete', 'templates_media_upload'})
GENERIC_ERROR = 'Relay could not complete this request. For a send, retry with the same request_key; it never sends twice.'

STRING = {'type': 'string', 'maxLength': 4096}
NAME_FIELD = {'type': 'string', 'minLength': 1, 'maxLength': 140}
CURSOR = {'type': 'string', 'maxLength': 140}
FLAG = {'type': 'integer', 'minimum': 0, 'maximum': 1}  # Gemini refuses an enum of numbers.
CONFIRM = {'type': 'boolean', 'const': True, 'description': 'Must be the literal true after the user has agreed to this exact action.'}
AFTER_MESSAGE = {'type': 'string', 'pattern': '^RELAY-MSG-[0-9]{10}$',
                 'description': 'The newest message of this chat you have read. The send is refused with "Chat changed" '
                                'when a newer message or send exists. Always pass it. A repeat of your own request_key skips this check.'}
REQUEST_KEY = {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{8,120}$',
               'description': 'Your own stable key for this one send (8-120 letters, digits, _ or -). Reuse it to retry; '
                              'the same key never sends twice.'}

SAVE_KEY = {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{8,120}$',
            'description': 'Your own stable key for this one change (8-120 letters, digits, _ or -). Needed to create; reuse it '
                           'to retry, the same key never creates twice.'}


def obj(properties, required=()):
    return {'type': 'object', 'properties': properties, 'required': list(required), 'additionalProperties': False}


def limit(maximum, default):
    return {'type': 'integer', 'minimum': 1, 'maximum': maximum, 'default': default}


PAGE_LIMIT = limit(200, 30)
# For an argument whose tool gives no description of its own.
DESCRIPTIONS = {
    'after': 'The next value of the previous page; leave it out for the first page.',
    'before': 'The first value of the previous page, to read older rows.',
    'limit': 'Rows per page.',
    'query': 'Words to search for.',
    'name': 'The name of the record, as the list tool of the same area gives it.',
    'channel': 'Name of the Relay Channel as channels_list gives it, such as Sales WhatsApp-001.',
    'request_key': SAVE_KEY['description'],
    'doctype': 'Business type (DocType), such as Customer; records_types lists them.',
    'business_type': 'Business type (DocType), such as Customer; records_types lists them.',
    'business_doctype': 'Business type (DocType), such as Customer; records_types lists them.',
    'business_name': 'The id of the business record, such as the Customer name from records_list.',
    'values': 'The fields to save. Fields you leave out keep their value.',
    'company': 'ERP company name; empty for every company.',
    'enabled': '1 on, 0 off.', 'title': 'Short title people recognise.',
    'caption': 'Text shown with the file.',
    'quote': '1 quotes the message you answer (default), 0 sends without a quote.',
    'content_base64': 'The bytes of the file as base64, without a data: prefix.',
    'filename': 'File name with its extension, such as price-list.pdf.',
    'record_doctype': 'Business type (DocType) of the record, such as Customer.', 'record_name': 'The id of the business record.',
    'url': 'A public https:// address.', 'note': 'What the file or page is about, for the people who read it.',
    'kind': 'Which one of the listed kinds.', 'action': 'What to do; the description of the tool explains each action.',
    'skill': 'Name of an AI skill from skills_list.', 'mode': 'Which chats to list.',
    'team': 'Team value from chat_options.', 'folder': 'Folder value from chat_options; "" means no folder.',
    'starred': '1 starred, 0 not.', 'read': '1 marks as read, 0 as unread.',
    'format': 'How the file comes back.', 'max_characters': 'Cut the text after this many characters.',
    'tool': 'Name of an app tool from app_tools_list.', 'args': 'The arguments of that app tool, as app_tools_list shows them.',
    'code': 'Python script that calls tools.<name>(...) and sets result.', 'media_type': 'What the file is.',
    'body': 'The text of the message, as the customer reads it.', 'choices': 'The options: an id you choose and the title the customer sees.',
    'data': 'The fields of the chosen kind; the description of the tool lists them.',
    'template': 'The template to send; templates_list shows names and languages.', 'language': 'Language code, such as en or ta.',
    'to': 'Email addresses of the receivers.', 'cc': 'Email addresses in copy.', 'subject': 'Subject line.',
    'chat_id': 'Telegram chat id.', 'reply_to': 'Id of the message you answer.', 'message_thread_id': 'Telegram topic id, in a group with topics.',
    'email': 'The email: subject and text.', 'status': 'Only rows with this status.', 'template_name': 'Name of an approved template from templates_list.',
    'reply_window_hours': 'How many hours an answer counts for the campaign.', 'scheduled_at': 'Date and time to start, as YYYY-MM-DD HH:MM:SS, site time.',
    'expected_recipients': 'The count that campaigns_validate gave and the user agreed to.', 'minutes': 'How long you need the chat.',
    'user': 'User email; default: yourself, or every user for managers.', 'flow': 'Flow name from flows_list.',
    'category': 'Template category of the provider.', 'parameter_format': 'How variables are written in the text.',
    'id': 'Id of the template from templates_list.', 'ticket_status': 'Only tickets with this status.', 'mine': '1 only tickets assigned to you.',
    'reply': 'Who has to answer next.', 'messages': 'Message ids (RELAY-MSG-...) of one chat.', 'brief': 'Short text for the person who takes the case.',
    'ticket_type': 'Type of the ticket: a name from types of tickets_list whose description fits.', 'value': 'The new value or text for the action.',
    'mentions': 'User emails to notify.',
}
PAGING = 'limit sets the page size (default 30, max 200). Call again with next until next is null to read all.'


@dataclass
class Tool:
    name: str
    safety: str
    schema: dict
    doc: dict
    handler: Callable
    listed: bool = True
    large: bool = False
    chat: bool = False
    once: bool = False
    title: str = ''

    @property
    def description(self) -> str:
        if not self.listed:
            return self.doc.get('summary', '')
        return ' '.join([self.doc['summary']] + [f'{label}: {self.doc[key]}' for key, label in DOC_PARTS])

    @property
    def annotations(self) -> dict:
        return {'title': self.title or self.name.replace('_', ' ').capitalize(), 'readOnlyHint': self.safety == READ,
                'destructiveHint': self.safety == SEND, 'idempotentHint': 'request_key' in self.schema['properties'],
                'openWorldHint': self.safety == SEND}

    def definition(self) -> dict:
        return {'name': self.name, 'description': self.description, 'inputSchema': self.schema,
                'annotations': self.annotations}


TOOLS: dict[str, Tool] = {}


def tool(name, safety, schema, doc, *, listed=True, large=False, chat=False, once=False):
    """Register a handler. Listed tools need the four doc parts, a safety class and an area_verb name.

    A chat tool sends to one chat: it takes after_message and runs under that chat's claim and reply guard.
    A once tool creates records: it takes request_key, and a repeated key returns the first result."""
    def register(handler):
        if name in TOOLS:
            raise ValueError(f'Duplicate MCP tool {name}')
        if chat:
            schema['properties']['after_message'] = AFTER_MESSAGE
        if once:
            schema['properties']['request_key'] = SAVE_KEY
        if listed:
            complete(schema)
        TOOLS[name] = Tool(name, safety, schema, doc, handler, listed, large, chat, once)
        return handler
    return register


def complete(schema, name=''):
    """Fill what strict clients need on every level: a description per argument and no enum of numbers."""
    if name and 'description' not in schema and name in DESCRIPTIONS:
        schema['description'] = DESCRIPTIONS[name]
    if schema.get('enum') == [0, 1]:
        del schema['enum']
        schema.update(minimum=0, maximum=1)
    for key, item in schema.get('properties', {}).items():
        schema['properties'][key] = complete(dict(item), key)
    if 'items' in schema:
        schema['items'] = complete(dict(schema['items']))
    return schema


@dataclass
class Blocks:
    """A tool answer of MCP content blocks, such as an image the client shows its model, with a small JSON summary."""
    content: list
    structured: dict


class ToolError(Exception):
    """A specific, safe message for the AI client; it is returned as an isError tool result."""


def listed() -> list[Tool]:
    return [entry for entry in TOOLS.values() if entry.listed]


def callable_tools() -> list[Tool]:
    """The listed tools the session user may call: a user without a Relay writer role sees only read tools and,
    as a Relay Template Manager, the template tools; a scoped agent sees only its scope's tools."""
    from relay_core.mcp_tools.scope import is_tool_allowed
    from relay_core.permissions import can_write, is_template_manager
    writer = can_write()
    template_tools = TEMPLATE_TOOLS if not writer and is_template_manager() else frozenset()
    return [entry for entry in listed() if is_tool_allowed(entry.name) and (
        writer or entry.safety == READ or entry.name in template_tools)]


def find(name) -> Tool | None:
    return TOOLS.get(name) if isinstance(name, str) else None


def normalized(schema, value):
    """The arguments as meant by clients that send null for an optional field, numbers and flags as text or true, lists and
    objects as JSON text, or the `next` object of a page as the cursor. A constant such as confirm is never converted."""
    if 'const' in schema:
        return value
    kinds = [kind for option in schema.get('anyOf', [schema]) for kind in as_list(option.get('type', []))]
    if isinstance(value, str) and not {'string'} & set(kinds):
        value = from_text(kinds, value)
    elif isinstance(value, bool) and 'integer' in kinds and 'boolean' not in kinds and schema.get('maximum') == 1:
        value = int(value)
    elif isinstance(value, float) and value.is_integer() and 'integer' in kinds:
        value = int(value)
    elif isinstance(value, int) and not isinstance(value, bool) and kinds == ['string']:
        value = str(value)
    if isinstance(value, dict):
        fields, required = schema.get('properties', {}), schema.get('required', ())
        return {name: plain(name, normalized(fields.get(name, {}), item)) for name, item in value.items()
                if item is not None or name in required or name not in fields}
    if isinstance(value, list):
        return [normalized(schema.get('items', {}), item) for item in value]
    return value


def plain(name, value):
    """The cursor inside a `next` object, and a phone number without the spaces people write."""
    if name == 'after' and isinstance(value, dict) and set(value) == {'after'}:
        return value[name]
    return re.sub(r'[\s().-]', '', value) if name in ('number', 'phone') and isinstance(value, str) else value


def from_text(kinds, value):
    text = value.strip()
    if 'boolean' in kinds and text in ('true', 'false'):
        return text == 'true'
    if set(kinds) & {'integer', 'number', 'object', 'array'}:
        try:
            parsed = json.loads(text)
        except ValueError:
            return value
        if any(is_type(parsed, kind) for kind in kinds):
            return parsed
    return value


def check(schema, value, path='arguments'):
    """The first schema violation as a readable message, or None. Covers the JSON Schema subset the tools use."""
    if 'const' in schema and not (type(value) is type(schema['const']) and value == schema['const']):
        return f'{path} must be {json.dumps(schema["const"])}'
    if 'anyOf' in schema:
        problems = [check(option, value, path) for option in schema['anyOf']]
        return None if None in problems else problems[0]
    if 'type' in schema and not any(is_type(value, kind) for kind in as_list(schema['type'])):
        return f'{path} must be {" or ".join(as_list(schema["type"]))}'
    if 'enum' in schema and value not in schema['enum']:
        return f'{path} must be one of {", ".join(map(str, schema["enum"]))}'
    if isinstance(value, str):
        return check_text(schema, value, path)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return check_number(schema, value, path)
    if isinstance(value, list):
        return check_list(schema, value, path)
    if isinstance(value, dict):
        return check_object(schema, value, path)
    return None


def as_list(kind):
    return kind if isinstance(kind, list) else [kind]


def is_type(value, kind):
    if kind == 'integer':
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == 'number':
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, {'string': str, 'boolean': bool, 'object': dict, 'array': list, 'null': type(None)}[kind])


def check_text(schema, value, path):
    if len(value) < schema.get('minLength', 0):
        return f'{path} must have at least {schema["minLength"]} characters'
    if len(value) > schema.get('maxLength', len(value)):
        return f'{path} must have at most {schema["maxLength"]} characters'
    if 'pattern' in schema and not re.search(schema['pattern'], value):
        return f'{path} has an invalid format. {schema.get("description", "")}'.strip()
    return None


def check_number(schema, value, path):
    if value < schema.get('minimum', value) or value > schema.get('maximum', value):
        return f'{path} must be between {schema.get("minimum", "-")} and {schema.get("maximum", "-")}'
    return None


def check_list(schema, value, path):
    if not schema.get('minItems', 0) <= len(value) <= schema.get('maxItems', len(value)):
        return f'{path} must have {schema.get("minItems", 0)}-{schema.get("maxItems", "any")} items'
    for index, item in enumerate(value):
        problem = check(schema.get('items', {}), item, f'{path}[{index}]')
        if problem:
            return problem
    return None


def check_object(schema, value, path):
    properties = schema.get('properties', {})
    extra = sorted(set(value) - set(properties)) if schema.get('additionalProperties') is False else []
    if extra:
        return f'{path} has unknown field {extra[0]}; allowed: {", ".join(properties) or "none"}'
    missing = [name for name in schema.get('required', []) if name not in value]
    if missing:
        return f'{path}.{missing[0]} is required'
    for name, item in value.items():
        problem = check(properties.get(name, {}), item, f'{path}.{name}')
        if problem:
            return problem
    return None


def call(name, arguments) -> dict:
    """Run one tool; argument, Core and Hub failures become isError results with a safe message."""
    entry = find(name)
    if entry is None:
        raise LookupError(f'Unknown tool {name}')
    try:
        if entry.listed:
            arguments = normalized(entry.schema, arguments)
        problem = check(entry.schema, arguments)
        if problem:
            raise ToolError(problem)
        from relay_core.mcp_tools.scope import require
        require(entry.name, arguments)
        if entry.safety == READ:
            return result(entry.handler(**arguments))
        from relay_core.permissions import can_write, is_template_manager
        if not can_write() and not (entry.name in TEMPLATE_TOOLS and is_template_manager()):
            raise FrappePermissionError('Your Relay role can only read')
        from relay_core.mcp_tools.coordination import run
        return result(run(entry, arguments))
    except Exception as error:  # Each failure maps to a safe message below; nothing raw crosses the boundary.
        return failure(error)


def result(value) -> dict:
    if isinstance(value, Blocks):
        return {'content': value.content, 'structuredContent': value.structured, 'isError': False}
    data = json.loads(json.dumps(value, default=str))
    structured = data if isinstance(data, dict) else {'items': data}
    return {'content': [{'type': 'text', 'text': json.dumps(structured)}], 'structuredContent': structured, 'isError': False}


# A part of a Core message: what the agent can do next.
NEXT_STEPS = (
    (r'24-hour reply window|reply window is closed$|reply window is closed\. Choose', 'Next: send an approved template with '
     'chat_send_template; templates_list shows them.'),
    (r'choices require WhatsApp', 'Next: this channel has no tap buttons; ask with chat_send_text and number the options.'),
    (r'does not support these message controls', 'Next: channels_list shows what each channel can send.'),
    (r'key (was already used|already belongs)', 'Next: use a new request_key for new content, or repeat the first content.'),
    (r'(number has no chat|no conversation on the chosen channel)', 'Next: contacts_read shows the channels of a chat.'),
    (r'Template not found|approved template$', 'Next: templates_list with this channel and status APPROVED.'),
    (r'(Conversation channel is disabled|channel is switched off)', 'Next: tell the user; only a manager can switch a channel on.'),
    (r'No enabled AI skill serves', 'Next: this chat has no business data tools; use the facts of reply_context or ask a person.'),
    (r'Conversation binding is missing', 'Next: this chat cannot be answered any more; ask the user to check the contact.'),
)


def with_next_step(message) -> str:
    step = next((step for part, step in NEXT_STEPS if re.search(part, message)), '')
    return f'{message.rstrip(".")}. {step}' if step and 'Next:' not in message else message


def failure(error) -> dict:
    from relay_core.hub import HubError
    data = {}
    if isinstance(error, ToolError):
        message = str(error)
    elif isinstance(error, FrappePermissionError):
        message = 'Not permitted: ' + (core_message(error).removeprefix('Not permitted') or 'your Relay role cannot do this')
    elif isinstance(error, DoesNotExistError):
        message = 'Not found: ' + (core_message(error) or 'check the name or id')
    elif isinstance(error, DuplicateEntryError):
        message = 'Already exists: ' + (core_message(error) or 'use the existing record')
    elif isinstance(error, UniqueValidationError):  # Its text is only the DocType.
        message = f'A {core_message(error)} with the same value exists already. {GENERIC_ERROR}'
    elif isinstance(error, MandatoryError):
        message = 'Fill in the required fields: ' + str(error).rpartition(']: ')[2]
    elif isinstance(error, (ValidationError, ValueError)) and core_message(error):
        message = core_message(error)
    elif isinstance(error, HubError):
        from relay_core.whatsapp import failure_message
        message, data = failure_message(error), dict(error.metadata or {})
    else:
        import frappe
        frappe.log_error(title='Relay MCP tool failed')
        message = GENERIC_ERROR
    message = with_next_step(message)
    structured = {'error': message, **({'hub': data} if data else {})}
    return {'content': [{'type': 'text', 'text': message}], 'structuredContent': structured, 'isError': True}


def core_message(error) -> str:
    """Core's user-facing frappe.throw text without markup, as the portal shows it."""
    text = html.unescape(re.sub(r'<[^>]+>', '', str(error.args[0] if error.args else ''))).strip()
    return text[:500]
