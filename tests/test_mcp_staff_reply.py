"""chat_send_staff_file and chat_send_update_template: only files of the chat's Reply with AI notes, by window state."""
import base64
import unittest
from unittest.mock import Mock, patch

import frappe
from frappe import _dict
import relay_core.mcp_tools  # noqa: F401  Registers every tool.
from relay_core.mcp_tools import registry, staff_reply
from relay_core.mcp_tools.registry import ToolError

MESSAGE, KEY, FILE = 'RELAY-MSG-0000000003', 'genie-RELAY-MSG-0000000003-note-1', 'f0000001'
SOURCE = _dict(name=MESSAGE, relay_contact='RELAY-CON-0000000001', direction='Incoming', sender_endpoint='919876543210')
CHANNEL = _dict(name='RELAY-CH-1', channel='WhatsApp')
PDF = b'%PDF-1.4 cd note'
UPDATE = {'name': 'meera_util_ticket_update_pdf_v1', 'language': 'en', 'status': 'APPROVED', 'components': [
    {'type': 'HEADER', 'format': 'DOCUMENT'},
    {'type': 'BODY', 'text': 'Hello {{1}}, an update on your ticket: {{2}}'},
    {'type': 'FOOTER', 'text': 'Team Essdee'}]}


def document(file_name='cd.pdf', raw=PDF):
    return Mock(file_name=file_name, get_content=Mock(return_value=raw))


class StaffFileTests(unittest.TestCase):
    def setUp(self):
        self.found = self.enterContext(patch('relay_core.ai_reply.instruction_file', return_value=document()))
        self.window = self.enterContext(patch('relay_core.ai_reply.is_window_open', return_value=True))
        self.send = self.enterContext(patch('relay_core.mcp_tools.send.chat_send_file', return_value={'status': 'Queued'}))

    def test_a_note_file_goes_as_a_document_while_the_window_is_open(self):
        self.assertEqual(staff_reply.chat_send_staff_file(MESSAGE, FILE, KEY, caption='Your CD note'), {'status': 'Queued'})
        self.found.assert_called_once_with(MESSAGE, FILE)
        self.send.assert_called_once_with('cd.pdf', base64.b64encode(PDF).decode(), 'document', KEY, message=MESSAGE,
                                          caption='Your CD note')

    def test_a_picture_goes_as_an_image(self):
        self.found.return_value = document('stock.jpg', b'\xff\xd8jpeg')
        staff_reply.chat_send_staff_file(MESSAGE, FILE, KEY)
        self.assertEqual(self.send.call_args.args[2], 'image')

    def test_a_foreign_file_or_a_closed_window_is_refused_before_sending(self):
        self.found.side_effect = frappe.PermissionError('no')
        with self.assertRaisesRegex(ToolError, 'Reply with AI note of this chat'):
            staff_reply.chat_send_staff_file(MESSAGE, FILE, KEY)
        self.found.side_effect, self.window.return_value = None, False
        with self.assertRaisesRegex(ToolError, 'send chat_send_update_template'):
            staff_reply.chat_send_staff_file(MESSAGE, FILE, KEY)
        self.send.assert_not_called()


class UpdateTemplateTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('relay_core.messaging.readable_source', return_value=(SOURCE, CHANNEL, {})))
        self.window = self.enterContext(patch('relay_core.ai_reply.is_window_open', return_value=False))
        self.found = self.enterContext(patch('relay_core.ai_reply.instruction_file', return_value=document()))
        self.settings = self.enterContext(patch('relay_core.ai_reply.update_template',
                                                side_effect=lambda kind: (f'meera_util_ticket_update_{kind}_v1', 'en')))
        self.definition = self.enterContext(patch('relay_core.whatsapp_templates.definition', return_value=UPDATE))
        self.upload = self.enterContext(patch('relay_core.document_sends.upload', return_value='5550001'))
        self.enterContext(patch('relay_core.file_limits.get_media_max_bytes', return_value=5 * 1024 * 1024))
        self.keep = self.enterContext(patch('relay_core.document_sends.keep_copy'))
        self.send = self.enterContext(patch('relay_core.ticket_responses.send_template',
                                            return_value={'status': 'Submitted', 'message': 'RELAY-MSG-0000000009'}))

    def test_the_document_template_carries_the_file_in_its_header_and_the_text_in_its_last_body_variable(self):
        result = staff_reply.chat_send_update_template(MESSAGE, 'Your CD note is attached. Any new orders?', KEY,
                                                       file=FILE, params=['Ravi'])
        self.settings.assert_called_once_with('document')
        self.upload.assert_called_once_with(CHANNEL, 'cd.pdf', PDF, 'document', 'application/pdf')
        source, channel, data, key = self.send.call_args.args
        self.assertEqual((source, channel, key), (SOURCE, CHANNEL, KEY))
        self.assertEqual(data, {'name': 'meera_util_ticket_update_document_v1', 'language': 'en', 'components': [
            {'type': 'header', 'parameters': [{'type': 'document', 'document': {'id': '5550001', 'filename': 'cd.pdf'}}]},
            {'type': 'body', 'parameters': [{'type': 'text', 'text': 'Ravi'},
                                            {'type': 'text', 'text': 'Your CD note is attached. Any new orders?'}]}]})
        self.keep.assert_called_once_with(self.send.return_value, 'cd.pdf', PDF)
        self.assertEqual(result['template'], 'meera_util_ticket_update_document_v1')

    def test_without_a_file_the_text_template_is_used(self):
        self.definition.return_value = {'name': 'meera_util_ticket_update_text_v1', 'components': [
            {'type': 'BODY', 'text': 'Update: {{1}}'}]}
        staff_reply.chat_send_update_template(MESSAGE, 'Your ticket is closed.', KEY)
        self.settings.assert_called_once_with('text')
        self.upload.assert_not_called()
        self.assertEqual(self.send.call_args.args[2]['components'],
                         [{'type': 'body', 'parameters': [{'type': 'text', 'text': 'Your ticket is closed.'}]}])

    def test_an_open_window_a_missing_setting_or_a_mismatched_template_is_refused(self):
        self.window.return_value = True
        with self.assertRaisesRegex(ToolError, 'window is open'):
            staff_reply.chat_send_update_template(MESSAGE, 'Hi', KEY, file=FILE)
        self.window.return_value = False
        self.settings.side_effect = lambda kind: ('', 'en')
        with self.assertRaisesRegex(ToolError, 'No document header update template is set in Relay Settings'):
            staff_reply.chat_send_update_template(MESSAGE, 'Hi', KEY, file=FILE)
        self.settings.side_effect = lambda kind: ('meera_util_ticket_update_v1', 'en')
        with self.assertRaisesRegex(ToolError, 'must have a text and a body variable'):
            staff_reply.chat_send_update_template(MESSAGE, 'Hi', KEY)
        self.definition.return_value = None
        with self.assertRaisesRegex(ToolError, 'is not on this WhatsApp number'):
            staff_reply.chat_send_update_template(MESSAGE, 'Hi', KEY)
        self.send.assert_not_called()

    def test_a_missing_variable_and_a_foreign_file_are_refused(self):
        with self.assertRaisesRegex(ToolError, 'Missing Body value 1'):
            staff_reply.chat_send_update_template(MESSAGE, 'Hi', KEY, file=FILE)
        self.found.side_effect = frappe.PermissionError('no')
        with self.assertRaisesRegex(ToolError, 'Reply with AI note of this chat'):
            staff_reply.chat_send_update_template(MESSAGE, 'Hi', KEY, file=FILE)
        self.send.assert_not_called()

    def test_a_file_no_header_accepts_is_refused(self):
        self.found.return_value = document('stock.xyz')
        with self.assertRaisesRegex(ToolError, 'cannot go in a WhatsApp template header'):
            staff_reply.chat_send_update_template(MESSAGE, 'Hi', KEY, file=FILE)

    def test_both_tools_are_chat_sends(self):
        for name in ('chat_send_staff_file', 'chat_send_update_template'):
            entry = registry.TOOLS[name]
            self.assertTrue(entry.chat)
            self.assertEqual(entry.safety, registry.SEND)
            self.assertIn('after_message', entry.schema['properties'])


if __name__ == '__main__':
    unittest.main()
