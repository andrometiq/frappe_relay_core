"""Chat summary roll-up: finished weeks into months and finished months into years once, summaries of summaries
only, late messages roll again, and the per-run call limit, oldest first."""
import datetime
import unittest
from unittest.mock import patch

import frappe
from frappe import _dict

from contact_summary_fakes import CHAT, KEY, FakeChat, Store, site
from relay_core.ai import contact_summary

DECEMBER_3 = datetime.date(2026, 12, 3)


def week(name, start, end, last, summary='- week line'):
    return _dict(name=name, relay_contact=CHAT, business_doctype=KEY[0], business_name=KEY[1], level='Week',
                 period_start=start, period_end=end, summary=summary, first_message=last, last_message=last,
                 message_count=3, channel='WhatsApp', company='Sim Company', status='Ready')


class RollTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.model = site(self, self.store)
        self.store.tables[contact_summary.PERIOD] += [
            week('W-1', datetime.date(2026, 11, 16), datetime.date(2026, 11, 22), 'RELAY-MSG-0000000010'),
            week('W-2', datetime.date(2026, 11, 23), datetime.date(2026, 11, 29), 'RELAY-MSG-0000000020'),
            week('W-3', datetime.date(2026, 11, 30), datetime.date(2026, 11, 30), 'RELAY-MSG-0000000030'),
            week('W-4', datetime.date(2026, 12, 1), datetime.date(2026, 12, 6), 'RELAY-MSG-0000000040')]

    def roll(self, today=DECEMBER_3, budget=None):
        FakeChat(self.store, today=today, budget=budget).roll('Model')

    def test_finished_weeks_roll_into_their_month_and_the_month_into_its_year_once(self):
        self.roll()
        self.assertEqual(self.model.kinds(), ['roll'] * 4, 'Three November weeks, then November into 2026')
        [month] = self.store.periods('Month')
        [year] = self.store.periods('Year')
        self.assertEqual((month.period_start, month.first_message, month.last_message, month.message_count,
                          month.status),
                         (datetime.date(2026, 11, 1), 'RELAY-MSG-0000000010', 'RELAY-MSG-0000000030', 9, 'Ready'))
        self.assertEqual([row.rolled_count for row in self.store.periods('Week')], [3, 3, 3, None])
        self.assertEqual((year.period_start, year.last_message), (datetime.date(2026, 1, 1), 'RELAY-MSG-0000000030'))
        prompt = self.model.prompts[0]
        self.assertEqual((prompt['parent_level'], prompt['child_summary'], prompt['limit']), ('Month', '- week line', 1200))
        self.assertNotIn('new_messages', prompt, 'A roll-up reads summaries, never raw messages')
        self.assertEqual(self.model.prompts[-1]['limit'], 1500)
        self.roll()
        self.assertEqual(len(self.model.prompts), 4, 'A second run makes no call')

    def test_the_current_week_and_month_do_not_roll(self):
        self.roll(today=datetime.date(2026, 11, 30))
        self.assertEqual([prompt['child_period']['period_start'] for prompt in self.model.prompts],
                         ['2026-11-16', '2026-11-23'])
        self.assertEqual(self.store.periods('Year'), [], 'November is not over yet')

    def test_a_month_rolls_into_its_year_on_the_first(self):
        self.roll(today=datetime.date(2026, 12, 1))
        self.assertEqual([prompt['parent_level'] for prompt in self.model.prompts], ['Month'] * 3 + ['Year'])
        self.assertEqual(self.store.periods('Year')[0].last_message, 'RELAY-MSG-0000000030')

    def test_a_late_message_rolls_its_week_again_and_adds_only_its_count(self):
        self.roll()
        self.store.periods('Week')[1].update(last_message='RELAY-MSG-0000000050', message_count=4)
        self.roll()
        self.assertEqual(self.model.kinds(), ['roll'] * 6, 'The late week, then its month into the year')
        prompt = self.model.prompts[4]
        self.assertEqual(prompt['child_period']['period_start'], '2026-11-23')
        self.assertIn('replace it, do not add it twice', prompt['instruction'])
        [month], [year] = self.store.periods('Month'), self.store.periods('Year')
        self.assertEqual((month.last_message, month.message_count, year.message_count), ('RELAY-MSG-0000000050', 10, 10))

    def test_a_late_message_in_an_older_week_never_hides_a_newer_week(self):
        weeks = self.store.periods('Week')
        self.roll(today=datetime.date(2026, 11, 24))
        weeks[1].update(last_message='RELAY-MSG-0000000025', message_count=4)
        weeks[0].update(last_message='RELAY-MSG-0000000050', message_count=4)
        self.roll(today=datetime.date(2026, 11, 30))
        self.assertEqual([prompt['child_period']['period_start'] for prompt in self.model.prompts],
                         ['2026-11-16', '2026-11-16', '2026-11-23'])
        self.assertEqual(self.store.periods('Month')[0].message_count, 8)

    def test_older_messages_folded_into_a_rolled_month_roll_it_again(self):
        self.roll()
        [month] = self.store.periods('Month')
        month.update(first_message='RELAY-MSG-0000000001', message_count=12)
        self.roll()
        self.assertEqual(self.model.kinds(), ['roll'] * 5)
        [year] = self.store.periods('Year')
        self.assertEqual((year.first_message, year.message_count), ('RELAY-MSG-0000000001', 12))

    def test_a_failed_roll_marks_the_parent_failed_and_keeps_its_cursor(self):
        self.model.mock.side_effect = ValueError('timeout')
        with self.assertRaises(ValueError):
            self.roll()
        [month] = self.store.periods('Month')
        self.assertEqual((month.status, month.get('last_message')), ('Failed', None))

    def test_the_call_limit_rolls_the_oldest_first(self):
        with self.assertRaises(contact_summary.BudgetSpent):
            self.roll(budget=1)
        self.assertEqual(self.model.prompts[0]['child_period']['period_start'], '2026-11-16')
        self.assertEqual(self.store.periods('Month')[0].last_message, 'RELAY-MSG-0000000010')
        self.assertEqual([row.rolled_count for row in self.store.periods('Week')], [3, None, None, None])


class QueueTests(unittest.TestCase):
    def stale(self, level, today):
        rows = {'Week': [_dict(contact='C-2', doctype='Customer', record='R-2', period_start=datetime.date(2026, 11, 23)),
                         _dict(contact='C-1', doctype='Customer', record='R-1', period_start=datetime.date(2026, 10, 26)),
                         _dict(contact='C-1', doctype='Customer', record='R-1', period_start=datetime.date(2026, 11, 2))],
                'Month': [_dict(contact='C-3', doctype='Customer', record='R-3', period_start=datetime.date(2026, 9, 1))]}
        return rows[level]

    def queue(self, limit):
        with patch.object(contact_summary, 'stale_rows', side_effect=self.stale), \
                patch.object(contact_summary, 'MAX_ROLLS_PER_RUN', limit), patch.object(frappe, 'enqueue') as enqueue:
            queued = contact_summary.queue_rolls(DECEMBER_3)
        return queued, [(call.kwargs['contact'], call.kwargs['limit']) for call in enqueue.call_args_list], enqueue

    def test_chats_with_the_oldest_stale_row_go_first_and_finished_months_count(self):
        queued, jobs, enqueue = self.queue(2000)
        self.assertEqual(jobs, [('C-3', 1), ('C-1', 4), ('C-2', 2)])
        self.assertEqual(queued, 7)
        self.assertTrue(all(call.kwargs['deduplicate'] and call.kwargs['queue'] == 'long'
                            for call in enqueue.call_args_list))

    def test_the_run_limit_leaves_the_newest_for_the_next_night(self):
        queued, jobs, _ = self.queue(3)
        self.assertEqual((queued, jobs), (3, [('C-3', 1), ('C-1', 2)]))

    def test_a_roll_job_stops_at_its_limit_without_failing(self):
        chat = FakeChat(Store())
        with patch.object(contact_summary, 'memory_model', return_value='Model'), \
                patch.object(contact_summary.ai_features, 'is_enabled', return_value=True), \
                patch.object(contact_summary, 'chat_lock') as lock, \
                patch.object(contact_summary, 'ContactSummary', return_value=chat) as summary, \
                patch.object(chat, 'roll', side_effect=contact_summary.BudgetSpent):
            contact_summary.roll(CHAT, *KEY, limit=3)
        self.assertEqual(summary.call_args.kwargs['budget'], 3)
        self.assertEqual(lock.call_args.kwargs['wait'], contact_summary.MODEL_TIMEOUT * 3, 'Waits for an update job')

    def test_a_busy_chat_skips_its_roll_without_failing_the_job(self):
        with patch.object(contact_summary, 'memory_model', return_value='Model'), \
                patch.object(contact_summary.ai_features, 'is_enabled', return_value=True), \
                patch.object(contact_summary, 'chat_lock', side_effect=contact_summary.LockError), \
                patch.object(frappe, 'logger', create=True) as logger, \
                patch.object(contact_summary, 'ContactSummary') as summary:
            contact_summary.roll(CHAT, *KEY, limit=3)
        summary.assert_not_called()
        logger.return_value.warning.assert_called_once()


if __name__ == '__main__':
    unittest.main()
