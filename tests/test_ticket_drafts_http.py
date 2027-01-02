"""Write it with AI over HTTP on a real site: shapes, denials, and a whole run that ends with a text and sends nothing.

Run with RELAY_AUTOMATION_TEST_SITES=<sites path> (and RELAY_TEST_SITE), like test_mcp_http. The site keeps the real
permission rules; only the agent skill lookup and the answer of the AI are fixed."""
import secrets
import unittest
from unittest.mock import patch

from frappe import _dict
from test_mcp_http import SITES, MCPSite

API = '/api/method/relay_core.ticket_drafts.'
# What a send or a hand-over of the AI would leave behind.
TRACES = ('Relay Message', 'Relay Message Action', 'Relay Internal Comment', 'Comment', 'Relay Automation Run')


@unittest.skipUnless(SITES, 'needs RELAY_AUTOMATION_TEST_SITES and a test site')
class TicketDraftHTTPTests(MCPSite):
    @classmethod
    def add_users(cls, frappe):
        from channel_site_fixtures import user
        from relay_core import tickets
        cls.operator = user('relay-draft-staff@example.invalid', manager=True)
        cls.colleague = user('relay-draft-colleague@example.invalid', manager=True)
        cls.reader = cls.plain_user(frappe, 'relay-draft-reader@example.invalid')
        frappe.get_doc('User', cls.reader).add_roles('Relay Read Only')
        cls.outsider = cls.plain_user(frappe, 'relay-draft-outsider@example.invalid')
        for actor in (cls.operator, cls.colleague, cls.reader, cls.outsider):
            cls.add_token(frappe, actor)
        rows = frappe.get_all('Relay Message', filters={'direction': 'Incoming', 'channel': ['in', frappe.get_all(
            'Relay Channel', filters={'channel': 'WhatsApp', 'enabled': 1}, pluck='name')]},
            fields=['name', 'relay_contact'], order_by='name desc', limit_page_length=50)
        message = next((row.name for row in rows if frappe.has_permission('Relay Contact', 'read', doc=row.relay_contact, user=cls.operator)), None)
        if not message:
            raise unittest.SkipTest('the site has no WhatsApp chat the staff user can read')
        cls.ticket = tickets.create('Draft test ' + secrets.token_hex(4), [message])['name']
        cls.ai_was = frappe.db.get_single_value('Relay Settings', 'enable_ai_features')
        cls.limit_was = frappe.db.get_single_value('Relay Settings', 'automation_test_contacts')
        frappe.db.set_single_value('Relay Settings', {'enable_ai_features': 1, 'automation_test_contacts': ''})
        cls.skill = patch('relay_core.ai.hand_over.live_agent_skill', return_value=_dict(name='Agent skill', ai_model='Agent Model'))
        cls.skill.start()

    @classmethod
    def tearDownClass(cls):
        import frappe
        cls.skill.stop()
        frappe.set_user('Administrator')
        frappe.delete_doc('Relay Ticket', cls.ticket, ignore_permissions=True, force=True)
        frappe.db.set_single_value('Relay Settings', {'enable_ai_features': cls.ai_was, 'automation_test_contacts': cls.limit_was})
        frappe.db.commit()
        super().tearDownClass()

    def call(self, method, actor=None, **values):
        import requests
        headers, values = {'Authorization': self.tokens[actor or self.operator]}, {'name': self.ticket, **values}
        if method == 'read':
            return requests.get(self.base + API + method, params=values, headers=headers, timeout=60)
        return requests.post(self.base + API + method, json=values, headers=headers, timeout=60)

    def good(self, method, actor=None, **values):
        response = self.call(method, actor, **values)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['message']

    def run_job(self, draft, answer, hint=''):
        """The queued job as its worker runs it, with a fixed answer of the AI."""
        import frappe
        from relay_core import ticket_drafts
        frappe.db.commit()
        frappe.set_user(self.operator)
        try:
            with patch('relay_core.ai.adapter.complete_json', return_value=answer) as ask:
                ticket_drafts.write(self.ticket, draft, hint)
            return ask
        finally:
            frappe.set_user('Administrator')

    def traces(self):
        import frappe
        frappe.db.commit()
        return {doctype: frappe.db.count(doctype) for doctype in TRACES}

    def test_a_draft_goes_from_writing_to_ready_and_leaves_no_send_behind(self):
        import frappe
        before, draft = self.traces(), secrets.token_hex(12)
        frappe.enqueue.reset_mock()
        started = self.good('start', draft=draft, hint='say sorry')
        self.assertEqual(set(started), {'id', 'status', 'text', 'error', 'seconds'})
        self.assertEqual((started['id'], started['status'], started['text']), (draft, 'Writing', ''))
        self.assertEqual(self.good('start', draft=draft)['id'], draft)
        jobs = [call for call in frappe.enqueue.call_args_list if call.args == ('relay_core.ticket_drafts.write',)]
        self.assertEqual([job.kwargs['hint'] for job in jobs], ['say sorry'])

        frappe.publish_realtime.reset_mock()
        ask = self.run_job(draft, {'reply': 'Sorry, we are checking it.'}, 'say sorry')
        self.assertIn('say sorry', ask.call_args.args[1])
        frappe.publish_realtime.assert_called_once_with('relay_changed', {'kind': 'ticket_draft', 'ticket': self.ticket}, user=self.operator)
        state = self.good('read')
        self.assertEqual(set(state), {'available', 'reason', 'draft'})
        self.assertEqual((state['available'], state['draft']['status'], state['draft']['text']), (True, 'Ready', 'Sorry, we are checking it.'))
        self.assertIsNone(self.good('read', self.colleague)['draft'], 'a colleague never sees it')
        self.assertEqual(self.traces(), before)

        self.assertEqual(self.good('cancel', draft=draft), {'draft': None})
        self.assertIsNone(self.good('read')['draft'])

    def test_an_answer_that_is_no_text_ends_in_plain_words(self):
        before, draft = self.traces(), secrets.token_hex(12)
        self.good('start', draft=draft)
        self.run_job(draft, {'tool_calls': [{'name': 'chat_send_text'}]})
        state = self.good('read')['draft']
        self.assertEqual((state['status'], state['text']), ('Failed', ''))
        self.assertIn('Nothing was sent', state['error'])
        self.assertEqual(self.traces(), before)
        self.good('cancel', draft=draft)

    def test_an_outsider_and_a_reader_are_refused(self):
        draft = secrets.token_hex(12)
        for method in ('read', 'start', 'cancel'):
            response = self.call(method, self.outsider, **({} if method == 'read' else {'draft': draft}))
            self.assertEqual(response.status_code, 403, response.text)
            self.assertNotIn('available', response.text)
        self.assertEqual(self.call('start', self.reader, draft=draft).status_code, 403)
        state = self.good('read', self.reader)
        self.assertEqual((state['available'], state['reason'], state['draft']), (False, 'You can only read this ticket', None))

    def test_a_wrong_call_is_refused(self):
        self.assertEqual(self.call('start', draft='short').status_code, 417)
        self.assertEqual(self.call('read', name='TKT-nothing').status_code, 417)

    def test_ai_switched_off_refuses_a_draft(self):
        import frappe
        frappe.db.set_single_value('Relay Settings', 'enable_ai_features', 0)
        frappe.db.commit()
        try:
            response = self.call('start', draft=secrets.token_hex(12))
            self.assertEqual(response.status_code, 403, response.text)
            self.assertIn('AI features are turned off', response.text)
            self.assertFalse(self.good('read')['available'])
        finally:
            frappe.db.set_single_value('Relay Settings', 'enable_ai_features', 1)
            frappe.db.commit()


if __name__ == '__main__':
    unittest.main()
