"""Chat summaries: the week fold (only chats with new incoming messages cost a call, at most two calls, segments by
week and month end, left-out messages, fail-soft), trimming, the reply_context layers and the Relay AI prompt lines.
test_ai_contact_summary_rollup.py covers the roll-up, test_ai_contact_summary_backfill.py the backfill and
integration_contact_summary_site.py the database queries."""
import datetime
import unittest
from unittest.mock import MagicMock, patch

import frappe
from frappe import _dict

from contact_summary_fakes import CHAT, KEY, TODAY, FakeChat, Store, message, site
from relay_core import reply_context
from relay_core.ai import contact_summary
from relay_core.mcp_tools import scope

MONDAY = datetime.date(2026, 11, 30)
WEDNESDAY = datetime.date(2026, 12, 2)
LAST_WEEK = datetime.date(2026, 11, 25)
WEEK_ANSWER = {'week': '- 02 Dec: asked for the ledger; sent.', 'facts': ['Call me Ram'],
               'open_requests': ['Rates for the new range'], 'mood': 'annoyed', 'mood_reason': 'The order is late twice.'}


class WeekFoldTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.model = site(self, self.store)

    def chat(self, *messages, head=None):
        self.store.tables[contact_summary.MESSAGE] += messages
        if head:
            self.store.tables[contact_summary.DOCTYPE].append(_dict(name=CHAT, relay_contact=CHAT,
                                                                    business_doctype=KEY[0], business_name=KEY[1], **head))
        return FakeChat(self.store)

    def test_no_new_messages_or_only_outgoing_ones_cost_no_call(self):
        self.chat(message(1, WEDNESDAY), message(2, WEDNESDAY, 'Outgoing'),
                  head={'last_message': 'RELAY-MSG-0000000001'}).update('Model')
        self.assertEqual(self.model.prompts, [])
        self.assertEqual(self.store.periods(), [])

    def test_one_segment_costs_one_call_and_updates_the_week_and_head_rows(self):
        chat = self.chat(message(1, WEDNESDAY), message(2, WEDNESDAY, 'Outgoing', 'Sent'), message(3, WEDNESDAY),
                         head={'last_message': '', 'facts': 'Speaks Tamil', 'message_count': 4})
        chat.update('Model')
        self.assertEqual(self.model.kinds(), ['week'])
        prompt = self.model.prompts[0]
        self.assertEqual((prompt['period_start'], prompt['period_end'], prompt['limit']), ('2026-12-01', '2026-12-06', 800))
        self.assertEqual(prompt['previous']['facts'], ['Speaks Tamil'])
        self.assertEqual(len(prompt['new_messages']), 3)
        self.assertFalse(prompt['older_new_messages_left_out'])
        self.assertIn('Never invent', prompt['instruction'])
        [week] = self.store.periods('Week')
        self.assertEqual((week.period_start, week.last_message, week.message_count, week.status, week.company),
                         (datetime.date(2026, 12, 1), 'RELAY-MSG-0000000003', 3, 'Ready', 'Sim Company'))
        self.assertTrue(week.summary.startswith('- week of 2026-12-01'))
        self.assertEqual((chat.row.last_message, chat.row.message_count, chat.row.mood, chat.row.facts, chat.row.status),
                         ('RELAY-MSG-0000000003', 7, 'Annoyed', 'Call me Ram', 'Ready'))

    def test_a_month_end_splits_one_week_into_two_segments_with_two_calls(self):
        self.chat(message(1, MONDAY), message(2, WEDNESDAY)).update('Model')
        self.assertEqual(self.model.kinds(), ['segment', 'week'])
        weeks = self.store.periods('Week')
        self.assertEqual([(row.period_start, row.period_end, row.last_message) for row in weeks],
                         [(MONDAY, MONDAY, 'RELAY-MSG-0000000001'),
                          (datetime.date(2026, 12, 1), datetime.date(2026, 12, 6), 'RELAY-MSG-0000000002')])
        self.assertFalse(self.model.prompts[1]['older_new_messages_left_out'])

    def test_messages_older_than_two_segments_are_left_out_and_the_model_is_told(self):
        chat = self.chat(message(1, datetime.date(2026, 11, 18)), message(2, LAST_WEEK), message(3, WEDNESDAY),
                         head={'last_message': 'RELAY-MSG-0000000000'})
        chat.update('Model')
        self.assertEqual(self.model.kinds(), ['segment', 'week'])
        self.assertTrue(self.model.prompts[1]['older_new_messages_left_out'])
        self.assertEqual([row.period_start for row in self.store.periods('Week')],
                         [datetime.date(2026, 11, 23), datetime.date(2026, 12, 1)])
        self.assertEqual(chat.row.last_message, 'RELAY-MSG-0000000003')

    def test_the_first_fold_of_a_chat_reads_only_this_and_last_week(self):
        chat = self.chat(message(1, datetime.date(2026, 10, 7)), message(2, LAST_WEEK), message(3, WEDNESDAY))
        chat.update('Model')
        self.assertEqual([row.period_start for row in self.store.periods('Week')],
                         [datetime.date(2026, 11, 23), datetime.date(2026, 12, 1)])
        self.assertFalse(self.model.prompts[1]['older_new_messages_left_out'], 'The backfill owns October')
        self.assertEqual(chat.row.last_message, 'RELAY-MSG-0000000003')

    def test_a_cut_fold_keeps_the_first_covered_message_for_the_backfill(self):
        inbox = [message(number, WEDNESDAY) for number in range(1, contact_summary.MAX_NEW_MESSAGES + 6)]
        self.chat(*inbox).update('Model')
        [week] = self.store.periods('Week')
        self.assertEqual((week.first_message, week.last_message, week.message_count),
                         (inbox[5].name, inbox[-1].name, contact_summary.MAX_NEW_MESSAGES))

    def test_the_input_is_capped_to_the_newest_messages(self):
        inbox = [message(number, WEDNESDAY) for number in range(1, contact_summary.MAX_NEW_MESSAGES + 6)]
        chat = self.chat(*inbox)
        chat.update('Model')
        prompt = self.model.prompts[-1]
        self.assertEqual(len(prompt['new_messages']), contact_summary.MAX_NEW_MESSAGES)
        self.assertTrue(prompt['older_new_messages_left_out'])
        self.assertEqual(chat.row.last_message, inbox[-1].name)

    def test_a_failed_call_marks_the_rows_failed_and_moves_no_cursor(self):
        self.model.mock.side_effect = ValueError('AI Model failed')
        chat = self.chat(message(1, WEDNESDAY), head={'last_message': '', 'mood': 'Positive'})
        chat.update('Model')
        self.assertEqual((chat.row.status, chat.row.error, chat.row.mood, chat.row.last_message),
                         ('Failed', 'AI Model failed', 'Positive', ''))
        [week] = self.store.periods('Week')
        self.assertEqual((week.status, week.get('summary'), week.get('last_message')), ('Failed', None, None))

    def test_an_invalid_mood_is_refused(self):
        self.model.mock.side_effect = None
        self.model.mock.return_value = {**WEEK_ANSWER, 'mood': 'furious'}
        chat = self.chat(message(1, WEDNESDAY))
        chat.update('Model')
        self.assertEqual(chat.row.status, 'Failed')
        self.assertFalse(chat.row.get('mood'))

    def test_a_retry_folds_only_the_segment_that_failed(self):
        calls = []

        def flaky(model, prompt, **kwargs):
            calls.append(prompt)
            if len(calls) == 2:
                raise ValueError('timeout')
            return self.model.answer(model, prompt, **kwargs)
        self.model.mock.side_effect = flaky
        chat = self.chat(message(1, MONDAY), message(2, WEDNESDAY))
        chat.update('Model')
        self.assertEqual(chat.row.status, 'Failed')
        FakeChat(self.store).update('Model')
        self.assertEqual(len(calls), 3, 'The November segment is covered by its own cursor')
        self.assertEqual(self.store.periods('Week')[0].message_count, 1)


class CheckedTests(unittest.TestCase):
    def test_every_mood_is_saved_capitalised(self):
        for mood in (*contact_summary.MOODS, 'Annoyed '):
            fields = contact_summary.checked({**WEEK_ANSWER, 'mood': mood}, 'week', 800, head=True)
            self.assertEqual(fields['mood'], mood.strip().capitalize())

    def test_oversized_answers_are_trimmed_to_their_limits(self):
        words = 'அவர் ஆர்டர் ' * 400
        fields = contact_summary.checked({**WEEK_ANSWER, 'week': words, 'facts': [words] * 15,
                                          'open_requests': ['Rates', '  '], 'mood_reason': words}, 'week', 800, head=True)
        self.assertLessEqual(len(fields['week']), 800)
        self.assertTrue(fields['week'].endswith('…'))
        facts = fields['facts'].splitlines()
        self.assertEqual(len(facts), contact_summary.MAX_ITEMS)
        self.assertTrue(all(len(fact) <= contact_summary.MAX_ITEM_LENGTH for fact in facts))
        self.assertEqual(fields['open_requests'], 'Rates')
        self.assertLessEqual(len(fields['mood_reason']), contact_summary.MAX_REASON_LENGTH)
        for level, size in contact_summary.LIMITS.items():
            self.assertLessEqual(len(contact_summary.checked({'summary': words}, 'summary', size)['summary']), size, level)

    def test_a_wrong_type_is_refused(self):
        for value in ({**WEEK_ANSWER, 'week': ['a list']}, {**WEEK_ANSWER, 'facts': 'not a list'},
                      {**WEEK_ANSWER, 'open_requests': [3]}, {**WEEK_ANSWER, 'mood_reason': 5},
                      {**WEEK_ANSWER, 'mood': None}, ['not', 'a dict']):
            with self.assertRaises(contact_summary.SummaryError):
                contact_summary.checked(value, 'week', 800, head=True)
        with self.assertRaises(contact_summary.SummaryError):
            contact_summary.checked({'summary': 5}, 'summary', 1200)

    def test_the_newest_end_is_kept_when_cut_from_the_front(self):
        kept = contact_summary.cut('old ' * 600 + 'newest line', 100, keep_end=True)
        self.assertLessEqual(len(kept), 100)
        self.assertTrue(kept.startswith('…old') and kept.endswith('newest line'))

    def test_weeks_start_on_monday_and_stop_at_the_month_end(self):
        self.assertEqual(contact_summary.period('Week', WEDNESDAY), (datetime.date(2026, 12, 1), datetime.date(2026, 12, 6)))
        self.assertEqual(contact_summary.period('Week', MONDAY), (MONDAY, MONDAY))
        self.assertEqual(contact_summary.period('Month', MONDAY), (datetime.date(2026, 11, 1), MONDAY))
        self.assertEqual(contact_summary.period('Year', MONDAY), (datetime.date(2026, 1, 1), datetime.date(2026, 12, 31)))


def period_row(name, level, start, end, summary, last, channel='WhatsApp', company='Sim Company'):
    return _dict(name=name, relay_contact=CHAT, business_doctype=KEY[0], business_name=KEY[1], level=level,
                 period_start=start, period_end=end, summary=summary, last_message=last, message_count=2,
                 channel=channel, company=company, status='Ready')


class LayerTests(unittest.TestCase):
    HEAD = _dict(name=CHAT, relay_contact=CHAT, business_doctype=KEY[0], business_name=KEY[1], facts='Call me Ram',
                 open_requests='', mood='Annoyed', mood_reason='Late order', last_message='RELAY-MSG-0000000009',
                 summarised_at=datetime.datetime(2026, 12, 3, 9), status='Failed')

    def setUp(self):
        self.store = Store()
        self.model = site(self, self.store)
        self.store.tables[contact_summary.DOCTYPE].append(_dict(self.HEAD))
        self.store.tables[contact_summary.PERIOD] += [
            period_row('MEM-Y', 'Year', datetime.date(2026, 1, 1), datetime.date(2026, 12, 31), '- Mar: SO-0001', 'RELAY-MSG-0000000003'),
            period_row('MEM-OCT', 'Month', datetime.date(2026, 10, 1), datetime.date(2026, 10, 31), '- 12 Oct: SO-0001', 'RELAY-MSG-0000000003'),
            period_row('MEM-NOV', 'Month', datetime.date(2026, 11, 1), datetime.date(2026, 11, 30), '- 25 Nov: rates', 'RELAY-MSG-0000000005'),
            period_row('MEM-DEC', 'Month', datetime.date(2026, 12, 1), datetime.date(2026, 12, 31), '', ''),
            period_row('MEM-W1', 'Week', datetime.date(2026, 11, 23), datetime.date(2026, 11, 29), '- 25 Nov: rates', 'RELAY-MSG-0000000005'),
            period_row('MEM-W2', 'Week', MONDAY, MONDAY, '- 30 Nov: asked again', 'RELAY-MSG-0000000006'),
            period_row('MEM-W3', 'Week', datetime.date(2026, 12, 1), datetime.date(2026, 12, 6), '- 02 Dec: ledger', 'RELAY-MSG-0000000009')]
        self.store.tables[contact_summary.MESSAGE] += [message(number, WEDNESDAY) for number in range(9, 12)]

    def context(self, readable=True, enabled=True):
        with patch.object(contact_summary.ai_features, 'is_enabled', return_value=enabled), \
                patch.object(contact_summary, 'is_readable', return_value=readable) as check:
            return contact_summary.context(CHAT, KEY, TODAY), check

    def test_the_legacy_and_layered_fields_are_both_there(self):
        (summary, mood), check = self.context()
        check.assert_called_once_with(CHAT, KEY, 'RELAY-MSG-0000000009')
        for key in ('as_of', 'covers_until', 'this_week', 'last_week', 'earlier', 'facts', 'open_requests',
                    'this_month', 'older', 'unsummarised'):
            self.assertIn(key, summary)
        self.assertEqual(summary['this_week'], '- 30 Nov: asked again\n- 02 Dec: ledger')
        self.assertEqual(summary['last_week'], '- 25 Nov: rates')
        self.assertEqual(summary['earlier'], summary['this_month']['text'])
        self.assertEqual(summary['this_month'], {'period_start': '2026-12-01', 'period_end': '2026-12-31', 'text': ''})
        self.assertEqual(summary['older'], {'months': 2, 'years': 1, 'read_with': 'memory_read'})
        self.assertEqual(summary['unsummarised'], 2)
        self.assertEqual(summary['covers_until'], 'RELAY-MSG-0000000009')
        self.assertEqual((summary['facts'], summary['open_requests']), (['Call me Ram'], []))
        self.assertEqual((mood['mood'], mood['reason'], mood['covers_until']), ('annoyed', 'Late order', 'RELAY-MSG-0000000009'))

    def test_the_text_stays_within_its_limits(self):
        for row in self.store.tables[contact_summary.PERIOD]:
            row.summary = 'x ' * 2000
        (summary, _), _ = self.context()
        self.assertLessEqual(len(summary['this_week']), 1600)
        self.assertLessEqual(len(summary['last_week']), 800)
        self.assertLessEqual(len(summary['earlier']), 1200)

    def test_a_chat_without_period_rows_still_gives_facts_and_mood(self):
        self.store.tables[contact_summary.PERIOD].clear()
        (summary, mood), _ = self.context()
        self.assertEqual((summary['this_week'], summary['last_week'], summary['earlier']), ('', '', ''))
        self.assertEqual((summary['facts'], mood['mood']), (['Call me Ram'], 'annoyed'))

    def test_an_unreadable_message_or_ai_off_hides_everything(self):
        self.assertEqual(self.context(readable=False)[0], (None, None))
        self.assertEqual(self.context(enabled=False)[0], (None, None))

    def test_the_relay_ai_lines_are_oldest_first_and_list_the_rows_used(self):
        lines, names = FakeChat(self.store).prompt('Sim Company')
        self.assertEqual(lines[0], 'Last week (2026-11-23 to 2026-11-29)')
        self.assertLess(lines.index('This week (2026-11-30 to 2026-12-06)'), lines.index('Customer facts'))
        self.assertEqual(lines[-1], 'Mood: annoyed (Late order)')
        self.assertEqual(names, ['MEM-DEC', 'MEM-W1', 'MEM-W2', 'MEM-W3'])

    def test_the_delivery_hash_keeps_folds_of_newer_messages_and_a_new_day(self):
        names = FakeChat(self.store).prompt('Sim Company')[1]
        first = FakeChat(self.store).memory_hash(names)
        rows = {row.name: row for row in self.store.tables[contact_summary.PERIOD]}
        rows['MEM-W3'].update(summary='- 02 Dec: ledger\n- 03 Dec: paid', last_message='RELAY-MSG-0000000011')
        self.store.tables[contact_summary.DOCTYPE][0].update(last_message='RELAY-MSG-0000000011', mood='Positive')
        self.assertEqual(FakeChat(self.store, today=datetime.date(2026, 12, 7)).memory_hash(names), first)
        rows['MEM-W2'].first_message = 'RELAY-MSG-0000000001'
        self.assertNotEqual(FakeChat(self.store).memory_hash(names), first, 'The backfill folded older messages')
        rows['MEM-W2'].first_message = None
        self.store.tables[contact_summary.PERIOD].remove(rows['MEM-W1'])
        self.assertNotEqual(FakeChat(self.store).memory_hash(names), first, 'A used row is gone')

    def test_another_company_on_a_summarised_channel_drops_the_summary(self):
        with patch.object(frappe, 'get_cached_value', return_value='Other Company'):
            self.assertEqual(FakeChat(self.store).prompt('Sim Company'), ([], []))

    def test_the_read_check_and_company_guard_cover_period_rows_past_the_head_cursor(self):
        self.store.tables[contact_summary.PERIOD][-1].last_message = 'RELAY-MSG-0000000011'
        (summary, mood), check = self.context()
        check.assert_called_once_with(CHAT, KEY, 'RELAY-MSG-0000000011')
        self.assertEqual((summary['covers_until'], mood['covers_until']), ('RELAY-MSG-0000000011', 'RELAY-MSG-0000000009'))
        self.store.tables[contact_summary.MESSAGE][-1].channel = 'CH-2'
        with patch.object(frappe, 'get_cached_value', side_effect=lambda doctype, name, field:
                          'Other Company' if name == 'CH-2' else 'Sim Company'):
            self.assertEqual(FakeChat(self.store).prompt('Sim Company'), ([], []))

    def test_a_long_wait_queues_one_update(self):
        self.store.tables[contact_summary.MESSAGE] += [message(number, WEDNESDAY) for number in range(12, 60)]
        with patch.object(contact_summary, 'memory_model', return_value='Model'), \
                patch.object(contact_summary, 'ContactSummary', lambda contact, key: FakeChat(self.store)), \
                patch.object(contact_summary, 'queue_update') as queue:
            lines, names, digest = contact_summary.prompt_block(CHAT, KEY, 'Sim Company')
        queue.assert_called_once_with(CHAT, KEY)
        self.assertTrue(lines)
        self.assertEqual(digest, FakeChat(self.store).memory_hash(names))


class PeriodRowsTests(unittest.TestCase):
    OTHER = 'RELAY-CON-0000000002'
    RECORD = ('Customer', 'CUST-0001')

    def setUp(self):
        self.store = Store()
        site(self, self.store)
        self.enabled = self.enterContext(patch.object(contact_summary.ai_features, 'is_enabled', return_value=True))
        self.readable = self.enterContext(patch.object(contact_summary, 'is_readable', return_value=True))
        for contact in (CHAT, self.OTHER):
            self.store.tables[contact_summary.DOCTYPE].append(_dict(
                name=contact, relay_contact=contact, business_doctype=self.RECORD[0], business_name=self.RECORD[1],
                last_message='RELAY-MSG-0000000009'))
            for month in range(1, 11):
                start = datetime.date(2026, month, 1)
                self.store.tables[contact_summary.PERIOD].append(_dict(
                    period_row(f'MEM-{contact[-1]}-{month:02d}', 'Month', start, contact_summary.period('Month', start)[1],
                               f'- {month:02d}: order', 'RELAY-MSG-0000000009'),
                    relay_contact=contact, business_doctype=self.RECORD[0], business_name=self.RECORD[1]))
        self.store.tables[contact_summary.PERIOD][0].status = 'Failed'
        self.store.tables[contact_summary.PERIOD].append(_dict(
            period_row('MEM-W', 'Week', datetime.date(2026, 11, 23), datetime.date(2026, 11, 29), '- 25 Nov', 'RELAY-MSG-0000000009'),
            business_doctype=self.RECORD[0], business_name=self.RECORD[1]))

    def contact_page(self, **arguments):
        newest = [{'relay_contact': CHAT, 'business_doctype': self.RECORD[0], 'business_name': self.RECORD[1]}]
        query = MagicMock()
        query.orderby.return_value = query
        query.run.return_value = newest
        builder = MagicMock(**{'get_query.return_value': query})
        with patch('relay_core.permissions.readable_contact') as readable, \
                patch.object(contact_summary, 'timeline_time'), patch.object(frappe, 'qb', builder, create=True):
            page = contact_summary.period_rows(contact=CHAT, **arguments)
        readable.assert_called_once_with(CHAT)
        self.assertIs(builder.get_query.call_args.kwargs['ignore_permissions'], False)
        return page

    def test_one_chat_pages_newest_first_with_next_and_total(self):
        first = self.contact_page(limit=4)
        self.assertEqual([str(row.period_start) for row in first['items']],
                         ['2026-10-01', '2026-09-01', '2026-08-01', '2026-07-01'])
        self.assertEqual((first['next'], first['total']), ('2026-06-02', 9), 'Failed rows are left out')
        self.assertEqual(first['items'][0].contact, CHAT)
        second = self.contact_page(limit=4, before=first['next'])
        self.assertEqual(str(second['items'][0].period_start), '2026-06-01')
        last = self.contact_page(limit=4, before='2026-03-01')
        self.assertEqual(([str(row.period_start) for row in last['items']], last['next']), (['2026-02-01'], None))
        self.readable.assert_called_with(CHAT, self.RECORD, 'RELAY-MSG-0000000009')

    def test_day_is_read_as_week(self):
        page = self.contact_page(level='day')
        self.assertEqual([row.level for row in page['items']], ['Week'])

    def test_a_chat_the_user_cannot_read_in_full_gives_nothing(self):
        self.readable.return_value = False
        self.assertEqual(self.contact_page(), {'items': [], 'next': None, 'total': 0})

    def test_ai_off_or_no_target_is_refused(self):
        with patch.object(frappe, 'throw', create=True, side_effect=lambda message, exception=frappe.ValidationError:
                          (_ for _ in ()).throw(exception(message))):
            with self.assertRaisesRegex(frappe.ValidationError, 'Give contact'):
                contact_summary.period_rows()
            self.enabled.return_value = False
            with self.assertRaises(frappe.PermissionError):
                self.contact_page()

    def record_page(self, admin=True, **arguments):
        with patch('relay_core.business_inbox.check_type'), patch('relay_core.business_access.business_document'), \
                patch('relay_core.permissions.can_admin_ai', return_value=admin), \
                patch.object(frappe, 'throw', create=True, side_effect=lambda message, exception: (_ for _ in ()).throw(exception(message))):
            return contact_summary.period_rows(record_doctype=self.RECORD[0], record_name=self.RECORD[1], **arguments)

    def test_a_record_reads_only_readable_chats_and_a_page_never_splits_a_period(self):
        self.readable.side_effect = lambda contact, key, last: contact == CHAT
        page = self.record_page(limit=12)
        self.assertEqual({row.contact for row in page['items']}, {CHAT})
        self.assertEqual(page['total'], 9)
        self.readable.side_effect = None
        page = self.record_page(limit=3)
        self.assertEqual([(str(row.period_start), row.contact[-1]) for row in page['items']],
                         [('2026-10-01', '2'), ('2026-10-01', '1')])
        self.assertEqual((page['next'], page['total']), ('2026-09-02', 19))
        page = self.record_page(limit=1)
        self.assertEqual((len(page['items']), page['next']), (2, '2026-10-01'))

    def test_a_record_needs_a_manager_or_ai_admin(self):
        with self.assertRaises(frappe.PermissionError):
            self.record_page(admin=False)


class RunTests(unittest.TestCase):
    def test_only_picked_chats_are_queued_and_the_daily_run_queues_rolls(self):
        with patch.object(contact_summary, 'memory_model', return_value='Model'), \
                patch.object(contact_summary, 'candidates', return_value=[(CHAT, KEY)]) as candidates, \
                patch.object(contact_summary, 'queue_rolls') as rolls, \
                patch.object(contact_summary, 'resume_backfill') as resume, patch.object(frappe, 'enqueue') as enqueue:
            contact_summary.run_daily()
        candidates.assert_called_once_with('daily')
        rolls.assert_called_once_with()
        resume.assert_called_once_with()
        kwargs = enqueue.call_args.kwargs
        self.assertEqual((kwargs['contact'], kwargs['business_doctype'], kwargs['business_name']), (CHAT, *KEY))
        self.assertEqual(kwargs['job_id'], contact_summary.job_id(CHAT, KEY))
        self.assertTrue(kwargs['deduplicate'])

    def test_nothing_runs_without_a_model(self):
        with patch.object(contact_summary, 'memory_model', return_value=None), \
                patch.object(contact_summary, 'candidates') as candidates, \
                patch.object(contact_summary, 'queue_rolls') as rolls, patch.object(frappe, 'enqueue') as enqueue:
            contact_summary.run_daily()
        candidates.assert_not_called()
        rolls.assert_not_called()
        enqueue.assert_not_called()

    def test_the_recent_run_skips_failed_and_busy_chats(self):
        now = datetime.datetime(2026, 12, 3, 9)
        chats = {(CHAT, KEY): ('RELAY-MSG-0000000005', now - datetime.timedelta(hours=1), 'RELAY-MSG-0000000006'),
                 ('RELAY-CON-0000000002', ('Relay Contact', 'RELAY-CON-0000000002')):
                     ('RELAY-MSG-0000000007', now, 'RELAY-MSG-0000000007')}
        saved = {(CHAT, KEY): _dict(last_message='RELAY-MSG-0000000001', status='Failed')}
        with patch.object(contact_summary, 'recent_chats', return_value=chats), \
                patch.object(contact_summary, 'head_rows', return_value=saved), \
                patch.object(contact_summary, 'now_datetime', return_value=now):
            self.assertEqual(contact_summary.candidates('recent'), [])
            self.assertEqual(contact_summary.candidates('daily'),
                             [('RELAY-CON-0000000002', ('Relay Contact', 'RELAY-CON-0000000002')), (CHAT, KEY)])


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


class ScanTests(unittest.TestCase):
    def test_a_chat_spread_over_stamped_and_unstamped_groups_keeps_its_newest_values(self):
        at = datetime.datetime(2026, 12, 3, 8)
        groups = [_dict(contact=CHAT, doctype='', record='', incoming='RELAY-MSG-0000000002', newest_at=at,
                        newest='RELAY-MSG-0000000003'),
                  _dict(contact=CHAT, doctype='Relay Contact', record=CHAT, incoming='RELAY-MSG-0000000004',
                        newest_at=at - datetime.timedelta(hours=1), newest='RELAY-MSG-0000000004')]
        with patch.object(frappe, 'db', MagicMock(**{'sql.return_value': groups})), \
                patch.object(contact_summary, 'key_of', return_value=KEY), \
                patch.object(contact_summary, 'now_datetime', return_value=at), \
                patch.object(contact_summary, 'timeline_sql', return_value='m.sent_at'):
            chats = contact_summary.recent_chats(2)
        self.assertEqual(chats, {(CHAT, KEY): ('RELAY-MSG-0000000004', at, 'RELAY-MSG-0000000004')})


if __name__ == '__main__':
    unittest.main()
