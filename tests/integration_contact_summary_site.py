"""Local acceptance of chat summaries on MariaDB: the new-message query, the chat pick, a save round trip, the read
scope of a restricted Relay user, the roll-up scan, the backfill message queries and memory_read paging.

Run from the worktree root: SITES_PATH=<bench>/sites RELAY_TEST_SITE=<site> <bench>/env/bin/python -B -m unittest
discover -s tests -p 'integration_contact_summary_site.py'
No model or channel calls. Fixtures are fake (Kestrel Traders) and removed afterwards.
"""
import datetime
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import frappe

from relay_core.ai import contact_summary
from relay_core.automation.service import internal_save
from relay_core.relay_chats import CONTACT

SITE = os.environ.get('RELAY_TEST_SITE', 'relay-ai-test.local')
STAFF = os.environ.get('RELAY_TEST_STAFF', 'sim.staff@example.invalid')
CHANNEL = os.environ.get('RELAY_TEST_CHANNEL', 'Sim WhatsApp-002')
CHAT, OTHER = 'RELAY-CON-9900000001', 'RELAY-CON-9900000002'
UNREACHABLE = ('Customer', 'Kestrel Traders Summary Test')
CAMPAIGN = ('Customer', 'Kestrel Traders Campaign Test')
ANSWER = {'week': '- 02 Dec: asked where the order is.', 'facts': ['Call me Ram'], 'open_requests': ['Order status'],
          'mood': 'annoyed', 'mood_reason': 'Late.'}


def fake_model(answer=ANSWER):
    """A model that answers a week prompt with `answer` and any other prompt with one summary line."""
    def complete(model, prompt, **kwargs):
        prompt = json.loads(prompt)
        if prompt['instruction'] == contact_summary.WEEK_PROMPT:
            return answer
        return {'summary': f'- {prompt["level"]} {prompt["period_start"]}: summary'}
    return complete


def connect():
    assert SITE.endswith(('.local', '.test')), 'Run only on a local test site'
    frappe.init(site=SITE, sites_path=os.environ['SITES_PATH'], is_job=True)
    frappe.connect()
    frappe.set_user('Administrator')


def cleanup():
    contacts = [CHAT, OTHER]
    persons = frappe.get_all('Relay Contact', filters={'name': ['in', contacts]}, pluck='contact')
    frappe.db.delete('Relay Contact Summary', {'relay_contact': ['in', contacts]})
    frappe.db.delete('Relay Memory', {'relay_contact': ['in', contacts]})
    frappe.db.delete('Relay Message', {'relay_contact': ['in', contacts]})
    frappe.db.delete('Relay Contact', {'name': ['in', contacts]})
    frappe.db.delete('Contact', {'name': ['in', persons or ['']]})
    frappe.db.commit()


def person(name):
    contact = frappe.get_doc({'doctype': 'Contact', 'first_name': 'Kestrel Traders ' + name})
    contact.insert(ignore_permissions=True)
    return contact.name


def relay_contact(name, title):
    frappe.get_doc({'doctype': 'Relay Contact', 'name': name, 'contact': person(title),
                    'display_name': 'Kestrel Traders ' + title}).db_insert()


def message(number, contact=CHAT, direction='Incoming', record=None, triage=0, minutes_ago=60):
    at = datetime.datetime.now() - datetime.timedelta(minutes=minutes_ago)
    doc = frappe.get_doc({'doctype': 'Relay Message', 'name': f'RELAY-MSG-99{number:08d}', 'relay_contact': contact,
                          'channel': CHANNEL, 'direction': direction, 'content': f'Message {number}', 'sent_at': at,
                          'business_doctype': record and record[0], 'business_name': record and record[1],
                          'legacy_triage': triage, 'status': 'Received' if direction == 'Incoming' else 'Sent'})
    doc.db_insert()
    return doc.name


class ContactSummarySiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        connect()
        frappe.reload_doc('relay_core', 'doctype', 'relay_contact_summary')
        frappe.reload_doc('relay_core', 'doctype', 'relay_memory')
        cleanup()
        relay_contact(CHAT, 'Chat')
        relay_contact(OTHER, 'Other')
        cls.home = [message(1), message(2, direction='Outgoing'), message(3)]
        cls.stamped = message(4, record=UNREACHABLE)
        cls.triage = message(5, triage=1)
        cls.other = message(6, contact=OTHER, minutes_ago=1)
        message(8, contact=OTHER, direction='Outgoing', record=CAMPAIGN)
        frappe.db.commit()

    @classmethod
    def tearDownClass(cls):
        frappe.set_user('Administrator')
        cleanup()
        frappe.destroy()

    def setUp(self):
        frappe.set_user('Administrator')
        frappe.db.delete('Relay Contact Summary', {'relay_contact': ['in', [CHAT, OTHER]]})
        frappe.db.delete('Relay Memory', {'relay_contact': ['in', [CHAT, OTHER]]})
        frappe.db.commit()

    def summarise(self, key, model=ANSWER):
        with patch('relay_core.ai.adapter.complete_json', side_effect=fake_model(model)), \
                patch.object(contact_summary, 'medium_of', return_value='WhatsApp'):
            summary = contact_summary.ContactSummary(CHAT, key)
            summary.update('Model')
        return summary

    def test_new_messages_are_the_chat_after_the_cursor_without_triage(self):
        summary = contact_summary.ContactSummary(CHAT, (CONTACT, CHAT))
        self.assertEqual([row.name for row in summary.new_messages()], self.home[::-1])
        summary.row.last_message = self.home[1]
        self.assertEqual([row.name for row in summary.new_messages()], [self.home[2]])
        stamped = contact_summary.ContactSummary(CHAT, UNREACHABLE)
        self.assertEqual([row.name for row in stamped.new_messages()], [self.stamped])

    def test_only_chats_with_a_new_incoming_message_are_picked(self):
        daily = contact_summary.candidates('daily')
        self.assertIn((CHAT, (CONTACT, CHAT)), daily)
        self.assertIn((CHAT, UNREACHABLE), daily)
        self.assertNotIn((OTHER, CAMPAIGN), daily)
        self.summarise((CONTACT, CHAT))
        self.assertNotIn((CHAT, (CONTACT, CHAT)), contact_summary.candidates('daily'))
        self.assertIn((CHAT, UNREACHABLE), contact_summary.candidates('daily'))

    def test_the_recent_run_waits_for_a_quiet_chat_and_skips_failed_rows(self):
        recent = contact_summary.candidates('recent')
        self.assertIn((CHAT, (CONTACT, CHAT)), recent)
        self.assertNotIn((OTHER, (CONTACT, OTHER)), recent)
        self.assertIn((OTHER, (CONTACT, OTHER)), contact_summary.candidates('daily'))
        self.summarise((CONTACT, CHAT), model={'mood': 'furious'})
        self.assertNotIn((CHAT, (CONTACT, CHAT)), contact_summary.candidates('recent'))
        self.assertIn((CHAT, (CONTACT, CHAT)), contact_summary.candidates('daily'))

    def test_a_save_round_trip_keeps_one_row_per_chat(self):
        self.summarise((CONTACT, CHAT))
        row = frappe.get_all('Relay Contact Summary', filters={'relay_contact': CHAT}, fields=['*'])
        self.assertEqual(len(row), 1)
        self.assertEqual((row[0].business_doctype, row[0].business_name, row[0].mood, row[0].last_message,
                          row[0].message_count, row[0].status), (CONTACT, CHAT, 'Annoyed', self.home[2], 3, 'Ready'))
        newer = message(7)
        frappe.db.commit()
        self.summarise((CONTACT, CHAT), model={**ANSWER, 'mood': 'positive'})
        again = frappe.get_all('Relay Contact Summary', filters={'relay_contact': CHAT}, fields=['*'])
        self.assertEqual([(item.name, item.mood, item.last_message, item.message_count) for item in again],
                         [(row[0].name, 'Positive', newer, 4)])
        frappe.db.delete('Relay Message', {'name': newer})
        frappe.db.commit()

    def test_a_restricted_user_gets_only_the_summary_of_a_chat_it_can_read(self):
        self.summarise((CONTACT, CHAT))
        self.summarise(UNREACHABLE)
        frappe.set_user(STAFF)
        self.assertTrue(frappe.has_permission('Relay Channel', 'read', doc=CHANNEL), 'fixture: staff reads the channel')
        with patch.object(contact_summary.ai_features, 'is_enabled', return_value=True):
            summary, mood = contact_summary.context(CHAT, (CONTACT, CHAT))
            self.assertEqual((summary['covers_until'], mood['mood']), (self.home[2], 'annoyed'))
            self.assertEqual(contact_summary.context(CHAT, UNREACHABLE), (None, None))
            frappe.set_user('Administrator')
            self.assertIsNotNone(contact_summary.context(CHAT, UNREACHABLE)[0])

    def test_a_week_row_is_saved_once_per_chat_and_period(self):
        self.summarise((CONTACT, CHAT))
        rows = frappe.get_all('Relay Memory', filters={'relay_contact': CHAT}, fields=['*'])
        self.assertEqual([(row.level, row.business_doctype, row.last_message, row.message_count) for row in rows],
                         [('Week', CONTACT, self.home[2], 3)])
        with patch.object(contact_summary.ai_features, 'is_enabled', return_value=True):
            summary, _ = contact_summary.context(CHAT, (CONTACT, CHAT))
        self.assertEqual(summary['this_week'], ANSWER['week'])
        self.assertEqual(summary['unsummarised'], 0)

    def test_backfill_builds_layers_from_older_messages_and_a_rerun_makes_no_call(self):
        old = [message(20 + number, minutes_ago=60 * 24 * (70 + number)) for number in range(3)]
        frappe.db.commit()
        try:
            calls = []

            def model(name, prompt, **kwargs):
                calls.append(json.loads(prompt))
                return fake_model()(name, prompt, **kwargs)
            with patch('relay_core.ai.adapter.complete_json', side_effect=model), \
                    patch.object(contact_summary, 'medium_of', return_value='WhatsApp'):
                chat = contact_summary.ContactSummary(CHAT, (CONTACT, CHAT))
                self.assertEqual(chat.edge(newest=False).name, old[-1])
                self.assertEqual(chat.backfill('Model'), 'Done')
                first = len(calls)
                self.assertEqual(contact_summary.ContactSummary(CHAT, (CONTACT, CHAT)).backfill('Model'), 'Done')
            self.assertEqual(len(calls), first, 'A rerun reads nothing again')
            raw = [prompt for prompt in calls if prompt['instruction'] == contact_summary.SEGMENT_PROMPT]
            self.assertEqual(sum(len(prompt['new_messages']) for prompt in raw), len(old) + len(self.home))
            levels = {row.level for row in frappe.get_all('Relay Memory', filters={'relay_contact': CHAT}, fields=['level'])}
            self.assertTrue({'Month', 'Week', 'Year'} <= levels, levels)
            head = frappe.db.get_value('Relay Contact Summary', {'relay_contact': CHAT, 'business_name': CHAT},
                                       ['backfill_status', 'backfilled_until'], as_dict=True)
            self.assertEqual((head.backfill_status, head.backfilled_until), ('Done', max(old)))
            estimate = contact_summary.estimate([(CHAT, (CONTACT, CHAT))])
            self.assertEqual(estimate['messages'], len(old) + len(self.home))
            self.assertGreaterEqual(estimate['estimated_calls'], 4)
            with patch.object(contact_summary.ai_features, 'is_enabled', return_value=True), \
                    patch.object(contact_summary, 'memory_model', return_value='Model'), \
                    patch.object(frappe, 'enqueue') as enqueue:
                dry = contact_summary.backfill(days=90)
            enqueue.assert_not_called()
            self.assertGreaterEqual(dry['already_done'], 1)
            self.assertEqual(set(dry), {'chats', 'already_done', 'messages', 'estimated_calls'})
            self.assertEqual(contact_summary.stale_rows('Week', datetime.date.today()), [])
            with patch.object(frappe, 'enqueue') as enqueue:
                contact_summary.queue_rolls()
            self.assertNotIn(CHAT, [call.kwargs['contact'] for call in enqueue.call_args_list])
            old.append(message(30, minutes_ago=1))
            frappe.db.commit()
            with patch.object(contact_summary.ai_features, 'is_enabled', return_value=True):
                page = contact_summary.period_rows(contact=CHAT, level='month', limit=1)
            self.assertEqual(page['items'][0].contact, CHAT)
            self.assertGreaterEqual(page['total'], 1)
        finally:
            frappe.db.delete('Relay Message', {'name': ['in', old]})
            frappe.db.commit()

    def test_the_roll_scan_finds_a_finished_week_that_has_not_rolled(self):
        week = frappe.get_doc({'doctype': 'Relay Memory', 'relay_contact': CHAT, 'business_doctype': CONTACT,
                               'business_name': CHAT, 'level': 'Week', 'period_start': datetime.date(2026, 11, 2),
                               'period_end': datetime.date(2026, 11, 8), 'summary': '- 03 Nov: order',
                               'last_message': self.home[0], 'message_count': 1, 'status': 'Ready'})
        week.flags.ignore_links = True
        internal_save(week, new=True)
        frappe.db.commit()
        rows = contact_summary.stale_rows('Week', datetime.date(2026, 12, 3))
        self.assertIn((CHAT, CONTACT, CHAT), [(row.contact, row.doctype, row.record) for row in rows])
        with patch('relay_core.ai.adapter.complete_json', side_effect=fake_model()):
            contact_summary.ContactSummary(CHAT, (CONTACT, CHAT), today=datetime.date(2026, 12, 3)).roll('Model')
        self.assertNotIn(CHAT, [row.contact for row in contact_summary.stale_rows('Week', datetime.date(2026, 12, 3))])
        self.assertNotIn(CHAT, [row.contact for row in contact_summary.stale_rows('Month', datetime.date(2026, 12, 3))])


if __name__ == '__main__':
    unittest.main()
