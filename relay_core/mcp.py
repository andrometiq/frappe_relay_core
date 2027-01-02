"""Stateless, authenticated MCP endpoint over the Core's permission-checked services.

Endpoint: /api/method/relay_core.mcp.endpoint. Frappe API-key or OAuth authentication runs before this handler; the Hub
token never leaves the site's server configuration. Tools live in relay_core.mcp_tools.
"""
import json

import frappe

from relay_core.mcp_sign_in import is_mcp_token
from relay_core.mcp_tools import guide, registry
from relay_core.permissions import require_access

PROTOCOL = '2025-11-25'  # The newest version with the initialize handshake.
LEGACY = (PROTOCOL, '2025-06-18')
MODERN = '2026-07-28'  # No handshake: every request names its version and client in _meta.
META = 'io.modelcontextprotocol/'
SERVER = {'name': 'relay-core', 'version': '0.3.0'}
CACHE = {'ttlMs': 300_000, 'cacheScope': 'private'}  # The tool list depends on the user's roles.
SMALL_BYTES = 1024 * 1024
LARGE_BYTES = 7 * 1024 * 1024
AUTH_SCHEMES = ('token', 'bearer')  # An API key, or the OAuth sign-in Frappe offers in its 401 answer.


class ProtocolError(Exception):
    def __init__(self, code, message, data=None, status=200):
        super().__init__(message)
        self.code, self.data, self.status = code, data, status


def initialize(params):
    from relay_core.mcp_tools.coordination import remember_client
    remember_client(params.get('clientInfo'))
    return {'protocolVersion': negotiated(params.get('protocolVersion')),
            'capabilities': {'tools': {'listChanged': False}, 'resources': {'listChanged': False}},
            'serverInfo': SERVER, 'instructions': guide.INSTRUCTIONS}


def negotiated(requested):
    """The requested handshake version when served, else the nearest: the oldest for an older client, the newest for a newer one."""
    if requested in LEGACY:
        return requested
    return LEGACY[-1] if not isinstance(requested, str) or requested < LEGACY[-1] else PROTOCOL


def discover(params):
    return {'supportedVersions': [MODERN, *LEGACY], 'capabilities': {'tools': {}, 'resources': {}},
            'instructions': guide.INSTRUCTIONS, **CACHE}


def read_resource(params):
    try:
        return guide.read_resource(params.get('uri'))
    except LookupError as error:
        raise ProtocolError(-32002, str(error)) from None


def call_tool(params):
    name, arguments = params.get('name'), params.get('arguments')
    arguments = {} if arguments is None else arguments
    if registry.find(name) is None:
        raise ProtocolError(-32602, f'Unknown tool {name}; call tools/list')
    if not isinstance(arguments, dict):
        raise ProtocolError(-32602, 'Tool arguments must be an object')
    result = registry.call(name, arguments)
    if result['isError']:
        frappe.db.rollback()  # As the portal does when a Core call fails.
    return result


METHODS = {'initialize': initialize, 'ping': lambda params: {}, 'tools/call': call_tool, 'resources/read': read_resource,
           'tools/list': lambda params: {'tools': [entry.definition() for entry in registry.callable_tools()]},
           'resources/list': lambda params: {'resources': guide.resources()},
           'resources/templates/list': lambda params: {'resourceTemplates': []}}
HANDSHAKE_ONLY = ('initialize', 'ping')
CACHED = ('tools/list', 'resources/list', 'resources/read', 'resources/templates/list')
NAMED = {'tools/call': 'name', 'resources/read': 'uri'}


def dispatch(method, params):
    if method not in METHODS:
        raise ProtocolError(-32601, f'Unsupported method {method}')
    return METHODS[method](params)


def is_modern(params):
    meta = params.get('_meta')
    return isinstance(meta, dict) and META + 'protocolVersion' in meta


def dispatch_modern(method, params):
    """One request of the stateless protocol: its version, headers and client travel with it."""
    check_modern(method, params)
    from relay_core.mcp_tools.coordination import remember_client
    remember_client(params['_meta'].get(META + 'clientInfo'))
    try:
        result = discover(params) if method == 'server/discover' else dispatch(method, params)
    except ProtocolError as error:
        # This version has no own code for an unknown resource.
        raise ProtocolError(-32602, str(error), status=400) if error.code == -32002 else error from None
    return {'resultType': 'complete', **result, **(CACHE if method in CACHED else {}), '_meta': {META + 'serverInfo': SERVER}}


def check_modern(method, params):
    meta = params['_meta']
    version = meta[META + 'protocolVersion']
    if version != MODERN:
        raise ProtocolError(-32022, 'Unsupported protocol version', {'supported': [MODERN, *LEGACY], 'requested': version}, 400)
    expected = {'MCP-Protocol-Version': version, 'Mcp-Method': method,
                **({'Mcp-Name': params.get(NAMED[method])} if method in NAMED else {})}
    for header, value in expected.items():
        if header_value(header) != value:
            raise ProtocolError(-32020, f'Header mismatch: {header} must repeat the value of the request body', status=400)
    if not isinstance(meta.get(META + 'clientCapabilities'), dict):
        raise ProtocolError(-32602, f'_meta needs {META}clientCapabilities', status=400)
    if method in HANDSHAKE_ONLY or method not in METHODS and method != 'server/discover':
        raise ProtocolError(-32601, f'Method not found: {method}', status=404)


def header_value(name):
    """A request header; a value that is not plain ASCII arrives as =?base64?...?=."""
    value = frappe.get_request_header(name)
    if not (value and value.startswith('=?base64?') and value.endswith('?=')):
        return value
    import base64
    try:
        return base64.b64decode(value[9:-2], validate=True).decode()
    except ValueError:
        return None


def parsed_body():
    body = frappe.request.get_json()
    if not isinstance(body, dict) or body.get('jsonrpc') != '2.0' or not isinstance(body.get('method'), str):
        raise ProtocolError(-32600, 'Invalid JSON-RPC request')
    request_id = body.get('id')
    if isinstance(request_id, bool) or not isinstance(request_id, (str, int, type(None))):
        raise ProtocolError(-32600, 'Invalid request id')
    if not isinstance(body.get('params', {}), dict):
        raise ProtocolError(-32602, 'params must be an object')
    return body


def is_large_allowed(body):
    params = body.get('params') or {}
    entry = registry.find(params.get('name'))
    return body['method'] == 'tools/call' and entry is not None and entry.large


def respond(payload, status=200):
    from werkzeug.wrappers import Response
    if isinstance(payload, str):
        return Response(payload, status=status)
    return Response(json.dumps(payload), status=status, content_type='application/json', headers={'Cache-Control': 'no-store'})


@frappe.whitelist(methods=['GET', 'POST'], allow_guest=True)  # So a request without a token gets 401, not Frappe's 403.
def endpoint(**kwargs):
    if frappe.request.method == 'GET':
        return respond('This MCP server has no event stream', 405)
    # Frappe validates this token before dispatch; reject cookie-only browser use.
    scheme, _, token = (frappe.get_request_header('Authorization') or '').partition(' ')
    scheme = scheme.lower()
    if frappe.session.user == 'Guest' or scheme not in AUTH_SCHEMES:
        return respond('API key or OAuth sign-in required', 401)
    if scheme == 'bearer' and not is_mcp_token(token):
        return respond('This sign-in was made for another application. Connect an AI client to this address, or use an API key', 401)
    if frappe.get_request_header('Origin'):
        return respond('Browser access is not permitted', 403)
    require_access()
    length = frappe.request.content_length
    if not length or length > LARGE_BYTES:
        return respond('Request size rejected', 413)
    return answer(length)


def answer(length):
    """The JSON-RPC answer to one authenticated request of an accepted size."""
    request_id, status = None, 200
    try:
        body = parsed_body()
        request_id = body.get('id')
        if length > SMALL_BYTES and not is_large_allowed(body):
            return respond('Request size rejected', 413)
        if 'id' not in body:
            # Notifications never execute business actions.
            return respond('', 202) if body['method'].startswith('notifications/') else respond('Unsupported notification', 400)
        params = body.get('params', {})
        serve = dispatch_modern if is_modern(params) else dispatch
        response = {'jsonrpc': '2.0', 'id': request_id, 'result': serve(body['method'], params)}
    except ProtocolError as error:
        status = error.status
        response = {'jsonrpc': '2.0', 'id': request_id,
                    'error': {'code': error.code, 'message': str(error), **({'data': error.data} if error.data else {})}}
    except Exception:  # No provider or site secret, or raw exception text, crosses the MCP boundary.
        frappe.db.rollback()
        frappe.log_error(title='Relay MCP request failed')
        response = {'jsonrpc': '2.0', 'id': request_id, 'error': {'code': -32603, 'message': registry.GENERIC_ERROR}}
    return respond(response, status)
