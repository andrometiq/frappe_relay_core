"""Contact summary: only chats with new incoming messages cost a model call, the mood field, trimming, week sections,
the read cap and fail-soft behaviour when the model or the read fails. integration_contact_summary_site.py covers the
database queries, saves and the read scope."""
import datetime
import json
import unittest
from unittest.mock import MagicMock, patch

import frappe
from frappe import _dict

from relay_core import reply_context
from relay_core.ai import contact_summary
from relay_core.mcp_tools import scope

CHAT = 'RELAY-CON-0000000001'
KEY = ('Relay Contact', CHAT)
TODAY = datetime.date(2026, 12, 3)
MONDAY = datetime.date(2026, 11, 30)
ANSWER = {'this_week': '2026-12-02 asked for the ledger; sent.', 'last_week': '', 'earlier': '',
          'facts': ['Call me Sakthi'], 'open_requests': ['Rates for the new range'], 'mood': 'annoyed',
          'mood_reason': 'The order is late twice.'}


def message(number, direction='Incoming', text='Where is my order?'):
    at = datetime.datetime(2026, 12, 2, 10, number % 60)
    return _dict(name=f'RELAY-MSG-{number:010d}', relay_contact=CHAT, channel='CH-1', direction=direction, sent_at=at,
                 creation=at, content=text, message_data={'kind': 'text', 'text': text}, transcript=None,
                 business_doctype=None, business_name=None, sender_endpoint='919800000001', owner='staff@example.com',
                 legacy_author=None, legacy_triage=0)


class FakeSummary(contact_summary.ContactSummary):
    """A summary with its saved row, its new messages and its saves kept in memory."""

    def __init__(self, row=None, messages=()):
        super().__init__(CHAT, KEY, today=TODAY)
        self.row = _dict(row or {})
        self.inbox = sorted(messages, key=lambda row: row.name, reverse=True)
        self.saved = []

    def new_messages(self):
        return [row for row in self.inbox if row.name > (self.row.last_message or '')][:contact_summary.MAX_NEW_MESSAGES + 1]

    def save(self, **values):
        self.saved.append(values)
        self.row.update(values)


def lines(row, medium):
    return f'{str(row.sent_at)[:16]} | {medium} | Ram | {row.content} | - | -'


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.model = MagicMock(return_value=ANSWER)
        for item in (patch('relay_core.ai.adapter.complete_json', self.model),
                     patch.object(contact_summary, 'event_line', side_effect=lines),
                     patch.object(contact_summary, 'medium_of', return_value='WhatsApp'),
                     patch.object(contact_summary, 'now_datetime', return_value=datetime.datetime(2026, 12, 3, 9)),
                     patch.object(frappe, 'logger')):
            item.start()
            self.addCleanup(item.stop)

    def test_a_contact_without_new_messages_costs_no_model_call(self):
        summary = FakeSummary({'name': CHAT, 'last_message': 'RELAY-MSG-0000000002'}, [message(1), message(2)])
        summary.update('Model')
        self.model.assert_not_called()
        self.assertEqual(summary.saved, [])

    def test_new_outgoing_messages_alone_cost_no_model_call(self):
        summary = FakeSummary({'name': CHAT, 'last_message': 'RELAY-MSG-0000000001'},
                              [message(1), message(2, 'Outgoing', 'Campaign')])
        summary.update('Model')
        self.model.assert_not_called()

    def test_new_messages_are_merged_with_the_saved_summary_and_the_mood_is_saved(self):
        summary = FakeSummary({'name': CHAT, 'last_message': 'RELAY-MSG-0000000001', 'week_start': MONDAY,
                               'this_week': 'Asked for rates.', 'facts': 'Speaks Tamil', 'message_count': 1},
                              [message(1), message(2), message(3, 'Outgoing', 'Checking')])
        summary.update('Model')
        prompt = json.loads(self.model.call_args.args[1])
        self.assertEqual(prompt['previous']['this_week'], 'Asked for rates.')
        self.assertEqual(prompt['previous']['facts'], ['Speaks Tamil'])
        self.assertEqual(len(prompt['new_messages']), 2)
        self.assertFalse(prompt['older_new_messages_left_out'])
        self.assertEqual(self.model.call_args.kwargs['reference'], ('Relay Contact', CHAT))
        saved = summary.saved[-1]
        self.assertEqual((saved['mood'], saved['mood_reason'], saved['status']), ('Annoyed', 'The order is late twice.', 'Ready'))
        self.assertEqual((saved['last_message'], saved['message_count'], saved['week_start']), ('RELAY-MSG-0000000003', 3, MONDAY))
        self.assertEqual((saved['facts'], saved['open_requests']), ('Call me Sakthi', 'Rates for the new range'))

    def test_the_input_is_capped_to_the_newest_messages(self):
        inbox = [message(number) for number in range(1, contact_summary.MAX_NEW_MESSAGES + 6)]
        summary = FakeSummary(messages=inbox)
        summary.update('Model')
        prompt = json.loads(self.model.call_args.args[1])
        self.assertEqual(len(prompt['new_messages']), contact_summary.MAX_NEW_MESSAGES)
        self.assertTrue(prompt['older_new_messages_left_out'])
        self.assertEqual(summary.saved[-1]['last_message'], inbox[-1].name)

    def test_an_unavailable_model_marks_the_row_failed_and_keeps_the_summary(self):
        self.model.side_effect = ValueError('AI Model failed')
        summary = FakeSummary({'name': CHAT, 'last_message': 'RELAY-MSG-0000000001', 'this_week': 'Kept.',
                               'mood': 'Positive'}, [message(1), message(2)])
        summary.update('Model')
        self.assertEqual(summary.saved, [{'status': 'Failed', 'error': 'AI Model failed'}])
        self.assertEqual((summary.row.this_week, summary.row.mood, summary.row.last_message),
                         ('Kept.', 'Positive', 'RELAY-MSG-0000000001'))

    def test_an_invalid_mood_is_refused(self):
        self.model.return_value = {**ANSWER, 'mood': 'furious'}
        summary = FakeSummary(messages=[message(1)])
        summary.update('Model')
        self.assertEqual(summary.saved[-1]['status'], 'Failed')
        self.assertNotIn('mood', summary.saved[-1])

    def test_a_campaign_longer_than_the_window_is_still_summarised(self):
        inbox = [message(1)] + [message(number, 'Outgoing', 'Campaign') for number in range(2, 70)]
        summary = FakeSummary({'name': CHAT, 'last_message': 'RELAY-MSG-0000000000'}, inbox)
        summary.update('Model')
        self.assertTrue(json.loads(self.model.call_args.args[1])['older_new_messages_left_out'])
        self.assertEqual(summary.saved[-1]['last_message'], inbox[-1].name)

    def test_the_count_adds_only_the_messages_sent_to_the_model(self):
        long_text = 'x' * 5000
        summary = FakeSummary(messages=[message(number, text=long_text) for number in range(1, 6)])
        summary.update('Model')
        sent = len(json.loads(self.model.call_args.args[1])['new_messages'])
        self.assertLess(sent, 5)
        self.assertEqual(summary.saved[-1]['message_count'], sent)


class CheckedTests(unittest.TestCase):
    def test_every_mood_is_saved_capitalised(self):
        for mood in (*contact_summary.MOODS, 'Annoyed '):
            self.assertEqual(contact_summary.checked({**ANSWER, 'mood': mood})['mood'], mood.strip().capitalize())

    def test_oversized_answers_are_trimmed_to_their_limits(self):
        words = ('அவர் ஆர்டர் ' * 400)
        fields = contact_summary.checked({**ANSWER, 'this_week': words, 'earlier': words, 'facts': [words] * 15,
                                          'open_requests': ['Rates', '  '], 'mood_reason': words})
        self.assertLessEqual(len(fields['this_week']), 1500)
        self.assertTrue(fields['this_week'].endswith('…'))
        self.assertIn(fields['this_week'][:-1].split()[-1], ('அவர்', 'ஆர்டர்'))
        self.assertLessEqual(len(fields['earlier']), 1500)
        facts = fields['facts'].splitlines()
        self.assertEqual(len(facts), contact_summary.MAX_ITEMS)
        self.assertTrue(all(len(fact) <= contact_summary.MAX_ITEM_LENGTH for fact in facts))
        self.assertEqual(fields['open_requests'], 'Rates')
        self.assertLessEqual(len(fields['mood_reason']), contact_summary.MAX_REASON_LENGTH)

    def test_a_wrong_type_is_refused(self):
        for value in ({**ANSWER, 'this_week': ['a list']}, {**ANSWER, 'facts': 'not a list'},
                      {**ANSWER, 'open_requests': [3]}, {**ANSWER, 'mood_reason': 5}, {**ANSWER, 'mood': None},
                      ['not', 'a dict']):
            with self.assertRaises(contact_summary.SummaryError):
                contact_summary.checked(value)

    def test_the_newest_end_is_kept_when_cut_from_the_front(self):
        text = 'old ' * 600 + 'newest line'
        kept = contact_summary.cut(text, 100, keep_end=True)
        self.assertLessEqual(len(kept), 100)
        self.assertTrue(kept.startswith('…old') and kept.endswith('newest line'))


class WeekTests(unittest.TestCase):
    ROW = _dict(week_start=MONDAY, this_week='Now', last_week='Before', earlier='Old')

    def test_the_same_week_keeps_the_sections(self):
        self.assertEqual(contact_summary.shifted(self.ROW, TODAY), {'this_week': 'Now', 'last_week': 'Before', 'earlier': 'Old'})

    def test_a_new_week_moves_each_section_back(self):
        self.assertEqual(contact_summary.shifted(self.ROW, datetime.date(2026, 12, 8)),
                         {'this_week': '', 'last_week': 'Now', 'earlier': 'Old\nBefore'})

    def test_two_weeks_later_everything_is_earlier(self):
        self.assertEqual(contact_summary.shifted(self.ROW, datetime.date(2026, 12, 30)),
                         {'this_week': '', 'last_week': '', 'earlier': 'Old\nBefore\nNow'})


class RunTests(unittest.TestCase):
    def test_only_picked_chats_are_queued(self):
        with patch.object(contact_summary, 'memory_model', return_value='Model'), \
                patch.object(contact_summary, 'candidates', return_value=[(CHAT, KEY)]) as candidates, \
                patch.object(frappe, 'enqueue') as enqueue:
            contact_summary.run_daily()
        candidates.assert_called_once_with('daily')
        enqueue.assert_called_once()
        kwargs = enqueue.call_args.kwargs
        self.assertEqual((kwargs['contact'], kwargs['business_doctype'], kwargs['business_name']), (CHAT, *KEY))
        self.assertEqual(kwargs['job_id'], contact_summary.job_id(CHAT, KEY))
        self.assertTrue(kwargs['deduplicate'])

    def test_nothing_runs_without_a_model(self):
        with patch.object(contact_summary, 'memory_model', return_value=None), \
                patch.object(contact_summary, 'candidates') as candidates, patch.object(frappe, 'enqueue') as enqueue:
            contact_summary.run()
        candidates.assert_not_called()
        enqueue.assert_not_called()


class ContextTests(unittest.TestCase):
    ROW = _dict(name=CHAT, week_start=MONDAY, this_week='Asked for the ledger.', last_week='', earlier='',
                facts='Call me Sakthi', open_requests='', mood='Annoyed', mood_reason='Late order',
                last_message='RELAY-MSG-0000000009', summarised_at=datetime.datetime(2026, 12, 3, 9), status='Failed')

    def context(self, readable=True, enabled=True, row=None, today=TODAY):
        with patch.object(contact_summary.ai_features, 'is_enabled', return_value=enabled), \
                patch.object(frappe, 'db', MagicMock()) as database, patch.object(frappe, 'logger'), \
                patch.object(contact_summary, 'is_readable', return_value=readable) as check:
            database.get_value.return_value = row or self.ROW
            return contact_summary.context(CHAT, KEY, today), check

    def test_a_readable_summary_gives_sections_and_mood_even_after_a_failed_update(self):
        (summary, mood), check = self.context()
        check.assert_called_once_with(CHAT, KEY, 'RELAY-MSG-0000000009')
        self.assertEqual((summary['this_week'], summary['facts'], summary['open_requests']),
                         ('Asked for the ledger.', ['Call me Sakthi'], []))
        self.assertEqual((mood['mood'], mood['reason']), ('annoyed', 'Late order'))
        self.assertEqual((summary['covers_until'], mood['covers_until']), ('RELAY-MSG-0000000009',) * 2)

    def test_a_user_who_cannot_read_every_message_gets_nothing(self):
        self.assertEqual(self.context(readable=False)[0], (None, None))

    def test_ai_features_off_give_nothing(self):
        self.assertEqual(self.context(enabled=False)[0], (None, None))

    def test_earlier_is_capped_after_a_week_shift(self):
        row = _dict(self.ROW, this_week='a ' * 750, last_week='b ' * 500, earlier='c ' * 750)
        (summary, _), _ = self.context(row=row, today=datetime.date(2026, 12, 30))
        self.assertLessEqual(len(summary['earlier']), contact_summary.SECTIONS['earlier'])
        self.assertTrue(summary['earlier'].rstrip().endswith('a'))


class ReplyContextTests(unittest.TestCase):
    def test_a_failed_summary_read_leaves_the_reply_context_as_before(self):
        with patch.object(contact_summary, 'context', side_effect=RuntimeError('database gone')), \
                patch('relay_core.relay_chats.key_of', return_value=KEY), \
                patch.object(frappe, 'logger') as logger:
            self.assertEqual(reply_context.summary_of(CHAT, None), (None, None))
        logger.return_value.exception.assert_called_once()

    def test_the_summary_follows_the_chat_of_the_newest_message(self):
        newest = {'relay_contact': CHAT, 'business_doctype': 'Customer', 'business_name': 'CUST-0001'}
        with patch.object(contact_summary, 'context', return_value=(None, None)) as context:
            reply_context.summary_of(CHAT, newest)
        context.assert_called_once_with(CHAT, ('Customer', 'CUST-0001'))

    def test_a_scoped_agent_cannot_read_another_chat(self):
        from test_mcp_scope import FakeSite
        with patch.object(scope, 'frappe', FakeSite()), patch('relay_core.business_access.candidates', return_value=[]):
            scope.require('reply_context', {'contact': CHAT})
            with self.assertRaises(frappe.PermissionError):
                scope.require('reply_context', {'contact': 'RELAY-CON-0000000002'})


if __name__ == '__main__':
    unittest.main()
