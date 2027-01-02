"""Scoped agents: an MCP user with the Relay Scoped Agent role answers one customer turn and acts only inside it.

The trusted MCP proxy names that turn's message in the X-Relay-Scope-Message header of every request and signs it in
X-Relay-Scope-Signature with the site's relay_scope_secret; the model never sets either. The scope is the message's chat, the Frappe Contact behind it and the business record that the message names,
if it names one. Tools not in RULES are refused; the tools in RULES run only when every target argument is inside the scope.
"""
import hashlib
import hmac
import re
from dataclasses import dataclass

import frappe

HEADER = 'X-Relay-Scope-Message'
SIGNATURE = 'X-Relay-Scope-Signature'
SECRET = 'relay_scope_secret'
MESSAGE_ID = re.compile(r'^RELAY-MSG-[0-9]{10}$')
GUIDE = 'guide_read'

# tool: the Scope checks its arguments must pass. after_message is always checked.
RULES: dict[str, tuple[str, ...]] = {
    GUIDE: (), 'persona_read': (), 'knowledge_list': (), 'knowledge_read': (), 'events_list': (), 'events_read': (),
    'templates_list': (), 'business_lookup_types': (), 'business_lookup': (),
    'reply_context': ('chat',), 'messages_list': ('chat',), 'contacts_read': ('chat',), 'chat_mark_read': ('chat',),
    'chat_claim': ('chat',), 'chat_release': ('chat',), 'chat_typing': ('chat',), 'tickets_list': ('chat',), 'chat_comment_add': ('chat', 'messages'),
    'messages_read_one': ('message',), 'messages_media_read': ('message',), 'messages_document_read': ('message',),
    'message_feedback_list': ('message',), 'message_feedback_add': ('message',), 'send_status': ('sent',),
    'send_retry': ('message',), 'chat_send_text': ('message',), 'chat_send_choices': ('message',),
    'chat_send_other': ('message', 'sticker'), 'chat_send_file': ('file_target', 'message_channel'), 'chat_send_media': ('number',),
    'chat_send_template': ('number', 'business'), 'chat_send_email': ('message', 'message_channel', 'emails'), 'chat_start': ('person', 'business'),
    'app_tools_list': ('message', 'record'), 'app_tool_call': ('message', 'record'), 'app_tools_run_code': ('message', 'record'),
    'app_tool_send_file': ('message', 'record'), 'chat_send_staff_file': ('message',), 'chat_send_update_template': ('message',), 'tickets_create': ('messages',), 'tickets_keep': ('messages', 'kept'),
    'tickets_checked': ('message',), 'tickets_read': ('ticket',), 'tickets_update': ('ticket',),
    'memory_read': ('memory',),
}
# check: what it requires, for docs/mcp.md.
CHECKS = {
    'chat': '`contact` is the scope chat', 'person': '`contact` is the Frappe Contact of the scope chat',
    'message': '`message` is a message of the scope chat',
    'record': 'the business record that `message` names, when it names one, is a scope record',
    'sent': '`message` is a message of the scope chat, or `action` is a send of the agent itself in that chat; no `batch`', 'messages': 'every one of `messages` is a message of the scope chat',
    'sticker': '`data.sticker_message`, when given, is a message of the scope chat',
    'number': '`number` on `channel` is a verified endpoint of the scope chat',
    'file_target': '`message` is a message of the scope chat, or `number` on `channel` is its verified endpoint',
    'message_channel': '`channel`, when given with `message`, is the channel of that message: a reply goes on its own channel',
    'emails': 'every `to` and `cc` address is a verified endpoint of the scope chat on `channel`',
    'business': '`business_doctype` and `business_name`, when given, are a scope record',
    'memory': '`contact`, when given, is the scope chat; else `record_doctype` and `record_name` are a scope record',
    'kept': '`ticket`, when given, is a ticket of the scope chat',
    'ticket': '`name` is a ticket of the scope chat (its first message is from that chat)',
}


def message_row(name: str):
    return frappe.db.get_value('Relay Message', name, ['name', 'relay_contact', 'business_doctype', 'business_name',
                                                       'legacy_triage'], as_dict=True)


@dataclass(frozen=True)
class Scope:
    message: str
    chat: str
    person: str | None
    records: frozenset

    @classmethod
    def of(cls, message: str) -> 'Scope | None':
        """The scope of one Relay Message, or None for an unknown message."""
        from relay_core.business_access import reference
        row = message_row(message)
        if not row or not row.relay_contact:
            return None
        # Another record of the same Contact stays out of reach, and so does every record while the message names none.
        business = reference(row)
        return cls(message, row.relay_contact, frappe.db.get_value('Relay Contact', row.relay_contact, 'contact'),
                   frozenset({tuple(business)} if business else ()))

    def is_chat_message(self, name) -> bool:
        return isinstance(name, str) and frappe.db.get_value('Relay Message', name, 'relay_contact') == self.chat

    def has_message(self, arguments) -> bool:
        return self.is_chat_message(arguments.get('message'))

    def has_sent(self, arguments) -> bool:
        if arguments.get('batch'):
            return False
        return self.is_own_send(arguments['action']) if arguments.get('action') else self.has_message(arguments)

    def is_own_send(self, action) -> bool:
        row = frappe.db.get_value('Relay Message Action', action, ['owner', 'source_message', 'start_contact'], as_dict=True)
        return bool(row) and row.owner == frappe.session.user and (
            self.is_chat_message(row.source_message) if row.source_message else row.start_contact == self.chat)

    def has_chat(self, arguments) -> bool:
        return arguments.get('contact') == self.chat

    def has_person(self, arguments) -> bool:
        return bool(self.person) and arguments.get('contact') == self.person

    def has_after_message(self, arguments) -> bool:
        return 'after_message' not in arguments or self.is_chat_message(arguments['after_message'])

    def has_messages(self, arguments) -> bool:
        return all(self.is_chat_message(name) for name in arguments.get('messages') or ())

    def has_record(self, arguments) -> bool:
        from relay_core.business_access import reference
        business = reference(message_row(arguments['message']))
        return not business or tuple(business) in self.records

    def has_sticker(self, arguments) -> bool:
        sticker = (arguments.get('data') or {}).get('sticker_message')
        return not sticker or self.is_chat_message(sticker)

    def has_number(self, arguments) -> bool:
        from relay_core.messaging_api import destination_number, endpoint_key
        if not (arguments.get('number') and arguments.get('channel')):
            return False
        key = endpoint_key(arguments['channel'], destination_number(arguments['number']))
        return frappe.db.get_value('Relay Contact Endpoint', {'endpoint_key': key, 'verified': 1}, 'relay_contact') == self.chat

    def has_message_channel(self, arguments) -> bool:
        message, channel = arguments.get('message'), arguments.get('channel')
        return not (message and channel) or frappe.db.get_value('Relay Message', message, 'channel') == channel

    def has_file_target(self, arguments) -> bool:
        return self.has_message(arguments) if arguments.get('message') else self.has_number(arguments)

    def has_emails(self, arguments) -> bool:
        from relay_core.email import bound, recipients
        addresses = recipients(arguments.get('to'), required=True) + recipients(arguments.get('cc'))
        return all(bound(self.chat, arguments.get('channel'), address) for address in addresses)

    def has_business(self, arguments) -> bool:
        pair = (arguments.get('business_doctype'), arguments.get('business_name'))
        return pair == (None, None) or pair in self.records

    def has_memory(self, arguments) -> bool:
        if arguments.get('contact'):
            return self.has_chat(arguments)
        return (arguments.get('record_doctype'), arguments.get('record_name')) in self.records

    def has_ticket(self, arguments) -> bool:
        from relay_core.tickets import contact_tickets
        return arguments.get('name') in contact_tickets(self.chat)

    def has_kept(self, arguments) -> bool:
        return not arguments.get('ticket') or self.has_ticket({'name': arguments['ticket']})


def is_scoped_agent() -> bool:
    from relay_core.permissions import SCOPED_AGENT
    return frappe.session.user != 'Administrator' and SCOPED_AGENT in frappe.get_roles()


def is_tool_allowed(name: str) -> bool:
    """A tool the session user may call at all; tools/list shows only these."""
    return name in RULES or not is_scoped_agent()


def signature(secret: str, message: str) -> str:
    """The hex HMAC-SHA256 of the message name that the proxy sends in X-Relay-Scope-Signature."""
    return hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()


def current() -> Scope | None:
    """The scope the proxy named and signed in this request, or None when a header, its signature or the site's
    secret is missing or wrong, or the message is unknown."""
    if not getattr(frappe.local, 'request', None):
        return None
    message, signed = frappe.get_request_header(HEADER), frappe.get_request_header(SIGNATURE)
    secret = frappe.conf.get(SECRET)
    if not (secret and isinstance(message, str) and MESSAGE_ID.match(message) and isinstance(signed, str)):
        return None
    if not hmac.compare_digest(signature(secret, message).encode(), signed.encode()):
        return None
    return Scope.of(message)


def in_scope(business: tuple[str, str] | None) -> tuple[str, str] | None:
    """The business record, or None when the session user is a scoped agent whose message does not name it."""
    if not business or not is_scoped_agent():
        return business
    scope = current()
    return business if scope and tuple(business) in scope.records else None


def scoped_profile(profile: dict) -> dict:
    """The contact's profile, without the details of a primary record that is outside the scope."""
    primary = profile.get('primary')
    return profile if not primary or in_scope((primary['doctype'], primary['name'])) else {**profile, 'primary': None}


def require(name: str, arguments: dict) -> None:
    """Refuse a scoped agent's call that leaves its scope; other users pass unchanged."""
    if not is_scoped_agent() or name == GUIDE:
        return
    if name not in RULES:
        raise frappe.PermissionError(f'{name} is not available to a scoped agent')
    scope = current()
    if scope is None:
        raise frappe.PermissionError(f'A scoped agent needs a known message in {HEADER}, signed in {SIGNATURE}')
    for check in ('after_message', *RULES[name]):
        if not getattr(scope, 'has_' + check)(arguments):
            raise frappe.PermissionError(f'{name} may act only in the chat of {scope.message} ({check})')
