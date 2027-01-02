"""Write it with AI on a ticket: what the AI gets, that a draft run cannot send, and one draft per person and ticket."""
import contextlib
import json
import sys
import time
import unittest
from unittest.mock import Mock, patch

import frappe
from frappe import _dict
from relay_core import ticket_drafts as drafts
from relay_core.ai.adapter import complete_json

TICKET, OTHER = 'TKT-00041', 'TKT-00042'
DRAFT, SECOND = 'draft-key-00000000001', 'draft-key-00000000002'
ANCHOR = _dict(name='RELAY-MSG-0000000003', relay_contact='RELAY-CON-0000000001', channel='RELAY-CH-1')


def raise_error(message, exc=frappe.ValidationError):
    raise exc(message)


def ticket(**values):
    doc = _dict(name=TICKET, subject='Two cartons missing', need='Find the two cartons of invoice 1182', brief='Staff summary: he always complains',
                facts='2 of 9 cartons missing\nnote: he owes us 45,000', messages=[_dict(message='M1'), _dict(message='M3')])
    doc.update(values)
    doc.has_permission = Mock(return_value=True)
    doc.check_permission = Mock()
    return doc


def row(name, direction, content, **values):
    return {'message': name, 'direction': direction, 'content': content, 'creation': '2027-01-02 09:00:00', 'status': 'Sent',
            'message_type': 'text', **values}


class Cache:
    """The cache calls of a draft."""
    def __init__(self):
        self.rows = {}

    def get_value(self, key, expires=False, use_local_cache=True):
        assert expires and not use_local_cache, 'another process may have cancelled the draft'
        return self.rows.get(key)

    def set_value(self, key, value, expires_in_sec=None):
        assert expires_in_sec, 'a draft never stays'
        self.rows[key] = value

    def make_key(self, key):
        return key

    def incr(self, key):
        self.rows[key] = self.rows.get(key, 0) + 1
        return self.rows[key]

    def expire(self, key, seconds):
        assert seconds == drafts.STARTS_SECONDS

    def delete_value(self, key):
        self.rows.pop(key, None)


class DraftCase(unittest.TestCase):
    def setUp(self):
        self.frappe = self.enterContext(patch.object(drafts, 'frappe', Mock()))
        self.frappe.PermissionError, self.frappe.throw.side_effect = frappe.PermissionError, raise_error
        self.frappe.TooManyRequestsError = frappe.TooManyRequestsError
        self.frappe.session.user = 'meena@relay.test'
        self.frappe.cache = Cache()
        self.frappe.get_all.return_value = []
        self.doc = ticket()
        self.enterContext(patch.object(drafts, 'ticket_of', return_value=self.doc))
        self.enterContext(patch.object(drafts, 'changing', lambda name: contextlib.nullcontext()))
        self.blocked = self.enterContext(patch.object(drafts, 'blocker', return_value=''))

    def status(self, name=TICKET):
        found = drafts.read(name)['draft']
        return found and (found['id'], found['status'], found['text'] or found['error'])


class LifeTests(DraftCase):
    def setUp(self):
        super().setUp()
        self.compose = self.enterContext(patch.object(drafts, 'compose', return_value='Your cartons are on the way.'))

    def test_a_draft_is_queued_once_and_its_text_waits_for_the_person_who_asked(self):
        first = drafts.start(TICKET, DRAFT, '  say sorry ')
        self.assertEqual((first['id'], first['status'], first['text'], first['error']), (DRAFT, 'Writing', '', ''))
        self.assertTrue(0 < first['seconds'] <= drafts.RUN_SECONDS)
        self.assertEqual(drafts.start(TICKET, DRAFT)['id'], DRAFT)
        self.assertEqual(drafts.start(TICKET, SECOND)['id'], DRAFT, 'one at a time')
        self.frappe.enqueue.assert_called_once()
        values = self.frappe.enqueue.call_args.kwargs
        self.assertEqual((values['name'], values['draft'], values['hint']), (TICKET, DRAFT, 'say sorry'))

        drafts.write(TICKET, DRAFT, 'say sorry')
        self.assertEqual(self.status(), (DRAFT, 'Ready', 'Your cartons are on the way.'))
        self.frappe.publish_realtime.assert_called_once_with('relay_changed', {'kind': 'ticket_draft', 'ticket': TICKET}, user='meena@relay.test')
        self.assertIsNone(self.status(OTHER), 'another ticket never gets it')
        self.frappe.session.user = 'ravi@relay.test'
        self.assertIsNone(self.status(), 'a colleague never gets it')

    def test_a_cancelled_draft_never_comes_back(self):
        drafts.start(TICKET, DRAFT)
        self.compose.side_effect = lambda *args: drafts.cancel(TICKET, DRAFT) and 'Too late'
        drafts.write(TICKET, DRAFT)
        self.assertIsNone(self.status())
        self.frappe.publish_realtime.assert_not_called()
        drafts.write(TICKET, DRAFT)
        self.assertEqual(self.compose.call_count, 1, 'a cancelled draft costs no AI call')

    def test_start_and_cancel_in_a_loop_ends_soon(self):
        for number in range(drafts.MAX_STARTS):
            drafts.start(TICKET, f'{DRAFT}{number}')
            drafts.cancel(TICKET, f'{DRAFT}{number}')
        with self.assertRaises(frappe.TooManyRequestsError):
            drafts.start(TICKET, SECOND)
        self.assertEqual(self.frappe.enqueue.call_count, drafts.MAX_STARTS)
        self.frappe.session.user = 'ravi@relay.test'
        self.assertEqual(drafts.start(TICKET, SECOND)['status'], 'Writing', 'Each person has an own limit')

    def test_an_old_run_does_not_overwrite_the_next_draft(self):
        drafts.start(TICKET, DRAFT)
        drafts.cancel(TICKET, DRAFT)
        drafts.start(TICKET, SECOND)
        drafts.write(TICKET, DRAFT)
        drafts.cancel(TICKET, DRAFT)
        self.assertEqual(self.status()[:2], (SECOND, 'Writing'))

    def test_an_ai_that_cannot_write_a_draft_ends_with_a_message(self):
        drafts.start(TICKET, DRAFT)
        self.compose.side_effect = ValueError('AI Model failed')
        drafts.write(TICKET, DRAFT)
        self.assertEqual(self.status(), (DRAFT, 'Failed', drafts.FAILED))
        self.assertIn('Nothing was sent', drafts.FAILED)

    def test_a_draft_ends_at_its_time_also_when_its_worker_died(self):
        drafts.start(TICKET, DRAFT)
        with patch.object(drafts.time, 'time', return_value=time.time() + drafts.RUN_SECONDS + 1):
            self.assertEqual(self.status(), (DRAFT, 'Failed', drafts.LATE))
            drafts.write(TICKET, DRAFT)
            self.compose.assert_not_called()
            self.assertEqual(drafts.start(TICKET, SECOND)['status'], 'Writing')

    def test_a_right_that_was_lost_while_it_waited_ends_it(self):
        drafts.start(TICKET, DRAFT)
        self.blocked.return_value = 'You can only read this ticket'
        drafts.write(TICKET, DRAFT)
        self.assertEqual(self.status(), (DRAFT, 'Failed', 'You can only read this ticket'))
        self.compose.assert_not_called()
        with self.assertRaises(frappe.PermissionError):
            drafts.start(OTHER, SECOND)

    def test_a_wrong_key_or_hint_is_refused(self):
        for values in ((TICKET, 'short'), (TICKET, None), (TICKET, DRAFT, ['x'])):
            with self.subTest(values), self.assertRaises(frappe.ValidationError):
                drafts.start(*values)
        self.frappe.enqueue.assert_not_called()


class ComposeCase(DraftCase):
    def setUp(self):
        super().setUp()
        rows = [row('M1', 'Incoming', 'Two cartons are missing. Call me on 9000000001'), row('M2', 'Incoming', 'And my ledger?'),
                row('M3', 'Outgoing', 'We ask the transport. password: open77'), row('M4', 'Outgoing', 'Lost', status='Failed')]
        self.rows = self.enterContext(patch.object(drafts.ticket_chat, 'messages', return_value=(rows, False)))
        self.others = self.enterContext(patch.object(drafts.ticket_chat, 'other_open', return_value=[]))
        self.enterContext(patch.object(drafts, 'newest_customer_message', return_value=ANCHOR))
        self.memory = self.enterContext(patch.object(drafts, 'memory_model', return_value='Summary Model'))
        self.enterContext(patch.object(drafts.hand_over, 'live_agent_skill', return_value=_dict(ai_model='Agent Model')))
        self.enterContext(patch.object(drafts.persona, 'prompt', return_value='Name: Priya'))
        self.enterContext(patch.object(drafts.knowledge, 'prompt', return_value='Goods come back within 7 days.'))
        self.ask = self.enterContext(patch('relay_core.ai.adapter.complete_json', return_value={'reply': ' We are checking it. '}))

    def sent(self):
        return self.ask.call_args.args[1]

    def input(self):
        return json.loads(self.sent().removeprefix(drafts.RULES))


class ComposeTests(ComposeCase):
    def test_the_ai_gets_this_problem_and_no_staff_only_fact_or_summary(self):
        self.assertEqual(drafts.compose(self.doc, 'say sorry', 50), 'We are checking it.')
        given = self.input()
        self.assertEqual(given['ticket_facts'], ['2 of 9 cartons missing'])
        self.assertEqual([item['text'] for item in given['conversation']],
                         ['Two cartons are missing. Call me on [PHONE_1]', 'And my ledger?', 'We ask the transport. password: [redacted]'])
        self.assertEqual((given['hint'], given['style'], given['knowledge']), ('say sorry', 'Name: Priya', 'Goods come back within 7 days.'))
        for secret in ('45,000', 'always complains', '9000000001', 'open77'):
            self.assertNotIn(secret, self.sent())
        self.assertEqual(self.ask.call_args.args[0], 'Summary Model')
        self.assertEqual(self.ask.call_args.kwargs, {'timeout': 50, 'reference': ('Relay Ticket', TICKET)})

    def test_without_a_model_for_summaries_the_model_of_the_agent_writes(self):
        self.memory.return_value = None
        drafts.compose(self.doc, '', 50)
        self.assertEqual(self.ask.call_args.args[0], 'Agent Model')

    def test_with_other_open_tickets_only_the_linked_messages_go(self):
        self.others.return_value = [OTHER]
        drafts.compose(self.doc, '', 50)
        self.assertEqual([item['from'] for item in self.input()['conversation']], ['customer', 'us'])
        self.assertNotIn('ledger', self.sent())

    def test_the_language_of_the_customer_is_named(self):
        self.rows.return_value = ([row('M1', 'Incoming', 'இரண்டு பெட்டிகள் வரவில்லை'), row('M3', 'Incoming', 'ok')], False)
        drafts.compose(self.doc, 'tell him tomorrow', 50)
        self.assertEqual(self.input()['language'], 'Tamil in TAMIL script')
        for letters in (None, 'LATIN'):
            self.assertIn('Roman Tamil stays Roman Tamil', drafts.spoken_language({'script': letters, 'language': 'the Latin-script language'}))

    def test_a_given_number_comes_back_and_an_invented_one_ends_the_draft(self):
        self.ask.return_value = {'reply': 'We call you on [PHONE_1].'}
        self.assertEqual(drafts.compose(self.doc, '', 50), 'We call you on 9000000001.')
        for reply in ('Call 9111111111', 'Write to sales@wrong.example', 'Call [PHONE_7]', '', None, 'x' * 2001, {'send': 1}):
            self.ask.return_value = {'reply': reply}
            with self.subTest(reply), self.assertRaises(ValueError):
                drafts.compose(self.doc, '', 50)


class NoWayToSendTests(ComposeCase):
    """A draft run has no way to send: the one AI call offers no tools, and the run reaches neither the agent nor a send."""
    def setUp(self):
        super().setUp()
        drafts.start(TICKET, DRAFT)
        self.frappe.reset_mock()

    def test_the_run_ends_with_a_text_whatever_the_ai_says(self):
        forbidden = AssertionError('a draft run tried to send')
        answers = ({'reply': 'Hello'}, {'reply': 'Hello', 'send': True, 'tool_calls': [{'name': 'chat_send_text'}]},
                   {'tool_calls': [{'name': 'chat_send_text', 'arguments': {}}]})
        for answer, status in zip(answers, ('Ready', 'Ready', 'Failed')):
            drafts.store(TICKET, {**drafts.stored(TICKET), 'status': 'Writing', 'text': '', 'error': ''})
            self.ask.return_value = answer
            with (self.subTest(answer), patch.dict(sys.modules, {'frappe_tools.ai.conversation': Mock(hand_over=Mock(side_effect=forbidden))}),
                  patch('requests.sessions.Session.request', side_effect=forbidden) as http,
                  patch('relay_core.ai_reply.queue', side_effect=forbidden) as queue):
                drafts.write(TICKET, DRAFT)
                self.assertEqual(self.status()[1], status)
                for call in (sys.modules.get('frappe_tools.ai.conversation', Mock()).hand_over, http, queue):
                    call.assert_not_called()
        self.frappe.enqueue.assert_not_called()
        for change in ('insert', 'set_value', 'set_single_value', 'sql', 'commit', 'delete'):
            getattr(self.frappe.db, change).assert_not_called()
        for change in ('get_doc', 'new_doc', 'call', 'get_attr'):
            getattr(self.frappe, change).assert_not_called()

    def test_the_ai_call_offers_no_tools(self):
        from relay_core.ai import adapter
        from relay_core.ai.remote import turns
        model, engine = _dict(model_id='genie'), Mock()
        engine.run_route.return_value = {'ok': True, 'result': {'data': {'reply': 'Hello'}, 'usage': {}}}
        with (patch.object(adapter, 'route', return_value=(_dict(), model, [], {'max_tokens': 500})), patch.object(adapter, 'reserve_spend'),
              patch.object(adapter, 'settle_spend'), patch.object(turns, 'AgentRun', return_value=engine) as run):
            self.assertEqual(complete_json('Agent Model', 'Write'), {'reply': 'Hello'})
        self.assertEqual(run.call_args.args[0], [])
        self.assertEqual(run.call_args.kwargs, {'max_tool_calls': 0})


class BlockerTests(unittest.TestCase):
    def setUp(self):
        self.doc = ticket()
        self.enabled = self.enterContext(patch.object(drafts.ai_features, 'is_enabled', return_value=True))
        self.writer = self.enterContext(patch.object(drafts, 'can_write', return_value=True))
        self.anchor = self.enterContext(patch.object(drafts, 'newest_customer_message', return_value=ANCHOR))
        self.reader = self.enterContext(patch.object(drafts, 'readable_contact'))
        self.allowed = self.enterContext(patch.object(drafts.features, 'is_automation_allowed', return_value=True))
        self.group = self.enterContext(patch.object(drafts.hand_over, 'is_group', return_value=False))
        self.skill = self.enterContext(patch.object(drafts.hand_over, 'live_agent_skill', return_value=_dict(ai_model='Agent Model')))

    def test_each_gate_denies_with_its_reason(self):
        self.assertEqual(drafts.blocker(self.doc), '')
        for mock, value, reason in ((self.enabled, False, 'turned off'), (self.writer, False, 'only read'), (self.doc.has_permission, False, 'only read'),
                                    (self.anchor, None, 'has not written'), (self.allowed, False, 'test contacts'),
                                    (self.group, True, 'No AI'), (self.skill, None, 'No AI')):
            passing, mock.return_value = mock.return_value, value
            with self.subTest(reason):
                self.assertIn(reason, drafts.blocker(self.doc))
            mock.return_value = passing

    def test_an_unreadable_chat_is_refused(self):
        self.reader.side_effect = frappe.PermissionError('Not permitted')
        with self.assertRaises(frappe.PermissionError):
            drafts.blocker(self.doc)


if __name__ == '__main__':
    unittest.main()
