"""Chat summary backfill: System Manager only, a dry run that counts, one job chain at a time, the per-chat call
limit and resume, a rerun that makes no call, and each raw message read once."""
import datetime
import unittest
from unittest.mock import MagicMock, patch

import frappe
from frappe import _dict

from contact_summary_fakes import CHAT, KEY, FakeChat, Store, message, site
from relay_core.ai import contact_summary


def throw(message, exception=frappe.ValidationError):
    raise exception(message)


def chat_key(number):
    contact = f'RELAY-CON-{number:010d}'
    return contact, ('Relay Contact', contact)


class EntryPointTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(contact_summary.ai_features, 'is_enabled', return_value=True))
        self.only_for = self.enterContext(patch.object(frappe, 'only_for', create=True))
        self.enterContext(patch.object(frappe, 'throw', create=True, side_effect=throw))
        self.model = self.enterContext(patch.object(contact_summary, 'memory_model', return_value='Model'))
        self.chats = {chat_key(number): ('RELAY-MSG-0000000001', datetime.datetime(2026, 12, 1),
                                         f'RELAY-MSG-{number:010d}') for number in range(1, 62)}
        self.enterContext(patch.object(contact_summary, 'recent_chats', return_value=self.chats))
        done = chat_key(61)
        self.saved = {done: _dict(name='HEAD-61', backfilled_until='RELAY-MSG-0000000061'),
                      chat_key(1): _dict(name='HEAD-1', backfilled_until='')}
        self.enterContext(patch.object(contact_summary, 'head_rows', return_value=self.saved))
        self.enqueue = self.enterContext(patch.object(frappe, 'enqueue', create=True))
        self.database = self.enterContext(patch.object(frappe, 'db', MagicMock()))
        self.summary = self.enterContext(patch.object(contact_summary, 'ContactSummary'))
        self.summary.return_value.row = _dict()
        self.lock = self.enterContext(patch.object(contact_summary, 'chat_lock'))

    def test_only_a_system_manager_may_run_it_and_a_model_is_needed(self):
        self.only_for.side_effect = frappe.PermissionError
        with self.assertRaises(frappe.PermissionError):
            contact_summary.backfill(dry_run=0)
        self.only_for.side_effect = None
        self.model.return_value = None
        with self.assertRaises(frappe.ValidationError):
            contact_summary.backfill(dry_run=0)
        self.enqueue.assert_not_called()

    def test_ai_off_denies_it(self):
        with patch.object(contact_summary.ai_features, 'is_enabled', return_value=False), \
                self.assertRaises(frappe.PermissionError):
            contact_summary.backfill()

    def test_a_dry_run_counts_and_queues_nothing(self):
        with patch.object(contact_summary, 'estimate', return_value={'messages': 900, 'estimated_calls': 140}) as estimate:
            result = contact_summary.backfill(days=90)
        self.assertEqual(result, {'chats': 60, 'already_done': 1, 'messages': 900, 'estimated_calls': 140})
        self.assertEqual(len(estimate.call_args.args[0]), 60)
        self.enqueue.assert_not_called()
        self.database.set_value.assert_not_called()

    def test_a_real_run_marks_the_chats_queued_and_queues_one_job(self):
        with patch.object(contact_summary, 'is_job_enqueued', return_value=False):
            result = contact_summary.backfill(days=90, dry_run=0)
        self.assertEqual(result, {'chats': 60, 'already_done': 1, 'jobs': 1})
        self.enqueue.assert_called_once()
        kwargs = self.enqueue.call_args.kwargs
        self.assertEqual((kwargs['queue'], kwargs['deduplicate'], kwargs['job_id'], kwargs['step']),
                         ('long', True, contact_summary.BACKFILL_JOB + '-0', 0))
        self.assertNotIn('chats', kwargs, 'The chain reads its chats from the head rows')
        self.database.set_value.assert_called_once_with(contact_summary.DOCTYPE, 'HEAD-1', 'backfill_status', 'Queued',
                                                        update_modified=False)
        self.assertEqual(self.summary.return_value.save.call_count, 59)
        self.assertEqual(self.lock.call_count, 59, 'A new head row is only made under the chat lock')

    def test_a_real_run_while_a_chain_job_waits_queues_no_second_job(self):
        with patch.object(contact_summary, 'is_job_enqueued', side_effect=lambda job: job.endswith('-1')):
            result = contact_summary.backfill(days=90, dry_run=0)
        self.assertEqual(result['jobs'], 0)
        self.enqueue.assert_not_called()
        self.assertEqual(self.summary.return_value.save.call_count, 59, 'The running chain picks the chats up')

    def test_a_limit_takes_the_newest_chats(self):
        with patch.object(contact_summary, 'mark_queued') as mark, \
                patch.object(contact_summary, 'is_job_enqueued', return_value=False):
            contact_summary.backfill(days=90, dry_run=0, limit=2)
        self.assertEqual([call.args[:2] for call in mark.call_args_list], [chat_key(60), chat_key(59)])


class ChatBackfillTests(unittest.TestCase):
    MONTHS = (datetime.date(2026, 9, 10), datetime.date(2026, 10, 14), datetime.date(2026, 11, 5),
              datetime.date(2026, 11, 25), datetime.date(2026, 11, 30), datetime.date(2026, 12, 2))

    def setUp(self):
        self.store = Store()
        self.model = site(self, self.store)
        self.store.tables[contact_summary.MESSAGE] += [
            message(index * 10 + number, day, 'Incoming' if number % 2 else 'Outgoing')
            for index, day in enumerate(self.MONTHS) for number in range(1, 4)]

    def backfill(self, budget=None):
        return FakeChat(self.store, budget=budget).backfill('Model')

    def test_every_layer_is_built_and_each_raw_message_is_read_once(self):
        self.assertEqual(self.backfill(), 'Done')
        raw = [prompt for prompt in self.model.prompts if prompt['instruction'] == contact_summary.SEGMENT_PROMPT]
        self.assertEqual(sum(len(prompt['new_messages']) for prompt in raw), 18)
        self.assertEqual([(prompt['level'], prompt['period_start']) for prompt in raw],
                         [('Month', '2026-09-01'), ('Month', '2026-10-01'), ('Month', '2026-11-01'),
                          ('Week', '2026-11-23'), ('Week', '2026-11-30'), ('Week', '2026-12-01')])
        self.assertEqual(self.model.kinds().count('week'), 1, 'One call fills facts, open requests and mood')
        self.assertEqual(self.model.kinds().count('roll'), 5, 'Two November weeks, then three months into 2026')
        head = FakeChat(self.store).row
        self.assertEqual((head.backfill_status, head.backfilled_until, head.mood, head.last_message),
                         ('Done', 'RELAY-MSG-0000000053', 'Annoyed', 'RELAY-MSG-0000000053'))
        self.assertEqual(self.store.periods('Month')[2].last_message, 'RELAY-MSG-0000000043')
        self.assertEqual(self.store.periods('Year')[0].last_message, 'RELAY-MSG-0000000043')

    def test_a_rerun_after_done_makes_no_call(self):
        self.backfill()
        calls = len(self.model.prompts)
        self.assertEqual(self.backfill(), 'Done')
        self.assertEqual(len(self.model.prompts), calls)

    def test_the_call_limit_saves_partial_and_a_new_job_resumes_without_repeating(self):
        self.backfill()
        expected = len(self.model.prompts)
        self.store.tables[contact_summary.PERIOD].clear()
        self.store.tables[contact_summary.DOCTYPE].clear()
        self.model.prompts.clear()
        statuses = []
        while not statuses or statuses[-1] == 'Partial':
            statuses.append(self.backfill(budget=4))
        self.assertEqual(statuses, ['Partial', 'Partial', 'Done'], '12 calls in jobs of at most 4')
        self.assertEqual(len(self.model.prompts), expected)

    def test_older_messages_of_a_row_made_before_the_backfill_are_folded(self):
        self.store.tables[contact_summary.MESSAGE] += [message(60 + number, datetime.date(2026, 10, 15))
                                                       for number in range(1, 4)]
        october = _dict(name='MEM-OCT', relay_contact=CHAT, business_doctype=KEY[0], business_name=KEY[1],
                        level='Month', period_start=datetime.date(2026, 10, 1), period_end=datetime.date(2026, 10, 31),
                        summary='- 15 Oct: order', first_message='RELAY-MSG-0000000061',
                        last_message='RELAY-MSG-0000000063', message_count=3, rolled_count=3, status='Ready')
        self.store.tables[contact_summary.PERIOD].append(october)
        self.assertEqual(self.backfill(), 'Done')
        raw = [prompt for prompt in self.model.prompts if prompt['period_start'] == '2026-10-01'
               and prompt['instruction'] == contact_summary.SEGMENT_PROMPT]
        self.assertEqual([len(prompt['new_messages']) for prompt in raw], [3], 'The 14 Oct messages, read once')
        self.assertEqual((october.first_message, october.last_message, october.message_count),
                         ('RELAY-MSG-0000000011', 'RELAY-MSG-0000000063', 6))
        self.assertIn('2026-10-01', [prompt['child_period']['period_start'] for prompt in self.model.prompts
                                     if prompt['instruction'] == contact_summary.ROLL_PROMPT],
                      'October rolls into the year again')

    def test_the_head_cursor_of_a_chat_with_facts_moves_to_the_newest_message(self):
        self.store.tables[contact_summary.DOCTYPE].append(_dict(
            name=CHAT, relay_contact=CHAT, business_doctype=KEY[0], business_name=KEY[1], facts='Speaks Tamil',
            mood='Positive', last_message='RELAY-MSG-0000000011', message_count=1))
        self.assertEqual(self.backfill(), 'Done')
        [head] = [prompt for prompt in self.model.prompts if prompt['instruction'] == contact_summary.WEEK_PROMPT]
        self.assertEqual((head['previous']['facts'], head['previous']['mood']), (['Speaks Tamil'], 'positive'))
        self.assertEqual(FakeChat(self.store).row.last_message, 'RELAY-MSG-0000000053')

    def test_a_failed_call_stops_the_chat_and_keeps_the_cursors(self):
        self.model.mock.side_effect = ValueError('provider down')
        self.assertEqual(self.backfill(), 'Failed')
        head = FakeChat(self.store).row
        self.assertEqual((head.backfill_status, head.backfill_error, head.get('backfilled_until')),
                         ('Failed', 'provider down', None))
        self.assertEqual([row.status for row in self.store.periods()], ['Failed'])


class MarkQueuedTests(unittest.TestCase):
    def setUp(self):
        self.database = self.enterContext(patch.object(frappe, 'db', MagicMock()))
        self.lock = self.enterContext(patch.object(contact_summary, 'chat_lock'))
        self.summary = self.enterContext(patch.object(contact_summary, 'ContactSummary'))

    def test_a_known_row_gets_only_its_status_without_a_document_save(self):
        contact_summary.mark_queued(CHAT, KEY, 'HEAD-1')
        self.database.set_value.assert_called_once_with(contact_summary.DOCTYPE, 'HEAD-1', 'backfill_status', 'Queued',
                                                        update_modified=False)
        self.lock.assert_not_called()

    def test_a_row_made_meanwhile_is_read_again_under_the_lock(self):
        self.summary.return_value.row = _dict(name='HEAD-2')
        contact_summary.mark_queued(CHAT, KEY, None)
        self.summary.return_value.save.assert_not_called()
        self.database.set_value.assert_called_once_with(contact_summary.DOCTYPE, 'HEAD-2', 'backfill_status', 'Queued',
                                                        update_modified=False)

    def test_a_busy_chat_is_left_for_its_running_job(self):
        self.lock.side_effect = contact_summary.LockError
        contact_summary.mark_queued(CHAT, KEY, None)
        self.summary.assert_not_called()
        self.database.set_value.assert_not_called()


def head(number, status='Queued'):
    contact, key = chat_key(number)
    return _dict(name=f'HEAD-{number}', relay_contact=contact, business_doctype=key[0], business_name=key[1],
                 backfill_status=status)


class BackfillJobTests(unittest.TestCase):
    """The chain job reads the next Queued or Partial head row after each chat, so the rows stand in for the DB."""

    def setUp(self):
        self.enterContext(patch.object(contact_summary, 'memory_model', return_value='Model'))
        self.enterContext(patch.object(contact_summary.ai_features, 'is_enabled', return_value=True))
        self.lock = self.enterContext(patch.object(contact_summary, 'chat_lock'))
        self.enqueue = self.enterContext(patch.object(frappe, 'enqueue', create=True))
        self.running = self.enterContext(patch.object(contact_summary, 'is_job_enqueued', return_value=False))
        self.heads = [head(1), head(2)]
        self.enterContext(patch.object(frappe, 'get_all', create=True, side_effect=self.pending))
        self.results = {}
        self.summary = self.enterContext(patch.object(contact_summary, 'ContactSummary', side_effect=self.chat))
        self.ran = []

    def pending(self, doctype, filters, fields, order_by, limit):
        skipped = filters.get('name', ['not in', []])[1]
        rows = sorted((row for row in self.heads if row.backfill_status in filters['backfill_status'][1]
                       and row.name not in skipped), key=lambda row: row.name)
        return rows[:limit]

    def chat(self, contact, key, budget=None):
        row = next(row for row in self.heads if row.relay_contact == contact)

        def backfill(model):
            self.ran.append(row.name)
            row.backfill_status = self.results.get(row.name, ['Done']).pop(0)
            return row.backfill_status
        return MagicMock(**{'backfill.side_effect': backfill})

    def test_chats_run_one_at_a_time_and_a_partial_chat_continues_in_the_same_job(self):
        self.results = {'HEAD-1': ['Partial', 'Partial', 'Done']}
        contact_summary.backfill_chats()
        self.assertEqual(self.ran, ['HEAD-1', 'HEAD-1', 'HEAD-1', 'HEAD-2'])
        self.assertEqual(self.summary.call_args.kwargs['budget'], contact_summary.MAX_BACKFILL_CALLS_PER_CHAT)
        self.enqueue.assert_not_called()

    def test_after_its_time_the_job_queues_the_next_one_under_the_other_id(self):
        clock = iter([0, 1, contact_summary.BACKFILL_SECONDS + 1])
        with patch.object(contact_summary.time, 'monotonic', side_effect=lambda: next(clock)):
            contact_summary.backfill_chats(step=4)
        self.assertEqual(self.ran, ['HEAD-1'])
        self.enqueue.assert_called_once()
        kwargs = self.enqueue.call_args.kwargs
        self.assertEqual((kwargs['job_id'], kwargs['step'], kwargs['deduplicate']),
                         (contact_summary.BACKFILL_JOB + '-1', 5, True))
        self.running.assert_not_called()

    def test_a_busy_chat_is_skipped_and_the_rest_still_run(self):
        self.lock.side_effect = [contact_summary.LockError, MagicMock()]
        with patch.object(frappe, 'logger', create=True):
            contact_summary.backfill_chats()
        self.assertEqual(self.ran, ['HEAD-2'])
        self.assertEqual(self.heads[0].backfill_status, 'Queued', 'The next start of the chain retries it')
        self.enqueue.assert_not_called()

    def test_a_job_queued_before_the_chain_only_starts_the_chain(self):
        contact_summary.backfill_chats(chats=[[CHAT, *KEY]], part=2)
        self.assertEqual(self.ran, [])
        self.assertEqual(self.enqueue.call_args.kwargs['job_id'], contact_summary.BACKFILL_JOB + '-0')


class ResumeTests(unittest.TestCase):
    def setUp(self):
        self.database = self.enterContext(patch.object(frappe, 'db', MagicMock()))
        self.enqueue = self.enterContext(patch.object(frappe, 'enqueue', create=True))
        self.running = self.enterContext(patch.object(contact_summary, 'is_job_enqueued', return_value=False))

    def test_waiting_chats_without_a_chain_job_restart_the_chain(self):
        self.database.exists.return_value = 'HEAD-1'
        contact_summary.resume_backfill()
        self.assertEqual(self.database.exists.call_args.args[1],
                         {'backfill_status': ['in', contact_summary.BACKFILL_PENDING]})
        self.assertEqual(self.enqueue.call_args.kwargs['job_id'], contact_summary.BACKFILL_JOB + '-0')

    def test_a_queued_or_running_chain_job_is_left_alone(self):
        self.database.exists.return_value = 'HEAD-1'
        for slot in (0, 1):
            self.running.side_effect = lambda job, slot=slot: job == f'{contact_summary.BACKFILL_JOB}-{slot}'
            contact_summary.resume_backfill()
        self.enqueue.assert_not_called()

    def test_no_waiting_chat_queues_nothing(self):
        self.database.exists.return_value = None
        contact_summary.resume_backfill()
        self.enqueue.assert_not_called()


if __name__ == '__main__':
    unittest.main()
