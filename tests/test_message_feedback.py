"""Message feedback: who wrote a message, who may give feedback, and what feedback changes."""
import base64
import contextlib
import unittest
from unittest.mock import Mock, patch

import test_ai_skills as fixtures
from relay_core import message_feedback
from relay_core.permissions import AI_AGENT

MSG = 'RELAY-MSG-0000000001'
KEY = 'feedback-key-0001'
OWNER = 'owner@example.invalid'
STAFF = 'anitha@example.invalid'
AGENT_USER = 'agent@example.invalid'


def origin(user=None, automatic=False, run=None):
    return {'user': user, 'automatic': automatic, 'run': run}


class Document:
    """Like a Frappe Document: attributes and get(), but no item access."""
    def __init__(self, **values):
        self.__dict__.update(values)

    def get(self, key, default=None):
        return self.__dict__.get(key, default)


def throw(message, exc=ValueError):
    raise exc(message)


class FeedbackCase(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.framework()
        self.f.throw = throw
        self.f.ValidationError = type('ValidationError', (Exception,), {})
        self.f.parse_json = lambda value: __import__('json').loads(value)
        self.f.session.user = OWNER
        self.f.local.message_log = []
        self.f.get_roles = Mock(side_effect=lambda user=None: [AI_AGENT] if user == AGENT_USER else ['Relay Communication User'])
        self.inserted = []
        self.f.get_doc.side_effect = self.get_doc
        self.runs = [('RUN-AI', 'Orders'), ('RUN-RULE', None), ('RUN-FLOW-SKILL', 'Orders')]
        self.f.get_all.side_effect = self.get_all
        self.feedback_rows, self.files = [], []
        self.enterContext(patch.object(message_feedback, 'frappe', self.f))
        self.giver = self.enterContext(patch.object(message_feedback, 'can_write', return_value=True))
        self.enterContext(patch.object(message_feedback.locks, 'lock', return_value=contextlib.nullcontext()))
        self.enterContext(patch('relay_core.user_profiles.user_cards', return_value=[{'user': OWNER, 'name': 'Owner'}]))
        self.enterContext(patch('relay_core.file_limits.get_max_bytes', return_value=100))
        self.enterContext(patch('relay_core.file_limits.frappe', self.f))
        self.enterContext(patch('relay_core.realtime.contact_changed'))
        self.enterContext(patch('relay_core.business_inbox.changed'))

    def get_doc(self, *args):
        if isinstance(args[0], dict):
            doc = fixtures.Doc(args[0], name=f'DOC-{len(self.inserted) + 1}')
            self.inserted.append(doc)
            return doc
        return fixtures.Doc(doctype=args[0], name=args[1])

    def get_all(self, doctype, filters=None, fields=None, **kwargs):
        if doctype == 'Relay Automation Run':
            return [row for row in self.runs if row[0] in filters['name'][1]]
        if doctype == message_feedback.DOCTYPE:
            return [fixtures.Doc(row) for row in self.feedback_rows if row['message'] in filters['message'][1]]
        return [fixtures.Doc(row) for row in self.files]

    def message(self, origin_value, **changes):
        source = Document(**(dict(name=MSG, direction='Outgoing', relay_contact='RELAY-CON-0000000001', message_data='{}',
                                  business_doctype='Customer', business_name='Kestrel Traders') | changes))
        self.enterContext(patch.object(message_feedback, 'readable_message', return_value=(source, None)))
        self.enterContext(patch('relay_core.message_display.origins', return_value={MSG: origin_value}))
        return source


class AuthorTests(FeedbackCase):
    def test_every_message_has_an_author_kind(self):
        rows = [{'name': name, 'direction': 'Outgoing', 'message_data': data} for name, data in (
            ('staff', {}), ('ai', {}), ('flow-ai', {}), ('rule', {}), ('agent', {}), ('flow', {}), ('admin', {}), ('notice', {}),
            ('template', {'kind': 'text', 'template': {'name': 'offer'}}), ('campaign', '{"campaign": "C1"}'))]
        found = {'staff': origin(STAFF), 'ai': origin(None, True, 'RUN-AI'), 'flow-ai': origin(None, True, 'RUN-FLOW-SKILL'), 'rule': origin('Administrator', True, 'RUN-RULE'),
                 'agent': origin(AGENT_USER), 'flow': origin(STAFF, True), 'admin': origin('Administrator'),
                 'notice': origin(STAFF, True), 'template': origin(STAFF), 'campaign': origin(None, True)}
        authors = message_feedback.authors(rows, found)
        self.assertEqual(authors['staff'], {'kind': 'Staff', 'user': STAFF, 'run': None, 'skill': None})
        self.assertEqual(authors['ai'], {'kind': 'AI', 'user': None, 'run': 'RUN-AI', 'skill': 'Orders'})
        self.assertEqual(authors['agent']['kind'], 'AI', 'An MCP agent with the Relay AI Agent role is the AI')
        self.assertEqual(authors['flow-ai']['kind'], 'AI', "A flow's AI skill step replies through its own skill run")
        for name in ('rule', 'flow', 'admin', 'notice', 'template', 'campaign'):
            self.assertEqual(authors[name], {'kind': 'Automation', 'user': None, 'run': None, 'skill': None}, name)
        incoming = message_feedback.authors([Document(name='in', direction='Incoming')], {})
        self.assertEqual(incoming['in']['kind'], 'Contact')

    def test_every_reader_of_the_chat_sees_feedback_on_any_message_and_a_sender_may_give_it(self):
        self.feedback_rows = [dict(name='FBK-1', message='staff', text='Shorter please', given_by=OWNER, voice_file='FILE-1'),
                              dict(name='FBK-2', message='in', text='Good question', given_by=OWNER, voice_file=None)]
        self.files = [dict(name='FILE-1', file_name='voice.webm', file_size=9, attached_to_name='FBK-1')]
        for writer in (True, False):
            self.giver.return_value = writer
            self.f.session.user = 'other@example.invalid'
            rows = [{'name': 'staff', 'direction': 'Outgoing'}, {'name': 'auto', 'direction': 'Outgoing'},
                    {'name': 'in', 'direction': 'Incoming'}]
            message_feedback.add_feedback(rows, {'staff': origin(STAFF), 'auto': origin(None, True)})
            self.assertEqual([row['author']['kind'] for row in rows], ['Staff', 'Automation', 'Contact'])
            self.assertEqual([row['feedback_allowed'] for row in rows], [writer] * 3)
            self.assertEqual([len(row['feedback']) for row in rows], [1, 0, 1], 'A read-only reader sees feedback too')
        self.assertEqual(rows[0]['feedback'][0]['given_by_name'], 'Owner')
        self.assertFalse(rows[0]['feedback'][0]['learned'])
        self.assertEqual(rows[0]['feedback'][0]['files'], [{'name': 'FILE-1', 'file_name': 'voice.webm', 'file_size': 9, 'voice': True}])


class AddTests(FeedbackCase):
    def add(self, text='Too formal', files=None, key=KEY):
        self.f.db.get_value.return_value = None
        with patch.object(message_feedback, 'result', side_effect=lambda name: name):
            return message_feedback.add(MSG, key, text, files)

    def test_a_read_only_user_is_denied_before_anything_is_read(self):
        self.giver.return_value = False
        with patch.object(message_feedback, 'readable_message') as read, self.assertRaisesRegex(PermissionError, 'only read'):
            message_feedback.add(MSG, KEY, 'Too formal')
        read.assert_not_called()
        self.assertEqual(self.inserted, [])

    def test_a_user_without_access_to_the_chat_is_denied(self):
        with patch.object(message_feedback, 'readable_message', side_effect=PermissionError('Not permitted')), \
                self.assertRaises(PermissionError):
            message_feedback.add(MSG, KEY, 'Too formal')
        self.assertEqual(self.inserted, [])

    def test_feedback_on_an_automatic_send_or_a_customer_message_is_only_kept(self):
        for direction, sender in (('Outgoing', origin(None, True, 'RUN-RULE')), ('Incoming', None)):
            self.inserted.clear()
            with self.subTest(direction=direction), contextlib.ExitStack() as stack:
                source = Document(name=MSG, direction=direction, relay_contact='RELAY-CON-0000000001', message_data='{}',
                                  business_doctype=None, business_name=None)
                stack.enter_context(patch.object(message_feedback, 'readable_message', return_value=(source, None)))
                origins = stack.enter_context(patch('relay_core.message_display.origins', return_value={MSG: sender}))
                learn = stack.enter_context(patch.object(message_feedback, 'learn'))
                notify = stack.enter_context(patch.object(message_feedback, 'notify'))
                self.add()
                self.assertEqual(self.inserted[0].author_kind, 'Automation' if direction == 'Outgoing' else 'Contact')
                learn.assert_not_called()
                notify.assert_not_called()
                self.assertEqual(origins.called, direction == 'Outgoing')

    def test_empty_feedback_is_refused(self):
        self.message(origin(STAFF))
        with self.assertRaisesRegex(ValueError, 'Write feedback'):
            self.add('  ')

    def test_staff_feedback_notifies_the_author_and_learns_nothing(self):
        self.message(origin(STAFF))
        with patch('relay_core.permissions.can_read_contact_as', return_value=True), \
                patch('relay_core.ai.fact_memory.feedback_fact') as fact:
            self.add()
        feedback, notification = self.inserted
        self.assertEqual((feedback.author, feedback.author_kind, feedback.given_by, feedback.text), (STAFF, 'Staff', OWNER, 'Too formal'))
        self.assertEqual((notification.doctype, notification.user, notification.feedback, notification.kind),
                         ('Relay Notification', STAFF, feedback.name, 'Feedback'))
        fact.assert_not_called()

    def test_an_author_who_lost_the_chat_or_gives_their_own_feedback_gets_no_notice(self):
        self.message(origin(STAFF))
        with patch('relay_core.permissions.can_read_contact_as', return_value=False):
            self.add()
        self.f.session.user = STAFF
        self.add(key='feedback-key-0002')
        self.assertEqual([doc.doctype for doc in self.inserted], [message_feedback.DOCTYPE] * 2)

    def test_ai_feedback_becomes_a_business_fact_of_the_skill(self):
        self.message(origin(None, True, 'RUN-AI'))
        fact = fixtures.Doc(name='RELAY-AIM-0000000001')
        with patch('relay_core.ai.fact_memory.feedback_fact', return_value=fact) as make, \
                patch.object(message_feedback.ai_features, 'is_enabled', return_value=True):
            self.add(' Never promise  same day dispatch. ')
        make.assert_called_once_with('Orders', 'Business', {'business_doctype': 'Customer', 'business_name': 'Kestrel Traders'},
                                     'Never promise same day dispatch.')
        feedback = self.inserted[0]
        self.assertEqual((feedback.author_kind, feedback.automation_run, feedback.skill, feedback.memory),
                         ('AI', 'RUN-AI', 'Orders', 'RELAY-AIM-0000000001'))

    def test_a_full_memory_keeps_the_feedback_and_says_why_it_was_not_learned(self):
        self.message(origin(None, True, 'RUN-AI'), business_name=None)
        self.f.local.message_log = ['earlier notice']

        def full(**kwargs):
            self.f.local.message_log.append('This skill has 100 active facts.')
            raise self.f.ValidationError('This skill has 100 active facts.')
        fact = Mock()
        fact.insert.side_effect = full
        with patch('relay_core.ai.fact_memory.feedback_fact', return_value=fact) as make, \
                patch.object(message_feedback.ai_features, 'is_enabled', return_value=True):
            self.add()
        self.assertEqual(make.call_args.args[1:3], ('Skill', None), 'Without a business the fact is for the skill')
        self.assertEqual((self.inserted[0].memory, self.inserted[0].learn_reason), (None, 'This skill has 100 active facts.'))
        self.assertEqual(self.f.local.message_log, ['earlier notice'], 'The saved request shows no error message')

    def test_ai_features_off_keeps_the_feedback_and_says_why(self):
        self.message(origin(None, True, 'RUN-AI'))
        with patch('relay_core.ai.fact_memory.feedback_fact') as make, \
                patch.object(message_feedback.ai_features, 'is_enabled', return_value=False):
            self.add()
        make.assert_not_called()
        self.assertEqual(self.inserted[0].learn_reason, 'AI features are off')

    def test_an_mcp_agents_reply_teaches_the_chats_fallback_skill(self):
        self.message(origin(AGENT_USER))
        fact = fixtures.Doc(name='RELAY-AIM-0000000002')
        with patch('relay_core.ai.fact_memory.feedback_fact', return_value=fact) as make, \
                patch.object(message_feedback, 'fallback_skill', return_value='Default support-001') as fallback, \
                patch.object(message_feedback.ai_features, 'is_enabled', return_value=True):
            self.add('Say sir')
        feedback = self.inserted[0]
        fallback.assert_called_once_with(feedback)
        make.assert_called_once_with('Default support-001', 'Business',
                                     {'business_doctype': 'Customer', 'business_name': 'Kestrel Traders'}, 'Say sir')
        self.assertEqual((feedback.author, feedback.author_kind, feedback.skill, feedback.memory),
                         (AGENT_USER, 'AI', 'Default support-001', 'RELAY-AIM-0000000002'))

    def test_the_fallback_is_the_channels_default_skill_else_the_site_default(self):
        self.f._dict = fixtures.Doc
        self.f.db.get_value.return_value = 'WA-001'
        with patch('relay_core.ai.hand_over.default_skills', return_value=[fixtures.Doc(name='Channel default')]) as channel, \
                patch('relay_core.ai.skills.ensure_default', return_value='Default support-001') as site:
            self.assertEqual(message_feedback.fallback_skill(fixtures.Doc(message=MSG)), 'Channel default')
            self.assertEqual(channel.call_args.args[0].channel, 'WA-001')
            channel.return_value = []
            self.assertEqual(message_feedback.fallback_skill(fixtures.Doc(message=MSG)), 'Default support-001')
        site.assert_called_once_with()

    def test_a_voice_note_and_files_are_private_attachments_and_the_voice_is_transcribed(self):
        self.message(origin(STAFF))
        voice = base64.b64encode(b'webm').decode()
        files = [{'filename': 'voice.webm', 'content_base64': voice, 'voice': 1},
                 {'filename': 'screen.png', 'content_base64': base64.b64encode(b'png').decode()}]
        saved = []
        attach = lambda filename, raw, name, doctype: saved.append((filename, raw, doctype)) or fixtures.Doc(name=f'FILE-{len(saved)}')
        with patch('relay_core.attachments.save_attachment', side_effect=attach), \
                patch('relay_core.permissions.can_read_contact_as', return_value=False), \
                patch('relay_core.voice_transcripts.configured_provider', return_value=fixtures.Doc(name='Speech')), \
                patch.object(message_feedback.ai_features, 'is_enabled', return_value=True):
            self.add('', files)
        self.assertEqual(saved, [('voice.webm', b'webm', message_feedback.DOCTYPE), ('screen.png', b'png', message_feedback.DOCTYPE)])
        feedback = self.inserted[0]
        self.assertEqual((feedback.voice_file, feedback.transcript_status), ('FILE-1', 'Pending'))
        self.assertEqual(self.f.enqueue.call_args.kwargs['name'], feedback.name)

    def test_files_are_bounded_in_count_voice_notes_type_and_total_size(self):
        encoded = base64.b64encode(b'x' * 60).decode()
        cases = [([{'filename': 'a.png', 'content_base64': 'eA=='}] * 7, 'at most 6 files'),
                 ([{'filename': 'a.webm', 'content_base64': 'eA==', 'voice': 1}] * 2, 'one voice note'),
                 ([{'filename': 'a.exe', 'content_base64': 'eA==', 'voice': 1}], 'WebM, Ogg'),
                 ([{'filename': '../a.png', 'content_base64': 'eA=='}], 'plain file name'),
                 ([{'filename': 'a.png', 'content_base64': encoded}] * 2, 'at most')]
        for files, error in cases:
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                message_feedback.decoded_files(files)

    def test_a_repeated_request_key_returns_the_first_feedback_and_other_text_is_refused(self):
        self.message(origin(STAFF))
        self.f.db.get_value.return_value = fixtures.Doc(name='FBK-1', message=MSG, text='Too formal')
        with patch.object(message_feedback, 'result', side_effect=lambda name: name):
            self.assertEqual(message_feedback.add(MSG, KEY, 'Too formal'), 'FBK-1')
            with self.assertRaisesRegex(ValueError, 'already used'):
                message_feedback.add(MSG, KEY, 'Other text')
        self.assertEqual(self.inserted, [])


class ReadTests(FeedbackCase):
    def test_any_reader_of_the_chat_reads_feedback_and_others_are_denied(self):
        self.message(origin(STAFF))
        self.giver.return_value = False
        self.f.session.user = 'reader@example.invalid'
        self.assertEqual(message_feedback.read(MSG)['author'], {'kind': 'Staff', 'user': STAFF})
        self.assertFalse(message_feedback.read(MSG)['feedback_allowed'])
        with patch.object(message_feedback, 'readable_message', side_effect=PermissionError('Not permitted')), \
                self.assertRaises(PermissionError):
            message_feedback.read(MSG)

    def test_a_file_is_served_only_to_a_reader_of_its_chat(self):
        self.f.get_doc.side_effect = lambda doctype, name: fixtures.Doc(attached_to_doctype=message_feedback.DOCTYPE,
                                                                       attached_to_name='FBK-1', is_private=1)
        self.f.db.get_value.return_value = MSG
        with patch.object(message_feedback, 'readable_message', side_effect=PermissionError('Not permitted')), \
                self.assertRaises(PermissionError):
            message_feedback.file('FILE-1')

    def test_a_file_of_another_record_is_not_served(self):
        self.f.get_doc.side_effect = lambda doctype, name: fixtures.Doc(attached_to_doctype='Relay Message', is_private=1)
        with self.assertRaises(PermissionError):
            message_feedback.file('FILE-1')

    def test_a_notification_names_the_message_and_previews_the_feedback(self):
        from relay_core import collaboration
        self.f.get_doc.side_effect = lambda doctype, name: fixtures.Doc(message=MSG, text='', transcript='Say sir')
        self.assertEqual(message_feedback.notice('FBK-1'), {'message': MSG, 'body': 'Say sir'})
        self.f.get_all = Mock(return_value=[fixtures.Doc(name='N1', relay_contact='C1', comment=None, feedback='FBK-1', kind='Feedback')])
        self.f.db.get_value.return_value = 'Kestrel'
        with patch.object(collaboration, 'frappe', self.f), patch.object(collaboration, 'require_access'), \
                patch.object(collaboration, 'readable_contact', side_effect=[None, PermissionError]):
            items = collaboration.notifications()['items']
            self.assertEqual([(row['kind'], row['message'], row['body'], row['contact_name']) for row in items],
                             [('Feedback', MSG, 'Say sir', 'Kestrel')])
            self.assertEqual(collaboration.notifications()['items'], [], 'A chat the user lost hides its feedback notice')


class TranscribeTests(FeedbackCase):
    def setUp(self):
        super().setUp()
        self.doc = fixtures.Doc(name='FBK-1', transcript_status='Pending', voice_file='FILE-1', author_kind='AI', text='',
                                skill='Orders', business_name=None)
        file = fixtures.Doc(file_name='voice.webm', get_content=lambda encodings=(): b'webm')
        self.f.get_doc.side_effect = lambda doctype, name: self.doc if doctype == message_feedback.DOCTYPE else file
        self.enterContext(patch.object(message_feedback.ai_features, 'is_enabled', return_value=True))
        self.enterContext(patch('relay_core.voice_transcripts.configured_provider', return_value=fixtures.Doc(doctype='AI Model')))

    def test_a_lost_job_is_queued_again_and_fails_after_three_tries(self):
        from datetime import datetime
        self.f.get_all = Mock(return_value=['FBK-1'])
        with patch.object(message_feedback, 'now_datetime', return_value=datetime(2026, 12, 1, 12)):
            message_feedback.recover()
        self.assertEqual(self.f.get_all.call_args.kwargs['filters']['modified'], ['<', datetime(2026, 12, 1, 11, 45)])
        filters = self.f.get_all.call_args.kwargs['filters']
        self.assertEqual(filters['transcript_status'], 'Pending')
        self.assertEqual(self.f.enqueue.call_args.kwargs['name'], 'FBK-1')
        self.doc.transcript_attempts = 3
        with patch('relay_core.voice_transcripts.transcribe') as transcribe:
            message_feedback.transcribe('FBK-1')
        transcribe.assert_not_called()
        self.assertEqual((self.doc.transcript_status, self.doc.transcript_attempts), ('Failed', 4))
        self.assertEqual(self.doc.learn_reason, 'The feedback has no text or transcript to learn from')

    def test_the_transcript_is_saved_and_an_ai_reply_learns_from_it(self):
        with patch('relay_core.voice_transcripts.transcribe', return_value=('Say sir', {})) as transcribe, \
                patch.object(message_feedback, 'learn') as learn:
            message_feedback.transcribe('FBK-1')
        self.assertEqual(transcribe.call_args.args[1:], (b'webm', 'audio/webm', (message_feedback.DOCTYPE, 'FBK-1')))
        self.assertEqual((self.doc.transcript, self.doc.transcript_status, self.doc.transcript_attempts), ('Say sir', 'Completed', 1))
        learn.assert_called_once_with(self.doc)

    def test_with_ai_off_the_voice_note_is_unavailable_not_pending(self):
        message_feedback.ai_features.is_enabled.return_value = False
        with patch('relay_core.voice_transcripts.transcribe') as transcribe:
            message_feedback.transcribe('FBK-1')
        transcribe.assert_not_called()
        self.assertEqual((self.doc.transcript_status, self.doc.learn_reason), ('Unavailable', 'AI features are off'))

    def test_a_provider_failure_marks_the_transcript_failed(self):
        with patch('relay_core.voice_transcripts.transcribe', side_effect=ValueError('Choose supported audio up to 4 MiB')), \
                patch.object(message_feedback, 'learn') as learn:
            message_feedback.transcribe('FBK-1')
        self.assertEqual(self.doc.transcript_status, 'Failed')
        learn.assert_called_once_with(self.doc)
        self.assertEqual(self.f.session.user, OWNER, 'The job restores its user')


if __name__ == '__main__':
    unittest.main()
