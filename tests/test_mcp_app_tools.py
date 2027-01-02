"""App tools over MCP: approved hook tools run for a message's sender with the Relay AI scope, code hash and chat
access checks, size limits, code mode and one hashed log row per request."""
import json
import types
from datetime import datetime
import unittest
from unittest.mock import Mock, patch

import frappe

import relay_core.mcp_tools  # noqa: F401  Registers every tool.
from relay_core.ai.registry import ToolContext, bridge, relay_tool, sandbox
from relay_core.ai.registry.builtin import UNAVAILABLE
from relay_core.ai.registry.context import DISABLED_USER
from relay_core.mcp_tools import app_tools, registry
from relay_core.mcp_tools.registry import READ
from test_ai_registry import open_orders, open_orders_changed
from test_ai_skills import Doc


def setUpModule():
    """No user in these tests is a scoped agent."""
    unscoped = patch('relay_core.mcp_tools.scope.is_scoped_agent', return_value=False)
    unscoped.start()
    unittest.addModuleCleanup(unscoped.stop)


MSG, CON, ENDPOINT = 'RELAY-MSG-0000000002', 'RELAY-CON-0000000001', 'test-endpoint-1'


@relay_tool(audience='customer', label='Order total', business_doctype='Customer')
def order_total(*, ctx: ToolContext) -> dict:
    """Sum of the sender's own orders."""
    raise RuntimeError('db password leaked')


@relay_tool(audience='customer', label='Propose order', kind='action', business_doctype='Customer')
def propose_order(*, ctx: ToolContext) -> dict:
    """Propose an order."""
    return {}


@relay_tool(audience='customer', label='Invoice PDF', business_doctype='Customer')
def invoice_pdf(*, ctx: ToolContext) -> dict:
    """The sender's latest invoice as a PDF."""
    return {'invoice': 'INV-1', 'file_name': 'inv-1.pdf', 'file_url': '/private/files/inv-1.pdf',
            'other': '/private/files/missing.pdf'}


TOOLS = {'acme_app.tools.open_orders': open_orders, 'acme_app.tools.order_total': order_total,
         'acme_app.tools.propose_order': propose_order, 'acme_app.tools.invoice_pdf': invoice_pdf}
CALL_START = datetime(2026, 12, 1, 10, 0)
FILES = {'/private/files/inv-1.pdf': frappe._dict(name='FILE-1', attached_to_doctype='Sales Invoice', attached_to_name='INV-1',
                                                  creation=datetime(2026, 11, 1)),
         '/private/files/secret.pdf': frappe._dict(name='FILE-2', attached_to_doctype=None, attached_to_name=None,
                                                   creation=datetime(2026, 11, 1)),
         '/private/files/new.pdf': frappe._dict(name='FILE-3', attached_to_doctype=None, attached_to_name=None,
                                                creation=datetime(2026, 12, 1, 10, 0, 1))}


def manifest(key, tool):
    return dict(kind='tool', audience=tool.audience, business_doctype=tool.business_doctype, code_hash=tool.code_hash,
                path=next(path for path, item in TOOLS.items() if item is tool))


class AppToolCase(unittest.TestCase):
    def setUp(self):
        self.skill = Doc(name='Orders', business_doctype='Customer', allowed_tools=json.dumps(
            [{'capability': key} for key in ('acme.open_orders', 'acme.order_total', 'acme.propose_order',
                                             'acme.invoice_pdf')]))
        self.manifests = {'acme.open_orders': manifest('acme.open_orders', open_orders),
                          'acme.order_total': manifest('acme.order_total', order_total),
                          'acme.propose_order': manifest('acme.propose_order', propose_order),
                          'acme.invoice_pdf': manifest('acme.invoice_pdf', invoice_pdf)}
        self.approved = set(self.manifests)

        def active(key):
            if key not in self.approved:
                raise ValueError('Capability is not approved')
            return self.manifests[key]
        self.enterContext(patch('relay_core.ai.capabilities.active', side_effect=active))
        self.enterContext(patch.object(frappe, 'get_attr', side_effect=lambda path: TOOLS[path], create=True))
        self.context = self.enterContext(patch('relay_core.ai.service.context', return_value=(
            'sam@example.com', ('Customer', 'Acme Textiles'),
            {'company': 'Acme', 'contact': CON, 'provider': 'WhatsApp', 'endpoint': ENDPOINT})))
        self.contact_user = self.enterContext(patch('relay_core.identity.contact_user', return_value='sam@example.com'))
        self.enabled = {'sam@example.com': 1}
        self.candidates = self.enterContext(patch('relay_core.ai.matching.candidates', return_value=[self.skill]))
        self.enterContext(patch.object(frappe, 'get_doc', side_effect=self.get_doc, create=True))
        self.enterContext(patch.object(frappe, 'db', Mock(), create=True))
        frappe.db.get_value.side_effect = lambda doctype, filters, field, as_dict=False: (
            self.enabled.get(filters) if doctype == 'User' else FILES.get(filters['file_url']))
        self.enterContext(patch.object(frappe, 'set_user', side_effect=lambda user: setattr(frappe.session, 'user', user),
                                       create=True))
        self.enterContext(patch.object(app_tools, 'now_datetime', return_value=CALL_START))
        self.cache = {}
        self.enterContext(patch.object(frappe, 'cache', types.SimpleNamespace(
            set_value=lambda key, value, expires_in_sec: self.cache.__setitem__(key, (value, expires_in_sec)),
            get_value=lambda key: self.cache.get(key, (None,))[0]), create=True))
        self.enterContext(patch.object(frappe, 'session', types.SimpleNamespace(user='agent@example.com'), create=True))
        self.enterContext(patch.object(frappe, 'log_error', create=True))
        self.enterContext(patch('relay_core.mcp_tools.coordination.client_name', return_value='agent'))
        self.permitted = self.enterContext(patch.object(app_tools, 'permitted_document', return_value=types.SimpleNamespace(
            relay_contact=CON, channel='RELAY-CH-0000000001')))
        self.readable = self.enterContext(patch.object(app_tools, 'readable_contact'))
        self.logs = []

    def get_doc(self, doctype, name=None):
        if isinstance(doctype, dict):
            self.logs.append(doctype)
            return Mock()
        return Mock(name=name)

    def call(self, name, arguments):
        return registry.call(name, arguments)


class BridgeTests(AppToolCase):
    def test_only_approved_customer_read_tools_with_the_ai_sender_scope_are_offered(self):
        tools = bridge.message_tools(MSG)
        self.assertEqual(set(tools), {'acme.open_orders', 'acme.order_total', 'acme.invoice_pdf'})
        entry = tools['acme.open_orders']
        self.assertEqual((entry.context.user, entry.context.business, entry.context.run, entry.context.skill),
                         ('sam@example.com', ('Customer', 'Acme Textiles'), None, self.skill))
        self.assertEqual(self.context.call_args.kwargs, {'automation': False, 'user_without_business': True})
        self.approved.discard('acme.open_orders')
        self.assertEqual(set(bridge.message_tools(MSG)), {'acme.order_total', 'acme.invoice_pdf'})

    def test_a_skill_without_a_sender_scope_is_skipped_and_none_is_refused(self):
        other = Doc(name='Default', business_doctype='Customer', allowed_tools='[]')
        self.candidates.return_value = [other, self.skill]
        self.context.side_effect = [ValueError('Business identity is missing or ambiguous'), self.context.return_value]
        self.assertEqual(set(bridge.message_tools(MSG)), {'acme.open_orders', 'acme.order_total', 'acme.invoice_pdf'})
        self.context.side_effect = ValueError('Business identity is missing or ambiguous')
        with self.assertRaisesRegex(bridge.Refused, '^Business identity is missing or ambiguous$'):
            bridge.message_tools(MSG)
        self.candidates.return_value = []
        with self.assertRaisesRegex(bridge.Refused, 'No enabled AI skill'):
            bridge.message_tools(MSG)

    def test_the_bridge_asks_for_every_channel_skill_and_a_sender_without_a_business(self):
        bridge.message_tools(MSG)
        self.assertEqual(self.candidates.call_args.kwargs, {'without_business': True})
        self.assertEqual(self.context.call_args.kwargs, {'automation': False, 'user_without_business': True})

    def test_a_context_without_a_business_or_linked_user_offers_no_tools(self):
        user, _, scope = self.context.return_value
        self.context.return_value = (user, (), dict(scope, business=[]))
        self.contact_user.return_value = None
        with self.assertRaisesRegex(bridge.Refused, '^Business identity is missing or ambiguous$'):
            bridge.message_tools(MSG)

    def test_run_rechecks_approval_and_code_hash_and_passes_the_deadline(self):
        entry = bridge.message_tools(MSG)['acme.open_orders']
        self.assertEqual(bridge.run(entry, {'limit': 2}, 99.0)['limit'], 2)
        self.manifests['acme.open_orders'] = dict(self.manifests['acme.open_orders'], code_hash=open_orders_changed.code_hash)
        with self.assertRaisesRegex(bridge.Refused, '^Tool code changed after approval$'):
            bridge.run(entry, {}, 99.0)
        self.approved.discard('acme.open_orders')
        with self.assertRaisesRegex(bridge.Refused, '^Capability is not approved$'):
            bridge.run(entry, {}, 99.0)

    def test_the_tool_gets_the_context_with_the_call_deadline(self):
        seen = {}
        entry = bridge.message_tools(MSG)['acme.open_orders']
        with patch.object(type(open_orders), '__call__', lambda tool, arguments, ctx: seen.setdefault('ctx', ctx)):
            bridge.run(entry, {}, 42.0)
        self.assertEqual((seen['ctx'].deadline, seen['ctx'].user), (42.0, 'sam@example.com'))

    def test_scope_rechecks_keep_the_automation_switch_of_the_scope(self):
        from relay_core.ai.tools import Reader
        user, business, scope = self.context.return_value
        for given, expected in ((dict(scope, message=MSG, automation=False), False), (dict(scope, message=MSG), True)):
            self.context.return_value = (user, business, given)
            Reader(self.skill, user, business, given).check_scope()
            self.assertEqual(self.context.call_args.kwargs, {'automation': expected})


class RunAsUserTests(AppToolCase):
    """App tools run as the User the relay_contact_user hook maps the verified sender to, when there is one."""

    def record(self, error=None):
        seen = []

        def run(tool, arguments, ctx):
            seen.append((frappe.session.user, ctx.tool_user, ctx.channel))
            if error:
                raise error
            return {'ok': 1}
        self.enterContext(patch.object(type(open_orders), '__call__', run))
        return seen

    def test_a_tool_runs_as_the_linked_user_and_the_session_user_comes_back(self):
        seen = self.record()
        result = self.call('app_tool_call', {'message': MSG, 'tool': 'acme.open_orders'})
        self.assertFalse(result['isError'], result)
        self.assertEqual(seen, [('sam@example.com', 'sam@example.com', 'WhatsApp')])
        self.assertEqual(frappe.session.user, 'agent@example.com')
        self.contact_user.assert_called_with(CON, 'WhatsApp', ENDPOINT)

    def test_a_linked_user_without_a_business_is_offered_and_runs_the_tools(self):
        user, _, scope = self.context.return_value
        self.context.return_value = (user, (), dict(scope, business=[]))
        seen = self.record()
        listed = self.call('app_tools_list', {'message': MSG})
        self.assertFalse(listed['isError'], listed)
        self.assertIn('acme.open_orders', json.dumps(listed))
        result = self.call('app_tool_call', {'message': MSG, 'tool': 'acme.open_orders'})
        self.assertFalse(result['isError'], result)
        self.assertEqual(seen, [('sam@example.com', 'sam@example.com', 'WhatsApp')])

    def test_a_sender_without_a_business_or_linked_user_is_refused(self):
        self.context.side_effect = ValueError('Business identity is missing or ambiguous')
        result = self.call('app_tool_call', {'message': MSG, 'tool': 'acme.open_orders'})
        self.assertTrue(result['isError'])
        self.assertIn('Business identity is missing or ambiguous', json.dumps(result))

    def test_code_mode_runs_each_tool_as_the_linked_user(self):
        seen = self.record()
        result = self.call('app_tools_run_code', {'message': MSG, 'code': 'result = [tools.open_orders(), tools.open_orders()]'})
        self.assertFalse(result['isError'], result)
        self.assertEqual([user for user, _, _ in seen], ['sam@example.com'] * 2)
        self.assertEqual(frappe.session.user, 'agent@example.com')

    def test_the_session_user_comes_back_after_a_tool_error(self):
        seen = self.record(RuntimeError('tool failed'))
        result = self.call('app_tool_call', {'message': MSG, 'tool': 'acme.open_orders'})
        self.assertEqual(result['content'][0]['text'], UNAVAILABLE)
        self.assertEqual(seen[0][0], 'sam@example.com')
        self.assertEqual(frappe.session.user, 'agent@example.com')

    def test_without_a_resolved_user_tools_are_offered_and_run_as_before(self):
        seen = self.record()
        self.contact_user.return_value = None
        result = self.call('app_tools_list', {'message': MSG})
        self.assertEqual({row['key'] for row in result['structuredContent']['items']},
                         {'acme.open_orders', 'acme.order_total', 'acme.invoice_pdf'})
        for name, arguments in (('app_tool_call', {'tool': 'acme.open_orders'}),
                                ('app_tools_run_code', {'code': 'result = tools.open_orders()'})):
            with self.subTest(tool=name):
                self.assertFalse(self.call(name, {'message': MSG, **arguments})['isError'])
        self.assertEqual(seen, [('agent@example.com', None, 'WhatsApp')] * 2)
        frappe.set_user.assert_not_called()

    def test_a_user_disabled_after_listing_is_refused_before_the_tool_runs(self):
        seen = self.record()
        entry = bridge.message_tools(MSG)['acme.open_orders']
        self.enabled['sam@example.com'] = 0
        with self.assertRaisesRegex(bridge.Refused, f'^{DISABLED_USER}$'):
            bridge.run(entry, {}, 99.0)
        self.assertEqual((seen, frappe.session.user), ([], 'agent@example.com'))


class RunValueTests(unittest.TestCase):
    """A tool that declares keyword-only `user` or `channel` gets them from the trusted context, never from the model."""

    def test_declared_run_values_are_passed_and_left_out_of_the_schema(self):
        @relay_tool(audience='customer', label='Balance')
        def balance(limit: int = 1, *, ctx: ToolContext, user: str | None = None, channel: str | None = None) -> dict:
            """The sender's balance."""
            return {'user': user, 'channel': channel}

        self.assertEqual(set(balance.parameters['properties']), {'limit'})
        context = ToolContext(run=None, skill=None, user='run@example.com', business=('Customer', 'C-1'), scope={},
                              channel='Telegram', tool_user='sam@example.com')
        self.assertEqual(balance({}, context), {'user': 'sam@example.com', 'channel': 'Telegram'})
        self.assertEqual(balance({}, ToolContext(run=None, skill=None, user='run@example.com',
                                                 business=('Customer', 'C-1'), scope={})), {'user': None, 'channel': None})
        with self.assertRaises(ValueError):
            balance({'user': 'Administrator'}, context)

    def test_a_tool_without_run_values_gets_only_its_arguments(self):
        seen = {}

        @relay_tool(audience='customer', label='Orders')
        def orders(user: str = '', *, ctx: ToolContext) -> dict:
            """Orders of a named user."""
            seen['user'] = user
            return {}

        self.assertEqual(set(orders.parameters['properties']), {'user'})
        orders({'user': 'typed'}, ToolContext(run=None, skill=None, user='run@example.com', business=('Customer', 'C-1'),
                                              scope={}, tool_user='sam@example.com'))
        self.assertEqual(seen, {'user': 'typed'})


class ContactUserTests(unittest.TestCase):
    """Relay Core never decides the user: only an app's relay_contact_user hook does."""

    def resolve(self, hooks, enabled):
        from relay_core import identity
        functions = {path: Mock(return_value=user) for path, user in hooks}
        with patch.object(frappe, 'get_hooks', return_value=list(functions), create=True), \
                patch.object(frappe, 'get_attr', side_effect=functions.get, create=True), \
                patch.object(frappe, 'db', Mock(get_value=lambda doctype, name, field: enabled.get(name)), create=True):
            return identity.contact_user(CON, 'Telegram', ENDPOINT), functions

    def test_without_a_hook_there_is_no_user(self):
        self.assertEqual(self.resolve([], {})[0], None)

    def test_the_first_enabled_user_of_the_hooks_wins(self):
        user, functions = self.resolve([('a.none', None), ('b.user', 'sam@example.com'), ('c.user', 'ram@example.com')],
                                       {'sam@example.com': 1, 'ram@example.com': 1})
        self.assertEqual(user, 'sam@example.com')
        functions['b.user'].assert_called_once_with(contact=CON, channel='Telegram', endpoint=ENDPOINT)
        functions['c.user'].assert_not_called()

    def test_disabled_and_administrator_users_are_never_returned(self):
        for answer in ('sam@example.com', 'Administrator', 'Guest'):
            with self.subTest(answer=answer):
                self.assertEqual(self.resolve([('a.user', answer)], {'sam@example.com': 0, 'Administrator': 1,
                                                                     'Guest': 1})[0], None)

    def test_the_brief_shows_the_user_of_a_verified_incoming_sender_only(self):
        from relay_core import identity
        source = types.SimpleNamespace(channel='RELAY-CH-0000000001', direction='Incoming', relay_contact=CON)
        documents = {'Relay Message': source, 'Relay Channel': types.SimpleNamespace(channel='WhatsApp')}
        with patch.object(frappe, 'get_doc', side_effect=lambda doctype, name: documents[doctype], create=True), \
                patch.object(frappe, 'db', Mock(get_value=Mock(return_value='Sam Kumar')), create=True), \
                patch.object(identity, 'contact_user', return_value='sam@example.com') as resolve, \
                patch.object(identity, 'authenticated_sender',
                             return_value={'provider': 'WhatsApp', 'endpoint': ENDPOINT}) as verify:
            self.assertEqual(identity.sender_user(MSG), {'channel': 'WhatsApp', 'linked_user': {
                'name': 'sam@example.com', 'full_name': 'Sam Kumar'}})
            resolve.assert_called_once_with(CON, 'WhatsApp', ENDPOINT)
            verify.side_effect = ValueError('Endpoint verification is missing or revoked')
            self.assertEqual(identity.sender_user(MSG), {'channel': 'WhatsApp', 'linked_user': None})
            source.direction = 'Outgoing'
            self.assertEqual(identity.sender_user(MSG)['linked_user'], None)
            self.assertEqual(resolve.call_count, 1)


class McpToolTests(AppToolCase):
    def test_the_three_tools_are_read_tools_with_message_ids(self):
        for name in ('app_tools_list', 'app_tool_call', 'app_tools_run_code'):
            entry = registry.find(name)
            self.assertEqual(entry.safety, READ)
            self.assertEqual(entry.schema['properties']['message']['pattern'], '^RELAY-MSG-[0-9]{10}$')

    def test_list_returns_the_model_contract_of_each_tool(self):
        result = self.call('app_tools_list', {'message': MSG})
        self.assertFalse(result['isError'])
        items = {row['key']: row for row in result['structuredContent']['items']}
        self.assertEqual(set(items), {'acme.open_orders', 'acme.order_total', 'acme.invoice_pdf'})
        self.assertEqual(items['acme.open_orders']['name'], 'open_orders')
        self.assertEqual(items['acme.open_orders']['parameters'], open_orders.parameters)

    def test_call_returns_the_result_and_logs_hashes_only(self):
        result = self.call('app_tool_call', {'message': MSG, 'tool': 'acme.open_orders', 'args': {'status': 'Delivered'}})
        self.assertFalse(result['isError'])
        self.assertEqual(result['structuredContent']['result']['status'], 'Delivered')
        log = self.logs[-1]
        self.assertEqual((log['subject'], log['status'], log['reference_name'], log['user']),
                         ('MCP app_tool_call', 'Success', CON, 'agent@example.com'))
        content = json.loads(log['content'])
        self.assertEqual((content['app_tool'], content['message'], content['client']), ('acme.open_orders', MSG, 'agent'))
        self.assertEqual(content['calls'][0]['status'], 'ok')
        self.assertNotIn('Delivered', log['content'])
        frappe.db.commit.assert_not_called()

    def test_unapproved_changed_and_unoffered_tools_are_refused_and_logged(self):
        cases = [('acme.propose_order', 'This tool is not offered for this message; call app_tools_list'),
                 ('acme.unknown', 'This tool is not offered for this message; call app_tools_list')]
        for key, message in cases:
            with self.subTest(key=key):
                result = self.call('app_tool_call', {'message': MSG, 'tool': key})
                self.assertEqual((result['isError'], result['content'][0]['text']), (True, message))
        offered = bridge.message_tools(MSG)
        with patch.object(app_tools, 'offered', return_value=offered):
            self.manifests['acme.open_orders'] = dict(self.manifests['acme.open_orders'],
                                                      code_hash=open_orders_changed.code_hash)
            result = self.call('app_tool_call', {'message': MSG, 'tool': 'acme.open_orders'})
            self.assertEqual(result['content'][0]['text'], 'Tool code changed after approval')
            self.approved.discard('acme.open_orders')
            result = self.call('app_tool_call', {'message': MSG, 'tool': 'acme.open_orders'})
            self.assertEqual(result['content'][0]['text'], 'Capability is not approved')
        self.assertEqual([log['status'] for log in self.logs], ['Failed'] * 4)
        self.assertEqual(frappe.db.rollback.call_count, frappe.db.commit.call_count)

    def test_no_chat_access_is_refused_before_any_tool_or_log(self):
        self.permitted.side_effect = frappe.PermissionError('No permission for Relay Message')
        for name, arguments in (('app_tools_list', {}), ('app_tool_call', {'tool': 'acme.open_orders'}),
                                ('app_tools_run_code', {'code': 'result = tools.open_orders()'})):
            with self.subTest(tool=name):
                result = self.call(name, {'message': MSG, **arguments})
                self.assertTrue(result['isError'])
                self.assertTrue(result['content'][0]['text'].startswith('Not permitted'))
        self.permitted.side_effect = None
        self.readable.side_effect = frappe.PermissionError('Not your chat')
        self.assertTrue(self.call('app_tool_call', {'message': MSG, 'tool': 'acme.open_orders'})['isError'])
        self.context.assert_not_called()
        self.assertEqual(self.logs, [])

    def test_bad_arguments_and_tool_failures_give_safe_messages(self):
        result = self.call('app_tool_call', {'message': MSG, 'tool': 'acme.open_orders', 'args': {'limit': 'five'}})
        self.assertEqual(result['content'][0]['text'], 'arguments.limit must be integer')
        result = self.call('app_tool_call', {'message': MSG, 'tool': 'acme.order_total'})
        self.assertEqual(result['content'][0]['text'], UNAVAILABLE)
        self.assertNotIn('password', json.dumps(result) + json.dumps(self.logs))
        frappe.log_error.assert_called_once_with(title='Relay AI tool acme.order_total failed', defer_insert=True)

    def test_a_large_result_is_refused(self):
        with patch.object(app_tools, 'RESULT_CHARS', 20):
            result = self.call('app_tool_call', {'message': MSG, 'tool': 'acme.open_orders'})
        self.assertIn('more than 20 characters', result['content'][0]['text'])


class CodeModeTests(AppToolCase):
    def test_a_script_calls_the_offered_tools_by_name(self):
        code = 'open = tools.open_orders(status="Open", limit=2)\nresult = {"limit": open["limit"], "business": open["business"]}'
        result = self.call('app_tools_run_code', {'message': MSG, 'code': code})
        self.assertFalse(result['isError'], result)
        self.assertEqual(result['structuredContent'], {'result': {'limit': 2, 'business': ['Customer', 'Acme Textiles']},
                                                       'tool_calls': 1})
        content = json.loads(self.logs[-1]['content'])
        self.assertEqual((self.logs[-1]['subject'], content['code_chars'], len(content['calls'])),
                         ('MCP app_tools_run_code', len(code), 1))
        self.assertEqual(len(content['code_sha256']), 64)
        self.assertNotIn('status="Open"', self.logs[-1]['content'])

    def test_forbidden_code_limits_and_tool_errors_are_refused(self):
        cases = {'import os': 'Code failed: ImportError',
                 'result = frappe.db.sql("select 1")': "name 'frappe' is not defined",
                 'result = tools.open_orders.__globals__': 'Code is not allowed',
                 'result = tools.propose_order()': 'Code failed: TypeError',
                 'result = tools.order_total()': UNAVAILABLE,
                 'result = [tools.open_orders() for index in range(11)]': 'Code made more than 10 tool calls'}
        for code, message in cases.items():
            with self.subTest(code=code):
                result = self.call('app_tools_run_code', {'message': MSG, 'code': code})
                self.assertTrue(result['isError'])
                self.assertIn(message, result['content'][0]['text'])
        with patch.object(app_tools, 'CODE_SECONDS', 0.1), patch.object(sandbox, 'MAX_STEPS', 10**9):
            result = self.call('app_tools_run_code', {'message': MSG, 'code': 'while True:\n    pass'})
        self.assertEqual(result['content'][0]['text'], 'Code ran out of time')
        self.assertEqual({log['status'] for log in self.logs}, {'Failed'})

    def test_code_size_is_capped_by_the_schema(self):
        result = self.call('app_tools_run_code', {'message': MSG, 'code': 'x' * (app_tools.CODE_CHARS + 1)})
        self.assertIn('at most 4000 characters', result['content'][0]['text'])


class SendFileTests(AppToolCase):
    def setUp(self):
        super().setUp()
        self.send = self.enterContext(patch('relay_core.mcp_tools.send.chat_send_file', return_value={'name': 'ACT-1'}))
        self.file = Mock(file_name='inv-1.pdf', get_content=Mock(return_value=b'%PDF-1'))
        documents = frappe.get_doc.side_effect
        frappe.get_doc.side_effect = lambda doctype, name=None: self.file if doctype == 'File' else documents(doctype, name)

    def send_file(self, message=MSG, file='/private/files/inv-1.pdf'):
        return registry.TOOLS['app_tool_send_file'].handler(message=message, file=file, request_key='send-key-0001')

    def test_a_file_an_app_tool_returned_goes_to_that_chat(self):
        self.assertFalse(self.call('app_tool_call', {'message': MSG, 'tool': 'acme.invoice_pdf'})['isError'])
        self.assertEqual(self.send_file(), {'name': 'ACT-1'})
        self.assertEqual(self.send.call_args.args, ('inv-1.pdf', 'JVBERi0x', 'document', 'send-key-0001'))
        self.assertEqual(self.send.call_args.kwargs, {'message': MSG, 'caption': None})
        self.assertEqual({expiry for _, expiry in self.cache.values()}, {app_tools.FILE_MINUTES * 60})
        entry = registry.find('app_tool_send_file')
        self.assertEqual((entry.safety, entry.chat), (registry.SEND, True))

    def test_files_from_code_mode_are_kept_too(self):
        self.call('app_tools_run_code', {'message': MSG, 'code': 'result = tools.invoice_pdf()["invoice"]'})
        self.assertEqual(self.send_file(), {'name': 'ACT-1'})

    def test_other_files_messages_and_expired_files_are_refused(self):
        self.call('app_tool_call', {'message': MSG, 'tool': 'acme.invoice_pdf'})
        for message, file in ((MSG, '/private/files/other.pdf'), (MSG, '/private/files/missing.pdf'),
                              ('RELAY-MSG-0000000009', '/private/files/inv-1.pdf')):
            with self.subTest(message=message, file=file), self.assertRaisesRegex(registry.ToolError, 'Send only a file_url'):
                self.send_file(message, file)
        self.cache.clear()
        with self.assertRaisesRegex(registry.ToolError, 'Send only a file_url'):
            self.send_file()
        self.send.assert_not_called()

    def test_only_file_url_keys_of_attached_or_new_files_are_kept(self):
        app_tools.remember_files(MSG, {'echo': '/private/files/secret.pdf', 'rows': [
            {'file_url': '/private/files/secret.pdf'}, {'file_url': '/private/files/new.pdf'}, {'file_url': 42}]}, CALL_START)
        kept = {value for value, _ in self.cache.values()}
        self.assertEqual(kept, {'FILE-3'})
        with self.assertRaisesRegex(registry.ToolError, 'Send only a file_url'):
            self.send_file(file='/private/files/secret.pdf')
        self.assertEqual(self.send_file(file='/private/files/new.pdf'), {'name': 'ACT-1'})

    def test_no_chat_access_is_refused_before_the_file_is_read(self):
        self.call('app_tool_call', {'message': MSG, 'tool': 'acme.invoice_pdf'})
        self.permitted.side_effect = frappe.PermissionError('No permission for Relay Message')
        with self.assertRaises(frappe.PermissionError):
            self.send_file()
        self.file.get_content.assert_not_called()
        self.send.assert_not_called()

    def test_only_file_urls_are_accepted(self):
        result = registry.call('app_tool_send_file', {'message': MSG, 'file': 'FILE-1', 'request_key': 'send-key-0001'})
        self.assertTrue(result['content'][0]['text'].startswith('arguments.file has an invalid format'))
