"""Which OAuth sign-ins the MCP endpoint takes.

Frappe keeps no audience on a token and gives a self-registered client the scope "all", so neither tells what a token is for.
The client does: its sign-in code goes only to its redirect addresses, so a client whose addresses all belong to an AI connector
can hand the token to nobody else. A site names further clients in the config list relay_mcp_oauth_clients."""
import re

import frappe

CLIENTS = 'relay_mcp_oauth_clients'
NAME = r'(?!\.+$)[\w.~-]+'
CONNECTORS = tuple(re.compile(address, re.ASCII) for address in (
    r'https://claude\.(?:ai|com)/api/mcp/auth_callback',
    r'https://chatgpt\.com/connector_platform_oauth_redirect',
    r'https://chatgpt\.com/connector/oauth/' + NAME,
    r'https://oauth-redirect\.googleusercontent\.com/[ar]/' + NAME,  # Gemini
    r'https://vertexaisearch\.cloud\.google\.com/oauth-redirect'))  # Gemini Enterprise


def is_mcp_token(token: str) -> bool:
    """A token of the session user that was given to an AI connector or to a client the site named."""
    row = frappe.db.get_value('OAuth Bearer Token', token, ['client', 'user'], as_dict=True) if token else None
    return bool(row) and row.user == frappe.session.user and is_mcp_client(row.client)


def is_mcp_client(name: str) -> bool:
    if name in (frappe.conf.get(CLIENTS) or ()):
        return True
    client = frappe.db.get_value('OAuth Client', name, ['redirect_uris', 'default_redirect_uri'], as_dict=True)
    addresses = f'{client.redirect_uris or ""} {client.default_redirect_uri or ""}'.split() if client else []
    return bool(addresses) and all(any(known.fullmatch(address) for known in CONNECTORS) for address in addresses)
