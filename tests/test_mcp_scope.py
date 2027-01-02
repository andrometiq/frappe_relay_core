import types
import unittest
from unittest.mock import Mock, patch

import frappe
import relay_core.mcp_tools  # noqa: F401  Registers every tool.
from relay_core.mcp_tools import coordination, registry, scope

CHAT, OTHER_CHAT = 'RELAY-CON-0000000001', 'RELAY-CON-0000000002'
MESSAGE, OWN, FOREIGN = 'RELAY-MSG-0000000010', 'RELAY-MSG-0000000011', 'RELAY-MSG-0000000020'
PERSON, CH, KEY, NOTE_KEY = 'Ram Kumar', 'RELAY-CH-0000000001', 'scope-key-0001', 'scope-note-key-00001'
OWN_NUMBER, OTHER_NUMBER = '919876543210', '919800000000'
SECRET = 'test-scope-secret'
OWN_RECORD, OTHER_RECORD = ('Customer', 'CUST-1'), ('Customer', 'CUST-2')


class Row(dict):
    __getattr__ = dict.get


class FakeSite:
    """The frappe surface scope reads: roles, site config, the request headers and the message, contact and endpoint rows."""

    PermissionError = frappe.PermissionError

    def __init__(self, user='agent@x.test', roles=('Relay Communication User', 'Relay Scoped Agent'), header=MESSAGE):
        self.session = types.SimpleNamespace(user=user)
        self.headers = signed(header) if header else {}
        self.conf = {scope.SECRET: SECRET}
        self.local = types.SimpleNamespace(request=object())
        self.get_roles = lambda: list(roles)
        self.get_request_header = self.headers.get
        self.messages = {MESSAGE: CHAT, OWN: CHAT, FOREIGN: OTHER_CHAT}
        self.records = dict.fromkeys(self.messages, OWN_RECORD)
        self.endpoints = {endpoint_key(OWN_NUMBER): CHAT, endpoint_key(OTHER_NUMBER): OTHER_CHAT}
        self.db = types.SimpleNamespace(get_value=self.get_value)

    def get_value(self, doctype, name, field, as_dict=False):
        if doctype == 'Relay Message' and as_dict:
            return Row(name=name, relay_contact=self.messages[name], business_doctype=self.records[name][0],
                       business_name=self.records[name][1]) if name in self.messages else None
        if doctype == 'Relay Message' and field == 'channel':
            return CH if name in self.messages else None
        if doctype == 'Relay Message':
            return self.messages.get(name)
        if doctype == 'Relay Contact':
            return {CHAT: PERSON, OTHER_CHAT: 'Someone Else'}.get(name)
        if doctype == 'Relay Message Action':
            return ACTIONS.get(name)
        if doctype == 'Relay Contact Endpoint':
            return self.endpoints.get(name['endpoint_key'])
        raise AssertionError(f'unexpected read {doctype} {name}')


def action(number):
    return f'RELAY-MA-{number:010}'


ACTIONS = {action(1): Row(owner='agent@x.test', source_message=OWN), action(2): Row(owner='agent@x.test', start_contact=CHAT),
           action(3): Row(owner='agent@x.test', source_message=FOREIGN), action(4): Row(owner='other@x.test', source_message=OWN),
           action(5): Row(owner='agent@x.test', start_contact=OTHER_CHAT), action(6): Row(owner='agent@x.test')}


def signed(message, secret=SECRET):
    return {scope.HEADER: message, scope.SIGNATURE: scope.signature(secret, message)}


def endpoint_key(number):
    from relay_core.messaging_api import endpoint_key as key
    return key(CH, number)


def send(**extra):
    return {'message': OWN, 'text': 'Hi', 'request_key': KEY, **extra}


def media(number):
    return {'number': number, 'channel': CH, 'media_url': 'https://x.test/a.pdf', 'media_type': 'document', 'request_key': KEY}


def template(number, record):
    return {'number': number, 'channel': CH, 'template': 'order_update', 'language': 'en', 'request_key': KEY,
            'business_doctype': record[0], 'business_name': record[1]}


def email(address, message=OWN):
    return {'to': [address], 'subject': 'Order', 'body': 'Hello', 'channel': CH, 'request_key': KEY,
            **({'message': message} if message else {})}


def start(person, record):
    return {'contact': person, 'channel': CH, 'business_doctype': record[0], 'business_name': record[1], 'kind': 'text',
            'text': 'Hi', 'request_key': KEY}


# tool: (arguments inside the scope, arguments that leave it)
FAMILIES = {
    'reply_context': ({'contact': CHAT}, {'contact': OTHER_CHAT}),
    'messages_list': ({'contact': CHAT}, {'contact': OTHER_CHAT}),
    'contacts_read': ({'contact': CHAT}, {'contact': OTHER_CHAT}),
    'chat_claim': ({'contact': CHAT, 'minutes': 5}, {'contact': OTHER_CHAT, 'minutes': 5}),
    'chat_release': ({'contact': CHAT}, {'contact': OTHER_CHAT}),
    'chat_typing': ({'contact': CHAT}, {'contact': OTHER_CHAT}),
    'chat_mark_read': ({'contact': CHAT, 'read': 1}, {'contact': OTHER_CHAT, 'read': 1}),
    'chat_comment_add': ({'contact': CHAT, 'body': 'note', 'request_key': NOTE_KEY, 'messages': [OWN]},
                         {'contact': CHAT, 'body': 'note', 'request_key': NOTE_KEY, 'messages': [OWN, FOREIGN]}),
    'messages_read_one': ({'message': OWN}, {'message': FOREIGN}),
    'messages_media_read': ({'message': OWN}, {'message': FOREIGN}),
    'messages_document_read': ({'message': OWN}, {'message': FOREIGN}),
    'message_feedback_list': ({'message': OWN}, {'message': FOREIGN}),
    'message_feedback_add': ({'message': OWN, 'text': 'Good', 'request_key': NOTE_KEY},
                             {'message': FOREIGN, 'text': 'Good', 'request_key': NOTE_KEY}),
    'send_status': ({'message': OWN}, {'batch': 'BATCH-1'}),
    'send_retry': ({'message': OWN}, {'message': FOREIGN}),
    'chat_send_text': (send(after_message=OWN), send(message=FOREIGN)),
    'chat_send_other': ({'message': OWN, 'kind': 'sticker', 'data': {'sticker_message': OWN}, 'request_key': KEY},
                        {'message': OWN, 'kind': 'sticker', 'data': {'sticker_message': FOREIGN}, 'request_key': KEY}),
    'chat_send_media': (media(OWN_NUMBER), media(OTHER_NUMBER)),
    'chat_send_file': ({**media(OWN_NUMBER), 'filename': 'a.txt', 'content_base64': 'aGVsbG8=', 'media_url': None},
                       {**media(OTHER_NUMBER), 'filename': 'a.txt', 'content_base64': 'aGVsbG8=', 'media_url': None}),
    'chat_send_template': (template(OWN_NUMBER, OWN_RECORD), template(OWN_NUMBER, OTHER_RECORD)),
    'chat_send_email': (email('ram@x.test'), email('other@x.test')),
    'chat_start': (start(PERSON, OWN_RECORD), start('Someone Else', OWN_RECORD)),
    'app_tools_list': ({'message': OWN}, {'message': FOREIGN}),
    'app_tool_call': ({'message': OWN, 'tool': 'acme.open_orders'}, {'message': FOREIGN, 'tool': 'acme.open_orders'}),
    'app_tools_run_code': ({'message': OWN, 'code': 'result = 1'}, {'message': FOREIGN, 'code': 'result = 1'}),
    'app_tool_send_file': ({'message': OWN, 'file': '/private/files/a.pdf', 'request_key': KEY},
                           {'message': FOREIGN, 'file': '/private/files/a.pdf', 'request_key': KEY}),
    'chat_send_staff_file': ({'message': OWN, 'file': 'f0000001', 'request_key': KEY},
                             {'message': FOREIGN, 'file': 'f0000001', 'request_key': KEY}),
    'chat_send_update_template': ({'message': OWN, 'text': 'Update', 'file': 'f0000001', 'request_key': KEY},
                                  {'message': FOREIGN, 'text': 'Update', 'file': 'f0000001', 'request_key': KEY}),
    'tickets_list': ({'contact': CHAT}, {'query': 'late'}),
    'tickets_read': ({'name': 'TKT-1'}, {'name': 'TKT-2'}),
    'tickets_update': ({'name': 'TKT-1', 'action': 'close'}, {'name': 'TKT-2', 'action': 'close'}),
    'tickets_keep': ({'messages': [OWN], 'ticket': 'TKT-1', 'request_key': 'turn-0001'}, {'messages': [OWN], 'ticket': 'TKT-2', 'request_key': 'turn-0001'}),
    'tickets_checked': ({'message': OWN}, {'message': FOREIGN}),
    'tickets_create': ({'subject': 'Late', 'messages': [OWN]}, {'subject': 'Late', 'messages': [FOREIGN]}),
    'memory_read': ({'record_doctype': OWN_RECORD[0], 'record_name': OWN_RECORD[1]},
                    {'record_doctype': OTHER_RECORD[0], 'record_name': OTHER_RECORD[1]}),
}
REFUSED = ('persona_save', 'knowledge_save', 'events_save', 'events_attach', 'templates_create', 'templates_delete',
           'campaigns_create', 'campaigns_control', 'flows_save', 'flows_publish', 'contacts_create', 'contacts_set_links',
           'contacts_set_primary', 'contacts_search', 'skills_save', 'skills_list', 'inbox_list', 'messages_list_unread',
           'changes_since', 'activity_log', 'chat_update', 'chat_send_telegram', 'records_list', 'records_messages', 'relay.whatsapp.send_text')


def arguments_of(values):
    return {key: value for key, value in values.items() if value is not None}


class ScopedAgentTests(unittest.TestCase):
    def setUp(self):
        self.site = FakeSite()
        self.patches = [
            patch.object(scope, 'frappe', self.site), patch('relay_core.permissions.can_write', return_value=True),
            patch('relay_core.business_access.primary', return_value=None),
            patch('relay_core.tickets.contact_tickets', side_effect=lambda chat: ['TKT-1'] if chat == CHAT else ['TKT-2']),
            patch('relay_core.email.bound', side_effect=lambda chat, channel, address: (chat, address) == (CHAT, 'ram@x.test')),
            patch('relay_core.messaging_api.destination_number', side_effect=lambda number: number.lstrip('+')),
            patch.object(coordination, 'run', side_effect=lambda entry, values: entry.handler(
                **{key: value for key, value in values.items() if key != 'after_message'}))]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()

    def call(self, name, arguments):
        handler = Mock(return_value={'ok': 1})
        with patch.object(registry.TOOLS[name], 'handler', handler):
            return registry.call(name, arguments_of(arguments)), handler

    def test_next_step_send_status_works_for_an_own_send_of_this_chat_only(self):
        for number in (1, 2):
            self.assertFalse(self.call('send_status', {'action': action(number)})[0]['isError'], number)
        for number in (3, 4, 5, 6, 7):
            self.assert_refused('send_status', {'action': action(number)})
        self.assert_refused('send_status', {'action': action(1), 'batch': 'BATCH-1'})
        self.assert_refused('send_status', {})

    def assert_refused(self, name, arguments):
        result, handler = self.call(name, arguments)
        handler.assert_not_called()
        self.assertTrue(result['isError'], name)
        self.assertTrue(result['content'][0]['text'].startswith('Not permitted'), (name, result['content'][0]['text']))

    def test_every_tool_family_works_in_its_own_chat_and_is_refused_in_another(self):
        for name, (inside, outside) in FAMILIES.items():
            with self.subTest(name):
                result, handler = self.call(name, inside)
                self.assertFalse(result['isError'], (name, result))
                handler.assert_called_once()
                self.assert_refused(name, outside)

    def test_only_the_record_of_the_scope_message_is_in_reach(self):
        uses = {'app_tool_call': {'message': OWN, 'tool': 'acme.open_orders'}, 'app_tools_run_code': {'message': OWN, 'code': 'result = 1'},
                'app_tools_list': {'message': OWN}, 'app_tool_send_file': {'message': OWN, 'file': '/private/files/a.pdf', 'request_key': KEY}}
        for chosen, older, allowed in ((OWN_RECORD, OWN_RECORD, True), (OWN_RECORD, (None, None), True), (OWN_RECORD, OTHER_RECORD, False),
                                       ((None, None), OWN_RECORD, False), ((None, None), (None, None), True)):
            self.site.records.update({MESSAGE: chosen, OWN: older})
            for tool, arguments in uses.items():
                with self.subTest(tool=tool, chosen=chosen, older=older):
                    if allowed:
                        self.assertFalse(self.call(tool, arguments)[0]['isError'])
                    else:
                        self.assert_refused(tool, arguments)
        self.site.records[MESSAGE] = (None, None)
        for tool in ('memory_read', 'chat_send_template', 'chat_start'):
            with self.subTest(tool=tool):
                self.assert_refused(tool, FAMILIES[tool][0])

    def test_memory_read_of_one_chat_needs_the_scope_chat(self):
        self.assertFalse(self.call('memory_read', {'contact': CHAT})[0]['isError'])
        self.assert_refused('memory_read', {'contact': OTHER_CHAT})
        self.assert_refused('memory_read', {'contact': OTHER_CHAT, 'record_doctype': OWN_RECORD[0],
                                            'record_name': OWN_RECORD[1]})

    def test_a_send_after_a_message_of_another_chat_is_refused(self):
        self.assert_refused('chat_send_text', send(after_message=FOREIGN))

    def test_an_email_send_needs_the_scope_message(self):
        self.assert_refused('chat_send_email', email('ram@x.test', message=None))

    def test_a_reply_to_a_message_cannot_name_another_channel(self):
        other = 'RELAY-CH-0000000002'
        file = {'message': OWN, 'filename': 'a.txt', 'content_base64': 'aGVsbG8=', 'media_type': 'document',
                'request_key': KEY}
        self.assertFalse(self.call('chat_send_file', file)[0]['isError'])
        self.assertFalse(self.call('chat_send_file', dict(file, channel=CH))[0]['isError'])
        self.assert_refused('chat_send_file', dict(file, channel=other))
        self.assert_refused('chat_send_email', dict(email('ram@x.test'), channel=other))

    def test_tools_without_a_scope_target_work(self):
        for name, arguments in (('guide_read', {}), ('persona_read', {}), ('templates_list', {}), ('events_list', {}),
                                ('business_lookup', {'business_type': 'Distributor'})):
            with self.subTest(name):
                result, handler = self.call(name, arguments)
                self.assertFalse(result['isError'])
                handler.assert_called_once()

    def test_admin_and_directory_tools_are_refused(self):
        for name in REFUSED:
            with self.subTest(name), self.assertRaisesRegex(frappe.PermissionError, 'not available to a scoped agent'):
                scope.require(name, {})
        self.assert_refused('inbox_list', {})

    def assert_only_the_guide(self, headers):
        self.site.headers.clear()
        self.site.headers.update(headers)
        self.assert_refused('reply_context', {'contact': CHAT})
        self.assertFalse(self.call('guide_read', {})[0]['isError'])

    def test_a_missing_unknown_or_malformed_header_allows_only_the_guide(self):
        for headers in ({}, signed('RELAY-MSG-0000099999'), signed('TKT-1')):
            with self.subTest(headers):
                self.assert_only_the_guide(headers)

    def test_a_missing_or_wrong_signature_allows_only_the_guide(self):
        other = signed(FOREIGN)[scope.SIGNATURE]
        for signature in (None, '', 'ab' * 32, other, signed(MESSAGE, 'another-secret')[scope.SIGNATURE], 'é' * 64):
            with self.subTest(signature):
                self.assert_only_the_guide({scope.HEADER: MESSAGE, **({scope.SIGNATURE: signature} if signature is not None else {})})

    def test_a_site_without_the_secret_allows_only_the_guide(self):
        for secret in (None, ''):
            with self.subTest(secret):
                self.site.conf = {scope.SECRET: secret}
                self.assert_only_the_guide(signed(MESSAGE))

    def test_a_ticket_is_written_only_in_the_signed_chat_also_over_plain_http(self):
        from relay_core import tickets
        ticket = lambda *names: Row(messages=[Row(message=name) for name in names])
        with patch.object(tickets, 'frappe', self.site):
            self.assertTrue(tickets.in_scope(ticket(OWN, FOREIGN)), 'The first message names the chat')
            self.assertFalse(tickets.in_scope(ticket(FOREIGN)))
            self.assertFalse(tickets.in_scope(ticket()), 'A ticket without a chat is no chat of a customer')
            self.site.headers.clear()
            self.assertFalse(tickets.in_scope(ticket(OWN)), 'No signature, no chat')
            self.site.get_roles = lambda: ['Relay Communication User']
            self.assertTrue(tickets.in_scope(ticket(FOREIGN)))

    def test_the_signature_names_the_scope_chat(self):
        self.site.headers.clear()
        self.site.headers.update(signed(FOREIGN))
        self.assertFalse(self.call('reply_context', {'contact': OTHER_CHAT})[0]['isError'])
        self.assert_refused('reply_context', {'contact': CHAT})

    def test_tools_list_shows_only_the_scope_tools(self):
        names = {entry.name for entry in registry.callable_tools()}
        self.assertTrue(names)
        self.assertLessEqual(names, set(scope.RULES))
        self.assertNotIn('persona_save', names)


class UnscopedUserTests(unittest.TestCase):
    def test_a_user_without_the_role_is_not_limited(self):
        site = FakeSite(roles=('Relay Communication User',), header=None)
        with patch.object(scope, 'frappe', site), patch('relay_core.permissions.can_write', return_value=True):
            handler = Mock(return_value={'ok': 1})
            with patch.object(registry.TOOLS['reply_context'], 'handler', handler):
                result = registry.call('reply_context', {'contact': OTHER_CHAT})
            names = {entry.name for entry in registry.callable_tools()}
        self.assertFalse(result['isError'])
        handler.assert_called_once()
        self.assertEqual(names, {entry.name for entry in registry.listed()})

    def test_administrator_is_never_scoped(self):
        site = FakeSite(user='Administrator', header=None)
        with patch.object(scope, 'frappe', site):
            self.assertFalse(scope.is_scoped_agent())
            scope.require('persona_save', {})


class RuleTests(unittest.TestCase):
    def test_rules_name_registered_tools_and_known_checks(self):
        for name, checks in scope.RULES.items():
            self.assertIn(name, registry.TOOLS)
            for check in checks:
                self.assertIn(check, scope.CHECKS)
                self.assertTrue(callable(getattr(scope.Scope, 'has_' + check)))


if __name__ == '__main__':
    unittest.main()
