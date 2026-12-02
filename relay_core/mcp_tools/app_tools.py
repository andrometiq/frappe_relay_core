"""App tools: the approved `@relay_tool` read tools of the site's apps, called for the sender of one chat message with
the scope the Relay AI builds for it, one at a time or from a short script. They run as the User linked to the sender's
Contact; a sender without one gets no tools."""
import hashlib
import json
import time
from contextlib import contextmanager
from functools import partial

import frappe
from frappe.utils import now_datetime

from relay_core.ai.registry import bridge, sandbox
from relay_core.ai.registry.builtin import UNAVAILABLE
from relay_core.ai.registry.context import NO_LINKED_USER
from relay_core.mcp_tools import coordination
from relay_core.mcp_tools.inbox import MESSAGE
from relay_core.mcp_tools.registry import NAME_FIELD, READ, REQUEST_KEY, SEND, ToolError, check, obj, tool
from relay_core.permissions import permitted_document, readable_contact

RESULT_CHARS = 20_000
CALL_SECONDS = 30
CODE_CHARS = 4000
CODE_SECONDS = 10
CODE_CALLS = 10
NOT_OFFERED = 'This tool is not offered for this message; call app_tools_list'
FILE_MINUTES = 30
FILE_KEY = 'relay-app-tool-file:'
FILE_URL = {'type': 'string', 'pattern': '^/(private/)?files/[^?#]{1,255}$',
            'description': 'The file_url an app tool returned for this message.'}
NOT_PRODUCED = (f'Send only a file_url that an app tool returned for this message in the last {FILE_MINUTES} minutes; '
                'call the tool again')


def readable_message(name: str) -> str:
    """The message's contact, after the read checks of messages_read_one: the message, its chat and its channel."""
    message = permitted_document('Relay Message', name)
    readable_contact(message.relay_contact)
    frappe.get_doc('Relay Channel', message.channel).check_permission('read')
    return message.relay_contact


def offered(message: str) -> dict[str, bridge.OfferedTool]:
    try:
        return bridge.message_tools(message)
    except bridge.Refused as error:
        raise ToolError(str(error)) from None


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def within_limit(value):
    """JSON data of at most RESULT_CHARS characters."""
    text = json.dumps(value, default=str)
    if len(text) > RESULT_CHARS:
        raise ToolError(f'The tool result has more than {RESULT_CHARS} characters; narrow the arguments or summarise it '
                        'with app_tools_run_code')
    return json.loads(text)


def file_key(message: str, file_url: str) -> str:
    return FILE_KEY + message + ':' + hashlib.sha256(file_url.encode()).hexdigest()


def remember_files(message: str, value, since) -> None:
    """Keep each File named by a `file_url` key of a tool result, so app_tool_send_file may send it to this message's
    chat. Only a File attached to a record, or made since the call started, counts: a tool that echoes its arguments
    cannot hand out any other private file."""
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, dict):
            pending.extend(item.values())
            remember_file(message, item.get('file_url'), since)


def remember_file(message: str, file_url, since) -> None:
    if not (isinstance(file_url, str) and file_url.startswith(('/files/', '/private/files/'))):
        return
    file = frappe.db.get_value('File', {'file_url': file_url}, ['name', 'attached_to_doctype', 'attached_to_name', 'creation'],
                               as_dict=True)
    if file and (file.attached_to_doctype and file.attached_to_name or file.creation >= since):
        frappe.cache.set_value(file_key(message, file_url), file.name, expires_in_sec=FILE_MINUTES * 60)


class ToolRun:
    """The app tool calls of one MCP request and its one Activity Log row. The row holds tool keys, argument and code
    hashes, status and time; never arguments, results or code."""

    def __init__(self, message: str, contact: str):
        self.message, self.contact, self.calls = message, contact, []

    def call(self, tools: dict[str, bridge.OfferedTool], key: str, arguments: dict, *, deadline: float):
        started, status, since = time.monotonic(), 'error', now_datetime()
        try:
            entry = tools.get(key)
            if not entry:
                raise ToolError(NOT_OFFERED)
            problem = check(entry.tool.parameters, arguments)
            if problem:
                raise ToolError(problem)
            try:
                value = bridge.run(entry, arguments, deadline)
            except bridge.Refused as error:
                raise ToolError(str(error)) from None
            except Exception:  # An app tool error never crosses the MCP boundary, as in the Relay AI loop.
                frappe.log_error(title=f'Relay AI tool {key} failed', defer_insert=True)
                raise ToolError(UNAVAILABLE) from None
            value = json.loads(json.dumps(value, default=str))
            remember_files(self.message, value, since)
            status = 'ok'
            return value
        finally:
            self.calls.append({'tool': key, 'arguments_sha256': digest(arguments), 'status': status,
                               'ms': round((time.monotonic() - started) * 1000)})

    @contextmanager
    def logged(self, name: str, details: dict):
        """Log the request whether it succeeds or fails; a failure keeps only the log row."""
        started = time.monotonic()
        try:
            yield
        except Exception:
            frappe.db.rollback()
            self.log(name, details, 'Failed', started)
            frappe.db.commit()
            raise
        self.log(name, details, 'Success', started)

    def log(self, name: str, details: dict, status: str, started: float):
        content = {'client': coordination.client_name(), 'message': self.message, **details, 'calls': self.calls,
                   'ms': round((time.monotonic() - started) * 1000)}
        frappe.get_doc({'doctype': 'Activity Log', 'subject': coordination.SUBJECT + name, 'status': status,
                        'user': frappe.session.user, 'reference_doctype': 'Relay Contact', 'reference_name': self.contact,
                        'content': json.dumps(content)}).insert(ignore_permissions=True)


@tool('app_tools_list', READ, obj({'message': MESSAGE}, ('message',)), {
    'summary': "List the site's app tools you may call for the sender of one incoming message: the approved read tools "
               'of the AI skills that serve its channel and business type, as the Relay AI would offer them.',
    'use_when': 'a customer asks about their own business data (orders, balance, stock) and you answer that chat.',
    'avoid_when': 'the message is outgoing, or you look for another contact; app tools read only the sender\'s own data.',
    'returns': '{message, items: [{key, name, label, description, parameters (JSON schema)}]}; empty items when no skill '
               f'offers an approved read tool, and {{items: [], reason: "{NO_LINKED_USER}"}} when the sender\'s Contact '
               'has no linked user. Tools run as that linked user, with its roles and User Permissions.',
    'errors': '"No enabled AI skill serves this message"; "Business identity is missing or ambiguous" and other sender '
              'scope problems; "Not found" or "Not permitted" for a message outside your chats.'})
def app_tools_list(message):
    readable_message(message)
    try:
        tools = bridge.message_tools(message)
    except bridge.Refused as error:
        if str(error) != NO_LINKED_USER:
            raise ToolError(str(error)) from None
        return {'message': message, 'items': [], 'reason': NO_LINKED_USER}
    items = [{'key': key, 'name': entry.tool.name, 'label': entry.tool.label, 'description': entry.tool.description,
              'parameters': entry.tool.parameters} for key, entry in tools.items()]
    return {'message': message, 'items': items}


@tool('app_tool_call', READ, obj({'message': MESSAGE, 'tool': NAME_FIELD, 'args': {'type': 'object'}}, ('message', 'tool')), {
    'summary': 'Call one app tool from app_tools_list for the sender of a message. It reads only that sender\'s own '
               'business data, with the same approval, code hash and scope checks as the Relay AI.',
    'use_when': 'one tool call answers the question.',
    'avoid_when': 'you need several calls or only a summary of a large result; use app_tools_run_code.',
    'returns': f'{{tool, result}}. Results larger than {RESULT_CHARS} characters are refused. Every call is in '
               'activity_log with hashed arguments.',
    'errors': f'"{NOT_OFFERED}"; "{NO_LINKED_USER}"; "Capability is not approved"; "Tool code changed after approval"; '
              'an argument error '
              f'such as "arguments.limit must be integer"; "{UNAVAILABLE}" when the tool itself fails.'})
def app_tool_call(message, tool, args=None):
    run = ToolRun(message, readable_message(message))
    with run.logged('app_tool_call', {'app_tool': tool}):
        value = run.call(offered(message), tool, args or {}, deadline=time.monotonic() + CALL_SECONDS)
        return {'tool': tool, 'result': within_limit(value)}


@tool('app_tools_run_code', READ, obj({'message': MESSAGE, 'code': {'type': 'string', 'minLength': 1, 'maxLength': CODE_CHARS}},
                                      ('message', 'code')), {
    'summary': 'Run a short Python script that calls the app tools of one message as tools.<name>(**arguments) and sets '
               '`result` to the JSON data you want back, so many rows come back as one small answer.',
    'use_when': 'you need several tool calls, or totals, filters or a summary of large tool results.',
    'avoid_when': 'one call answers the question; use app_tool_call.',
    'returns': f'{{result, tool_calls}}. Limits: {CODE_CHARS} code characters, {CODE_SECONDS} seconds, {CODE_CALLS} tool '
               f'calls, {RESULT_CHARS} result characters. Only tools, datetime (date, datetime, timedelta) and basic '
               'builtins (len, sum, min, max, sorted, round, dict, list, set, str, int, float, range, zip, enumerate, '
               'any, all, abs, map, filter, reversed, isinstance, ValueError) exist: no import, frappe, open, print, '
               'getattr, type, class or try. Memory: each value at most 100000 items or characters, 1000000 in total, '
               '200000 steps; no % formatting or f-string widths; str() of a list or dict gives JSON text. The script is '
               'logged as a hash, never stored.',
    'errors': '"Code is not allowed: ..." for a forbidden statement or name; "Code failed: <error>" (a failed tool call '
              'ends the script); "Code ran out of time"; "Code made more than N tool calls"; "Code made a value larger than '
              '100000 items or characters"; "Code ran more than 200000 steps"; "result must be JSON data"; '
              'and the app_tool_call errors.'})
def app_tools_run_code(message, code):
    run = ToolRun(message, readable_message(message))
    with run.logged('app_tools_run_code', {'code_sha256': digest(code), 'code_chars': len(code)}):
        tools = offered(message)
        names = {entry.tool.name: key for key, entry in tools.items()}
        if len(names) != len(tools):
            raise ToolError('Two offered tools share a name; call them with app_tool_call')
        deadline = time.monotonic() + CODE_SECONDS
        functions = {name: partial(run.call, tools, key, deadline=deadline) for name, key in names.items()}
        try:
            value = sandbox.run(code, functions, seconds=CODE_SECONDS, max_calls=CODE_CALLS, max_chars=RESULT_CHARS)
        except sandbox.CodeError as error:
            raise ToolError(str(error)) from None
        return {'result': value, 'tool_calls': len(run.calls)}


@tool('app_tool_send_file', SEND, obj({'message': MESSAGE, 'file': FILE_URL, 'caption': {'type': 'string', 'maxLength': 1024},
                                      'request_key': REQUEST_KEY}, ('message', 'file', 'request_key')), {
    'summary': 'Send a file that an app tool returned for a message, such as an invoice PDF, into that message\'s chat.',
    'use_when': f'app_tool_call or app_tools_run_code returned a file_url for this message in the last {FILE_MINUTES} '
                'minutes and the customer asked for that file.',
    'avoid_when': 'the file came from anywhere else; use chat_send_file or chat_send_media.',
    'returns': '{name: action, status, message}, as chat_send_file returns it.',
    'errors': f'"{NOT_PRODUCED}"; the chat_send_file errors, such as "Outside the 24-hour reply window".'}, chat=True)
def app_tool_send_file(message, file, request_key, caption=None):
    import base64
    import mimetypes

    from relay_core.mcp_tools.send import chat_send_file
    readable_message(message)
    name = frappe.cache.get_value(file_key(message, file))
    if not name:
        raise ToolError(NOT_PRODUCED)
    # The tool made this file for this message's sender; the agent sends it without its own File permission.
    document = frappe.get_doc('File', name)
    content = document.get_content()
    raw = content.encode() if isinstance(content, str) else content
    kind = (mimetypes.guess_type(document.file_name)[0] or '').partition('/')[0]
    return chat_send_file(document.file_name, base64.b64encode(raw).decode(),
                          kind if kind in ('image', 'video', 'audio') else 'document', request_key, message=message,
                          caption=caption)
