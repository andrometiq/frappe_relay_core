"""App tools over MCP: approved hook tools run for a message's sender with the Relay AI scope, code hash and chat
access checks, size limits, code mode and one hashed log row per request."""
import json
import types
import unittest
from unittest.mock import Mock, patch

import frappe

import relay_core.mcp_tools  # noqa: F401  Registers every tool.
from relay_core.ai.registry import ToolContext, bridge, relay_tool, sandbox
from relay_core.ai.registry.builtin import UNAVAILABLE
from relay_core.mcp_tools import app_tools, registry
from relay_core.mcp_tools.registry import READ
from test_ai_registry import open_orders, open_orders_changed
from test_ai_skills import Doc

MSG, CON = 'RELAY-MSG-0000000002', 'RELAY-CON-0000000001'


@relay_tool(audience='customer', label='Order total', business_doctype='Customer')
def order_total(*, ctx: ToolContext) -> dict:
    """Sum of the sender's own orders."""
    raise RuntimeError('db password leaked')


@relay_tool(audience='customer', label='Propose order', kind='action', business_doctype='Customer')
def propose_order(*, ctx: ToolContext) -> dict:
    """Propose an order."""
    return {}


TOOLS = {'acme_app.tools.open_orders': open_orders, 'acme_app.tools.order_total': order_total,
         'acme_app.tools.propose_order': propose_order}


def manifest(key, tool):
    return dict(kind='tool', audience=tool.audience, business_doctype=tool.business_doctype, code_hash=tool.code_hash,
                path=next(path for path, item in TOOLS.items() if item is tool))


class AppToolCase(unittest.TestCase):
    def setUp(self):
        self.skill = Doc(name='Orders', business_doctype='Customer', allowed_tools=json.dumps(
            [{'capability': key} for key in ('acme.open_orders', 'acme.order_total', 'acme.propose_order')]))
        self.manifests = {'acme.open_orders': manifest('acme.open_orders', open_orders),
                          'acme.order_total': manifest('acme.order_total', order_total),
                          'acme.propose_order': manifest('acme.propose_order', propose_order)}
        self.approved = set(self.manifests)

        def active(key):
            if key not in self.approved:
                raise ValueError('Capability is not approved')
            return self.manifests[key]
        self.enterContext(patch('relay_core.ai.capabilities.active', side_effect=active))
        self.enterContext(patch.object(frappe, 'get_attr', side_effect=lambda path: TOOLS[path], create=True))
        self.context = self.enterContext(patch('relay_core.ai.service.context', return_value=(
            'sam@example.com', ('Customer', 'Acme Textiles'), {'company': 'Acme', 'contact': CON})))
        self.candidates = self.enterContext(patch('relay_core.ai.matching.candidates', return_value=[self.skill]))
        self.enterContext(patch.object(frappe, 'get_doc', side_effect=self.get_doc, create=True))
        self.enterContext(patch.object(frappe, 'db', Mock(), create=True))
        self.enterContext(patch.object(frappe, 'session', types.SimpleNamespace(user='agent@example.com'), create=True))
        self.enterContext(patch.object(frappe, 'log_error', create=True))
        self.enterContext(patch('relay_core.mcp_tools.coordination.client_name', return_value='meera'))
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
        self.assertEqual(set(tools), {'acme.open_orders', 'acme.order_total'})
        entry = tools['acme.open_orders']
        self.assertEqual((entry.context.user, entry.context.business, entry.context.run, entry.context.skill),
                         ('sam@example.com', ('Customer', 'Acme Textiles'), None, self.skill))
        self.assertEqual(self.context.call_args.kwargs, {'automation': False})
        self.approved.discard('acme.open_orders')
        self.assertEqual(set(bridge.message_tools(MSG)), {'acme.order_total'})

    def test_a_skill_without_a_sender_scope_is_skipped_and_none_is_refused(self):
        other = Doc(name='Default', business_doctype='Customer', allowed_tools='[]')
        self.candidates.return_value = [other, self.skill]
        self.context.side_effect = [ValueError('Business identity is missing or ambiguous'), self.context.return_value]
        self.assertEqual(set(bridge.message_tools(MSG)), {'acme.open_orders', 'acme.order_total'})
        self.context.side_effect = ValueError('Business identity is missing or ambiguous')
        with self.assertRaisesRegex(bridge.Refused, '^Business identity is missing or ambiguous$'):
            bridge.message_tools(MSG)
        self.candidates.return_value = []
        with self.assertRaisesRegex(bridge.Refused, 'No enabled AI skill'):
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
        self.assertEqual(set(items), {'acme.open_orders', 'acme.order_total'})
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
        self.assertEqual((content['app_tool'], content['message'], content['client']), ('acme.open_orders', MSG, 'meera'))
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
