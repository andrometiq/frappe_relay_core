"""Reply with AI over HTTP on a real site: upload and request shapes, the flagged note, the denials and the AI's view.

Run with RELAY_AUTOMATION_TEST_SITES=<sites path> (and RELAY_TEST_SITE), like test_mcp_http. The site keeps the real
permission rules; only the agent skill lookup and the reply window are fixed, since the site has no conversation agent."""
import base64
import secrets
import unittest
from unittest.mock import patch

from frappe import _dict
from test_mcp_http import SITES, MCPSite

API = '/api/method/relay_core.'


@unittest.skipUnless(SITES, 'needs RELAY_AUTOMATION_TEST_SITES and a test site')
class AIReplyHTTPTests(MCPSite):
    @classmethod
    def add_users(cls, frappe):
        from channel_site_fixtures import user
        cls.operator = user('relay-ai-reply-staff@example.invalid', manager=True)
        cls.reader = cls.plain_user(frappe, 'relay-ai-reply-reader@example.invalid')
        frappe.get_doc('User', cls.reader).add_roles('Relay Read Only')
        cls.outsider = cls.plain_user(frappe, 'relay-ai-reply-outsider@example.invalid')
        for actor in (cls.operator, cls.reader, cls.outsider):
            cls.add_token(frappe, actor)
        rows = frappe.get_all('Relay Message', filters={'direction': 'Incoming', 'channel': ['in', frappe.get_all(
            'Relay Channel', filters={'channel': 'WhatsApp', 'enabled': 1}, pluck='name')]},
            fields=['name', 'relay_contact'], order_by='name desc', limit_page_length=50)
        chat = next((row for row in rows if frappe.has_permission('Relay Contact', 'read', doc=row.relay_contact,
                                                                  user=cls.operator)), None)
        if not chat:
            raise unittest.SkipTest('the site has no WhatsApp chat the staff user can read')
        cls.chat, cls.message = chat.relay_contact, chat.name
        cls.other_message = next((row.name for row in rows if row.relay_contact != cls.chat), None)
        cls.tickets = []
        cls.ai_was = frappe.db.get_single_value('Relay Settings', 'enable_ai_features')
        cls.limit_was = frappe.db.get_single_value('Relay Settings', 'automation_test_contacts')
        frappe.db.set_single_value('Relay Settings', {'enable_ai_features': 1, 'automation_test_contacts': ''})
        skill = _dict(name='Agent skill', ai_model='Agent Model')
        cls.patches = [patch('relay_core.ai.hand_over.live_agent_skill', return_value=skill),
                       patch('relay_core.ai_reply.is_window_open', return_value=True)]
        for item in cls.patches:
            item.start()

    @classmethod
    def tearDownClass(cls):
        import frappe
        frappe.set_user('Administrator')
        for name in cls.tickets:
            frappe.db.delete('Comment', {'reference_doctype': 'Relay Ticket', 'reference_name': name})
            frappe.delete_doc('Relay Ticket', name, ignore_permissions=True, force=True)
        for name in frappe.get_all('Relay Internal Comment', filters={'owner': cls.operator}, pluck='name'):
            for file in frappe.get_all('File', filters={'attached_to_doctype': 'Relay Internal Comment',
                                                        'attached_to_name': name}, pluck='name'):
                frappe.delete_doc('File', file, ignore_permissions=True, force=True)
            frappe.delete_doc('Relay Internal Comment', name, ignore_permissions=True, force=True)
        for file in frappe.get_all('File', filters={'owner': cls.operator, 'attached_to_doctype': 'Relay Contact',
                                                    'attached_to_name': cls.chat}, pluck='name'):
            frappe.delete_doc('File', file, ignore_permissions=True, force=True)
        frappe.db.set_single_value('Relay Settings', {'enable_ai_features': cls.ai_was,
                                                      'automation_test_contacts': cls.limit_was})
        frappe.db.commit()
        for item in cls.patches:
            item.stop()
        super().tearDownClass()

    def call(self, method, values, actor=None, write=True):
        import requests
        headers = {'Authorization': self.tokens[actor or self.operator]}
        if write:
            return requests.post(self.base + API + method, json=values, headers=headers, timeout=60)
        return requests.get(self.base + API + method, params=values, headers=headers, timeout=60)

    def upload(self, name='resolution.txt', raw=b'Local credit note for the customer'):
        response = self.call('ai_reply.upload', {'contact': self.chat, 'filename': name,
                                                 'content_base64': base64.b64encode(raw).decode()})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['message']

    def request(self, key, files=(), actor=None, **values):
        return self.call('ai_reply.request', {'contact': self.chat, 'body': 'Ticket closed. Share the attached note and ask '
                                              'if they need anything else.', 'request_key': key, 'files': list(files),
                                              **values}, actor)

    def ticket(self, message):
        import frappe
        from relay_core import tickets
        name = tickets.create('Reply with AI test ' + secrets.token_hex(4), [message])['name']
        self.tickets.append(name)
        frappe.db.commit()
        return name

    def test_upload_and_request_save_a_flagged_note_with_its_files_and_queue_one_hand_over(self):
        import frappe
        uploaded = self.upload()
        self.assertEqual({key: uploaded[key] for key in ('filename', 'size', 'content_type')},
                         {'filename': 'resolution.txt', 'size': 34, 'content_type': 'text/plain'})
        key = 'http-ai-reply-' + secrets.token_hex(6)
        frappe.enqueue.reset_mock()
        response = self.request(key, [uploaded['name']])
        self.assertEqual(response.status_code, 200, response.text)
        note = response.json()['message']
        self.assertTrue(note['ai_instruction'])
        self.assertEqual([row['file'] for row in note['files']], [uploaded['name']])
        frappe.db.commit()
        self.assertEqual(frappe.db.get_value('Relay Internal Comment', note['name'], 'ai_instruction'), 1)
        self.assertEqual(frappe.db.get_value('File', uploaded['name'], ['attached_to_doctype', 'attached_to_name']),
                         ('Relay Internal Comment', note['name']))
        jobs = [call.kwargs for call in frappe.enqueue.call_args_list if call.args == ('relay_core.ai_reply.deliver',)]
        self.assertEqual([job['job_id'] for job in jobs], ['relay-ai-staff-instruction:' + note['name']])

        repeat = self.request(key, [uploaded['name']])
        self.assertEqual(repeat.status_code, 200, repeat.text)
        self.assertEqual(repeat.json()['message']['name'], note['name'])

        context = self.tool('reply_context', {'contact': self.chat, 'limit': 5})
        self.assertFalse(context['isError'], context)
        context = context['structuredContent']
        found = next(row for row in context['staff_instructions'] if row['comment'] == note['name'])
        self.assertEqual(found['files'][0]['file'], uploaded['name'])

    def test_many_files_go_on_one_note_and_staff_open_them_from_the_notes_panel(self):
        uploaded = [self.upload(f'stock-{index:02d}.txt', f'Stock list {index}'.encode()) for index in range(12)]
        response = self.request('http-ai-reply-' + secrets.token_hex(6), [row['name'] for row in uploaded])
        self.assertEqual(response.status_code, 200, response.text)
        note = response.json()['message']
        self.assertEqual(len(note['files']), 12)

        notes = self.call('collaboration.comments', {'contact': self.chat}, write=False)
        self.assertEqual(notes.status_code, 200, notes.text)
        listed = next(row for row in notes.json()['message']['items'] if row['name'] == note['name'])
        self.assertTrue(listed['ai_instruction'])
        self.assertEqual(sorted(row['file_name'] for row in listed['files']), [f'stock-{index:02d}.txt' for index in range(12)])

        first = next(row for row in listed['files'] if row['file_name'] == 'stock-00.txt')
        opened = self.call('ai_reply.file', {'name': first['file'], 'download': 1}, write=False)
        self.assertEqual(opened.status_code, 200, opened.text)
        self.assertEqual(opened.content, b'Stock list 0')
        self.assertIn('attachment; filename="stock-00.txt"', opened.headers['Content-Disposition'])
        self.assertEqual(opened.headers['Cache-Control'], 'private, no-store')
        denied = self.call('ai_reply.file', {'name': first['file']}, actor=self.outsider, write=False)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertNotIn(b'Stock list', denied.content)

    def test_a_file_that_is_not_on_a_reply_with_ai_note_cannot_be_opened(self):
        loose = self.upload('loose.txt', b'Not sent yet')
        response = self.call('ai_reply.file', {'name': loose['name']}, write=False)
        self.assertEqual(response.status_code, 403, response.text)
        self.assertNotIn(b'Not sent yet', response.content)

    def test_the_reply_window_offers_the_action(self):
        response = self.call('messaging.reply_window', {'message': self.message}, write=False)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()['message']['ai_reply'])

    def test_availability_gives_the_state_and_the_reason_and_refuses_an_outsider(self):
        response = self.call('ai_reply.availability', {'contact': self.chat}, write=False)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['message'], {'available': True, 'reason': '', 'window_open': True})
        reader = self.call('ai_reply.availability', {'contact': self.chat}, actor=self.reader, write=False)
        self.assertEqual(reader.status_code, 200, reader.text)
        self.assertEqual(reader.json()['message'], {'available': False, 'reason': 'Your Relay role can only read',
                                                    'window_open': False})
        denied = self.call('ai_reply.availability', {'contact': self.chat}, actor=self.outsider, write=False)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertNotIn('available', denied.text)

    def test_a_request_from_a_ticket_comments_on_the_ticket_once_and_names_it_in_the_hand_over(self):
        import frappe
        ticket = self.ticket(self.message)
        key = 'http-ai-reply-' + secrets.token_hex(6)
        frappe.enqueue.reset_mock()
        response = self.request(key, ticket=ticket)
        self.assertEqual(response.status_code, 200, response.text)
        note = response.json()['message']
        self.assertEqual((note['ticket'], note['ai_instruction']), (ticket, True))
        self.assertEqual(self.request(key, ticket=ticket).status_code, 200)

        comments = self.call('ticket_tags.comments', {'name': ticket}, write=False)
        self.assertEqual(comments.status_code, 200, comments.text)
        asked = [row for row in comments.json()['message'] if row['body'].startswith('Asked the AI to reply')]
        self.assertEqual([row['body'] for row in asked], ['Asked the AI to reply\nTicket closed. Share the attached note '
                                                          'and ask if they need anything else.'])
        jobs = [call.kwargs for call in frappe.enqueue.call_args_list if call.args == ('relay_core.ai_reply.deliver',)]
        self.assertEqual({(job['note'], job['ticket']) for job in jobs}, {(note['name'], ticket)})

    def test_a_ticket_of_another_chat_is_refused(self):
        if not self.other_message:
            self.skipTest('the site has no second WhatsApp chat')
        ticket = self.ticket(self.other_message)
        response = self.request('http-ai-reply-' + secrets.token_hex(6), ticket=ticket)
        self.assertEqual(response.status_code, 403, response.text)
        self.assertIn('another chat', response.text)

    def test_a_read_only_user_and_the_ai_switch_off_are_refused(self):
        response = self.request('http-ai-reply-' + secrets.token_hex(6), actor=self.reader)
        self.assertEqual(response.status_code, 403, response.text)
        import frappe
        frappe.db.set_single_value('Relay Settings', 'enable_ai_features', 0)
        frappe.db.commit()
        try:
            response = self.request('http-ai-reply-' + secrets.token_hex(6))
            self.assertEqual(response.status_code, 403, response.text)
            self.assertIn('AI features are turned off', response.text)
            window = self.call('messaging.reply_window', {'message': self.message}, write=False)
            self.assertFalse(window.json()['message']['ai_reply'])
        finally:
            frappe.db.set_single_value('Relay Settings', 'enable_ai_features', 1)
            frappe.db.commit()

    def test_a_file_of_another_chat_is_not_taken_or_sent(self):
        import frappe
        foreign = frappe.get_doc({'doctype': 'File', 'file_name': 'other.txt', 'is_private': 1, 'content': b'Another chat file',
                                  'attached_to_doctype': 'Relay Message', 'attached_to_name': self.message}).insert(
                                      ignore_permissions=True)
        frappe.db.commit()
        try:
            response = self.request('http-ai-reply-' + secrets.token_hex(6), [foreign.name])
            self.assertEqual(response.status_code, 403, response.text)
            result = self.tool('chat_send_staff_file', {'message': self.message, 'file': foreign.name,
                                                        'request_key': 'http-staff-file-' + secrets.token_hex(4)})
            self.assertTrue(result['isError'])
            self.assertIn('Reply with AI note of this chat', result['content'][0]['text'])
        finally:
            frappe.delete_doc('File', foreign.name, ignore_permissions=True, force=True)
            frappe.db.commit()


if __name__ == '__main__':
    unittest.main()
