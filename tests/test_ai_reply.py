"""Reply with AI: the gates, the flagged note with its files, the one hand-over per note and the staff instructions."""
import contextlib
import json
import time
import unittest
from unittest.mock import Mock, patch

import frappe
from frappe import _dict
from frappe_tools.ai import conversation
from relay_core import ai_reply

CHAT = 'RELAY-CON-0000000001'
NOTE = 'RELAY-NOTE-0000000007'
ANCHOR = _dict(name='RELAY-MSG-0000000003', relay_contact=CHAT, channel='RELAY-CH-1')
AGENT = _dict(name='Agent skill', ai_model='Agent Model')
KEY = 'reply-ai-key-000000001'


def raise_error(message, exc=frappe.ValidationError):
    raise exc(message)


class FakeCache(dict):
    def make_key(self, key):
        return 'site|' + key

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self:
            return None
        self[key] = value
        return True


def fake_frappe():
    fake = Mock()
    fake.PermissionError, fake.ValidationError, fake.DoesNotExistError = (
        frappe.PermissionError, frappe.ValidationError, frappe.DoesNotExistError)
    fake.throw.side_effect = raise_error
    fake.session.user = 'staff@relay.test'
    fake.parse_json.side_effect = json.loads
    fake.cache = FakeCache()
    return fake


class GateTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(ai_reply, 'frappe', fake_frappe()))
        self.enabled = self.enterContext(patch.object(ai_reply.ai_features, 'is_enabled', return_value=True))
        self.allowed = self.enterContext(patch.object(ai_reply.features, 'is_automation_allowed', return_value=True))
        self.writer = self.enterContext(patch.object(ai_reply, 'can_write', return_value=True))
        self.anchor = self.enterContext(patch.object(ai_reply.hand_over, 'newest_customer_message', return_value=ANCHOR))
        self.group = self.enterContext(patch.object(ai_reply.hand_over, 'is_group', return_value=False))
        self.skill = self.enterContext(patch.object(ai_reply.hand_over, 'live_agent_skill', return_value=AGENT))
        self.claim = self.enterContext(patch.object(ai_reply, 'staff_claim', return_value=None))
        self.window = self.enterContext(patch.object(ai_reply, 'is_window_open', return_value=True))
        self.template = self.enterContext(patch.object(ai_reply, 'update_template', return_value=('', 'en')))

    def test_a_chat_with_a_live_agent_and_an_open_window_is_available(self):
        self.assertEqual(ai_reply.blocker(CHAT), '')
        self.assertTrue(ai_reply.is_available(CHAT))
        self.window.assert_called_with(ANCHOR.name)

    def test_each_gate_denies_with_its_reason(self):
        cases = ((self.enabled, False, 'AI features are turned off'), (self.allowed, False, 'test contacts'),
                 (self.writer, False, 'can only read'), (self.anchor, None, 'has not written'),
                 (self.group, True, 'No live AI agent'), (self.skill, None, 'No live AI agent'),
                 (self.claim, {'user': 'asha@relay.test', 'until': 0}, 'asha@relay.test is handling this chat'),
                 (self.window, False, 'no AI update template is set'))
        for mock, value, reason in cases:
            passing, mock.return_value = mock.return_value, value
            with self.subTest(reason):
                self.assertIn(reason, ai_reply.blocker(CHAT))
                self.assertFalse(ai_reply.is_available(CHAT))
            mock.return_value = passing

    def test_a_closed_window_needs_the_text_update_template(self):
        self.window.return_value = False
        self.template.return_value = ('ticket_update_v1', 'en')
        self.assertEqual(ai_reply.blocker(CHAT), '')
        self.template.assert_called_once_with('text')

    def test_a_disabled_channel_hides_the_action_instead_of_failing(self):
        self.window.side_effect = frappe.PermissionError('Conversation channel is disabled')
        self.assertFalse(ai_reply.is_available(CHAT))
        self.assertEqual(ai_reply.reason(CHAT), 'Conversation channel is disabled')


class AvailabilityTests(unittest.TestCase):
    """ai_reply.availability: the ticket panel's Reply with AI button, enabled or disabled with the reason."""
    def setUp(self):
        self.enterContext(patch.object(ai_reply, 'frappe', fake_frappe()))
        self.access = self.enterContext(patch.object(ai_reply, 'require_access'))
        self.reader = self.enterContext(patch.object(ai_reply, 'readable_contact'))
        self.blocker = self.enterContext(patch.object(ai_reply, 'blocker', return_value=''))
        self.enterContext(patch.object(ai_reply.hand_over, 'newest_customer_message', return_value=ANCHOR))
        self.window = self.enterContext(patch.object(ai_reply, 'is_window_open', return_value=False))

    def test_an_open_chat_is_available_with_its_reply_window(self):
        self.assertEqual(ai_reply.availability(CHAT), {'available': True, 'reason': '', 'window_open': False})
        self.reader.assert_called_once_with(CHAT)
        self.window.assert_called_once_with(ANCHOR.name)

    def test_a_blocked_chat_gives_the_reason_and_a_failing_check_its_message(self):
        self.blocker.return_value = 'No live AI agent answers this chat'
        self.assertEqual(ai_reply.availability(CHAT), {'available': False, 'reason': 'No live AI agent answers this chat',
                                                       'window_open': False})
        self.blocker.side_effect = frappe.PermissionError('Conversation channel is disabled')
        self.assertEqual(ai_reply.availability(CHAT)['reason'], 'Conversation channel is disabled')
        self.window.assert_not_called()

    def test_a_user_who_cannot_read_the_chat_is_refused(self):
        self.reader.side_effect = frappe.PermissionError('Not permitted')
        with self.assertRaises(frappe.PermissionError):
            ai_reply.availability(CHAT)
        self.blocker.assert_not_called()


class ClaimTests(unittest.TestCase):
    def claim(self, user, seconds):
        fake = fake_frappe()
        with patch.object(ai_reply, 'frappe', fake), \
                patch('relay_core.mcp_tools.coordination.read_claim',
                      return_value={'user': user, 'until': time.time() + seconds}), \
                patch.object(ai_reply.hand_over, 'is_agent_user', side_effect=lambda name: name == 'agent@relay.test'):
            return ai_reply.staff_claim(CHAT)

    def test_only_an_active_claim_of_a_person_holds_the_chat(self):
        self.assertEqual(self.claim('asha@relay.test', 60)['user'], 'asha@relay.test')
        self.assertIsNone(self.claim('asha@relay.test', -60))
        self.assertIsNone(self.claim('agent@relay.test', 60))


class RequestTests(unittest.TestCase):
    def setUp(self):
        self.frappe = self.enterContext(patch.object(ai_reply, 'frappe', fake_frappe()))
        self.files = {'f0000001': _dict(owner='staff@relay.test', is_private=1, attached_to_doctype='Relay Contact',
                                        attached_to_name=CHAT)}
        self.frappe.db.get_value.side_effect = lambda doctype, name, fields, **kwargs: self.files.get(name)
        self.frappe.get_all.return_value = []
        self.enterContext(patch.object(ai_reply, 'require_access'))
        self.enterContext(patch.object(ai_reply, 'readable_contact'))
        self.blocker = self.enterContext(patch.object(ai_reply, 'blocker', return_value=''))
        self.add = self.enterContext(patch('relay_core.collaboration.add', return_value={'name': NOTE, 'body': 'Ask for orders'}))
        self.enterContext(patch.object(ai_reply.hand_over, 'newest_customer_message',
                                       return_value=_dict(ANCHOR, business_doctype='Customer', business_name='CUST-1')))
        self.enterContext(patch('relay_core.locks.lock', return_value=contextlib.nullcontext()))

    def request(self, files=('f0000001',)):
        return ai_reply.request(CHAT, 'Ask for orders', KEY, json.dumps(list(files)))

    def test_the_note_is_flagged_takes_the_uploaded_files_and_queues_one_hand_over(self):
        result = self.request()
        self.add.assert_called_once_with(CHAT, 'Ask for orders', 'ai-' + KEY, business_doctype='Customer',
                                         business_name='CUST-1')
        self.frappe.db.set_value.assert_any_call('Relay Internal Comment', NOTE, 'ai_instruction', 1, update_modified=False)
        self.frappe.db.set_value.assert_any_call('File', 'f0000001', {'attached_to_doctype': 'Relay Internal Comment',
                                                                     'attached_to_name': NOTE}, update_modified=False)
        self.frappe.db.commit.assert_called_once()
        self.frappe.enqueue.assert_called_once()
        self.assertEqual(self.frappe.enqueue.call_args.kwargs['job_id'], ai_reply.JOB + NOTE)
        self.assertEqual(self.frappe.enqueue.call_args.kwargs['note'], NOTE)
        self.assertIsNone(self.frappe.enqueue.call_args.kwargs['ticket'])
        self.assertTrue(result['ai_instruction'])

    def test_a_request_from_a_ticket_uses_its_business_comments_on_it_once_and_names_it_in_the_hand_over(self):
        ticket = self.enterContext(patch.object(ai_reply, 'ticket_of', return_value=_dict(business_doctype='Customer',
                                                                                          business_name='CUST-9')))
        comment = self.enterContext(patch.object(ai_reply, 'comment_on_ticket'))
        result = ai_reply.request(CHAT, 'Ask for orders', KEY, [], ticket='TKT-00042')
        ticket.assert_called_once_with('TKT-00042', CHAT)
        self.add.assert_called_once_with(CHAT, 'Ask for orders', 'ai-' + KEY, business_doctype='Customer',
                                         business_name='CUST-9')
        comment.assert_called_once_with('TKT-00042', 'Ask for orders', [])
        self.assertEqual(self.frappe.enqueue.call_args.kwargs['ticket'], 'TKT-00042')
        self.assertEqual(result['ticket'], 'TKT-00042')

        self.files[NOTE] = 1  # The note of a repeated request_key is already flagged.
        ai_reply.request(CHAT, 'Ask for orders', KEY, [], ticket='TKT-00042')
        comment.assert_called_once()

    def test_a_ticket_without_a_business_leaves_the_business_of_the_newest_message(self):
        self.enterContext(patch.object(ai_reply, 'ticket_of', return_value=_dict(business_doctype=None, business_name=None)))
        self.enterContext(patch.object(ai_reply, 'comment_on_ticket'))
        ai_reply.request(CHAT, 'Ask for orders', KEY, [], ticket='TKT-00042')
        self.assertEqual(self.add.call_args.kwargs, {'business_doctype': 'Customer', 'business_name': 'CUST-1'})

    def test_a_refused_ticket_saves_no_note(self):
        self.enterContext(patch.object(ai_reply, 'ticket_of', side_effect=frappe.PermissionError('another chat')))
        with self.assertRaises(frappe.PermissionError):
            ai_reply.request(CHAT, 'Ask for orders', KEY, [], ticket='TKT-00042')
        self.add.assert_not_called()
        self.frappe.enqueue.assert_not_called()

    def test_any_number_of_files_moves_onto_the_note(self):
        names = [f'f{index:07d}' for index in range(40)]
        self.files.update({name: self.files['f0000001'] for name in names})
        self.request(files=names)
        moved = [call.args[1] for call in self.frappe.db.set_value.call_args_list if call.args[0] == 'File']
        self.assertEqual(moved, names)

    def test_a_repeated_request_keeps_the_note_and_its_files(self):
        self.files['f0000001'] = _dict(self.files['f0000001'], attached_to_doctype='Relay Internal Comment',
                                       attached_to_name=NOTE)
        ai_reply.request(CHAT, 'Ask for orders', KEY, ['f0000001'], 'Customer', 'CUST-2')
        self.add.assert_called_once_with(CHAT, 'Ask for orders', 'ai-' + KEY, business_doctype='Customer',
                                         business_name='CUST-2')
        self.assertNotIn('File', [call.args[0] for call in self.frappe.db.set_value.call_args_list])

    def test_a_gate_refuses_before_any_note_is_saved(self):
        self.blocker.return_value = 'AI features are turned off'
        with self.assertRaisesRegex(frappe.PermissionError, 'AI features are turned off'):
            self.request()
        self.add.assert_not_called()
        self.frappe.enqueue.assert_not_called()

    def test_a_file_of_another_user_or_chat_is_refused(self):
        for values in ({'owner': 'other@relay.test'}, {'attached_to_name': 'RELAY-CON-0000000002'}, {'is_private': 0}):
            with self.subTest(values):
                self.files['f0000001'] = _dict(self.files['f0000001'], **values)
                with self.assertRaisesRegex(frappe.PermissionError, 'Upload the files again'):
                    self.request()
                self.frappe.db.commit.assert_not_called()

    def test_bad_keys_and_repeated_files_are_refused(self):
        with self.assertRaisesRegex(frappe.ValidationError, 'Invalid request key'):
            ai_reply.request(CHAT, 'Ask', 'short')
        with self.assertRaisesRegex(frappe.ValidationError, 'distinct'):
            self.request(files=['f0000001', 'f0000001'])


class TicketTests(unittest.TestCase):
    def ticket(self, first_contact=CHAT, messages=('RELAY-MSG-0000000003',)):
        fake = fake_frappe()
        doc = Mock(messages=[_dict(message=name) for name in messages])
        fake.get_doc.return_value = doc
        fake.db.get_value.return_value = first_contact
        with patch.object(ai_reply, 'frappe', fake), patch('relay_core.api.validate_reference') as reference:
            return ai_reply.ticket_of('TKT-00042', CHAT), doc, reference

    def test_a_writable_ticket_of_the_chat_is_used(self):
        found, doc, reference = self.ticket()
        self.assertIs(found, doc)
        reference.assert_called_once_with('TKT-00042', 'TKT')
        doc.check_permission.assert_called_once_with('write')

    def test_a_ticket_of_another_chat_or_without_a_chat_is_refused(self):
        for values in ({'first_contact': 'RELAY-CON-0000000002'}, {'messages': ()}):
            with self.subTest(values), self.assertRaisesRegex(frappe.PermissionError, 'another chat'):
                self.ticket(**values)

    def test_the_ticket_comment_shows_the_instruction_and_the_file_names(self):
        with patch('relay_core.ticket_tags.insert_comment') as insert:
            ai_reply.comment_on_ticket('TKT-00042', 'Share the attached PDF', [{'file_name': 'resolution.pdf'},
                                                                              {'file_name': 'list.xlsx'}])
            ai_reply.comment_on_ticket('TKT-00042', 'Ask how it went', [])
        self.assertEqual([call.args for call in insert.call_args_list], [
            ('TKT-00042', 'Asked the AI to reply\nShare the attached PDF\nFiles: resolution.pdf, list.xlsx', []),
            ('TKT-00042', 'Asked the AI to reply\nAsk how it went', [])])


class DeliverTests(unittest.TestCase):
    def setUp(self):
        self.frappe = self.enterContext(patch.object(ai_reply, 'frappe', fake_frappe()))
        self.note = _dict(name=NOTE, relay_contact=CHAT, body='Ticket closed. Share the attached PDF and ask if they need anything else.',
                          owner='staff@relay.test', creation='2026-12-08 10:00:00', deleted=0)
        self.frappe.get_doc.return_value = self.note
        self.frappe.db.get_value.return_value = 'Asha Staff'
        self.enterContext(patch.object(ai_reply.ai_features, 'is_enabled', return_value=True))
        self.enterContext(patch.object(ai_reply.hand_over, 'newest_customer_message', return_value=ANCHOR))
        self.skill = self.enterContext(patch.object(ai_reply.hand_over, 'live_agent_skill', return_value=AGENT))
        self.enterContext(patch.object(ai_reply.hand_over, 'payload', return_value={'message_id': ANCHOR.name, 'chat': CHAT}))
        self.enterContext(patch.object(ai_reply.hand_over, 'is_taken_over', return_value=True))
        self.files = [{'file': 'f0000001', 'file_name': 'resolution.pdf', 'size': 900, 'content_type': 'application/pdf'}]
        self.enterContext(patch.object(ai_reply, 'note_files', return_value={NOTE: self.files}))
        self.send = self.enterContext(patch.object(conversation, 'hand_over'))

    def test_the_note_goes_once_with_the_anchor_payload_and_its_own_delivery_id_even_while_paused(self):
        ai_reply.deliver(NOTE)
        ai_reply.deliver(NOTE)
        self.send.assert_called_once()
        model, route, body = self.send.call_args.args
        self.assertEqual((model, route, body['message_id']), ('Agent Model', 'relay', ANCHOR.name))
        self.assertEqual(self.send.call_args.kwargs['headers'], {'X-Relay-Delivery': NOTE})
        self.assertEqual(body['staff_instruction'], {'comment': NOTE, 'body': self.note.body, 'author': 'staff@relay.test',
                                                     'author_name': 'Asha Staff', 'created': '2026-12-08 10:00:00',
                                                     'files': self.files, 'ticket': None})
        self.frappe.db.set_value.assert_not_called()  # The chat's pause stays as staff left it.

    def test_a_request_from_a_ticket_names_the_ticket(self):
        ai_reply.deliver(NOTE, 'TKT-00042')
        self.assertEqual(self.send.call_args.args[2]['staff_instruction']['ticket'], 'TKT-00042')

    def test_a_chat_without_a_live_agent_or_a_removed_note_is_logged_not_sent(self):
        for change in ({'skill': None}, {'deleted': 1}):
            with self.subTest(change):
                self.frappe.cache.clear()
                self.skill.return_value = change.get('skill', AGENT)
                self.note.deleted = change.get('deleted', 0)
                ai_reply.deliver(NOTE)
                self.send.assert_not_called()
                self.frappe.log_error.assert_called()

    def test_a_refused_hand_over_is_logged(self):
        self.send.side_effect = conversation.HandOverError('refused')
        ai_reply.deliver(NOTE)
        self.assertIn('was not accepted', self.frappe.log_error.call_args.kwargs['message'])


class MemoryTests(unittest.TestCase):
    def test_staff_instructions_are_the_newest_notes_with_their_files(self):
        fake = fake_frappe()
        rows = [_dict(name='RELAY-NOTE-0000000009', body='Push fast-moving stock', owner='a@relay.test', creation='t2'),
                _dict(name=NOTE, body='Share the attached PDF', owner='b@relay.test', creation='t1')]
        files = [_dict(name='f0000001', file_name='resolution.pdf', file_size=900, attached_to_name=NOTE)]
        fake.get_all.side_effect = lambda doctype, **kwargs: rows if doctype == 'Relay Internal Comment' else files
        fake.db.get_value.side_effect = lambda doctype, name, field: name.split('@')[0].upper()
        with patch.object(ai_reply, 'frappe', fake):
            result = ai_reply.staff_instructions(CHAT)
        filters = fake.get_all.call_args_list[0].kwargs
        self.assertEqual(filters['filters'], {'relay_contact': CHAT, 'ai_instruction': 1, 'deleted': 0})
        self.assertEqual((filters['order_by'], filters['limit_page_length']), ('name desc', 10))
        self.assertEqual([row['comment'] for row in result], ['RELAY-NOTE-0000000009', NOTE])
        self.assertEqual(result[0]['files'], [])
        self.assertEqual(result[1]['files'], [{'file': 'f0000001', 'file_name': 'resolution.pdf', 'size': 900,
                                               'content_type': 'application/pdf'}])
        self.assertEqual(result[1]['author_name'], 'B')


class FileTests(unittest.TestCase):
    def find(self, note=None, file=None, chat=CHAT):
        fake = fake_frappe()
        file = file or _dict(name='f0000001', file_name='resolution.pdf', attached_to_doctype='Relay Internal Comment',
                             attached_to_name=NOTE)
        note = note or _dict(relay_contact=CHAT, ai_instruction=1, deleted=0)
        values = {'Relay Message': chat, 'File': file, 'Relay Internal Comment': note}
        fake.db.get_value.side_effect = lambda doctype, *args, **kwargs: values[doctype]
        with patch.object(ai_reply, 'frappe', fake):
            return ai_reply.instruction_file(ANCHOR.name, 'f0000001'), fake

    def test_a_file_of_a_reply_with_ai_note_of_the_chat_is_sent(self):
        _, fake = self.find()
        fake.get_doc.assert_called_once_with('File', 'f0000001')

    def test_files_of_other_chats_plain_notes_removed_notes_or_other_records_are_refused(self):
        cases = ({'note': _dict(relay_contact='RELAY-CON-0000000002', ai_instruction=1, deleted=0)},
                 {'note': _dict(relay_contact=CHAT, ai_instruction=0, deleted=0)},
                 {'note': _dict(relay_contact=CHAT, ai_instruction=1, deleted=1)},
                 {'file': _dict(name='f0000001', attached_to_doctype='Relay Message', attached_to_name=ANCHOR.name)})
        for case in cases:
            with self.subTest(case), self.assertRaisesRegex(frappe.PermissionError, 'Reply with AI note of this chat'):
                self.find(**case)


class NoteFileDownloadTests(unittest.TestCase):
    """ai_reply.file: the notes panel opens a file of a Reply with AI note after the note's own read check."""
    def setUp(self):
        self.frappe = self.enterContext(patch.object(ai_reply, 'frappe', fake_frappe()))
        self.enterContext(patch.object(ai_reply, 'require_access'))
        self.attached = Mock(file_name='resolution.pdf', attached_to_doctype='Relay Internal Comment', attached_to_name=NOTE,
                             is_private=1, get_content=Mock(return_value=b'%PDF'))
        self.note = _dict(name=NOTE, relay_contact=CHAT, ai_instruction=1, deleted=0)
        self.frappe.get_doc.side_effect = lambda doctype, name: self.attached if doctype == 'File' else self.note
        self.authorize = self.enterContext(patch('relay_core.collaboration.authorize'))
        self.response = self.enterContext(patch('relay_core.attachments.response', return_value='response'))

    def test_a_reader_of_the_note_gets_the_file_inline_or_as_a_download(self):
        self.assertEqual(ai_reply.file('f0000001', download=1), 'response')
        self.authorize.assert_called_once_with(self.note)
        self.response.assert_called_once_with(b'%PDF', 'application/pdf', 'resolution.pdf', 1)

    def test_a_file_of_another_record_a_plain_note_or_a_removed_note_is_refused(self):
        for target, values in ((self.attached, {'attached_to_doctype': 'Relay Contact'}), (self.attached, {'is_private': 0}),
                               (self.note, {'ai_instruction': 0}), (self.note, {'deleted': 1})):
            with self.subTest(values):
                previous = {key: getattr(target, key) for key in values}
                for key, value in values.items():
                    setattr(target, key, value)
                with self.assertRaisesRegex(frappe.PermissionError, 'another record'):
                    ai_reply.file('f0000001')
                for key, value in previous.items():
                    setattr(target, key, value)
        self.response.assert_not_called()

    def test_a_reader_who_may_not_read_the_note_is_refused(self):
        self.authorize.side_effect = frappe.PermissionError('Conversation is not accessible')
        with self.assertRaises(frappe.PermissionError):
            ai_reply.file('f0000001')
        self.response.assert_not_called()


class NoteListTests(unittest.TestCase):
    def test_the_notes_panel_lists_the_files_of_a_reply_with_ai_note_only(self):
        from relay_core import collaboration
        files = [{'file': 'f0000001', 'file_name': 'resolution.pdf', 'size': 900, 'content_type': 'application/pdf'}]
        fake = fake_frappe()
        fake.db.get_value.return_value = 'Asha Staff'
        note = _dict(name=NOTE, relay_contact=CHAT, body='Share the attached PDF', deleted=0, owner='staff@relay.test',
                     messages=None, mentions='[]', ai_instruction=1)
        with (patch.object(collaboration, 'frappe', fake), patch.object(collaboration, 'authorize'),
              patch.object(collaboration, 'references', return_value=[]),
              patch.object(ai_reply, 'note_files', return_value={NOTE: files}) as found):
            listed = collaboration.serialize(note)
            self.assertEqual((listed['ai_instruction'], listed['files']), (True, files))
            for change in ({'ai_instruction': 0}, {'deleted': 1}):
                with self.subTest(change):
                    self.assertEqual(collaboration.serialize(_dict(note, **change))['files'], [])
        found.assert_called_once_with([NOTE])


if __name__ == '__main__':
    unittest.main()
