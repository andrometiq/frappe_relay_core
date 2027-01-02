"""The chat behind a ticket: who waits for an answer, reopening and the change log. The queries run on SQLite."""
from contextlib import contextmanager
import json
import random
import re
import sqlite3
import types
import unittest
from datetime import datetime
from unittest.mock import Mock, patch

from relay_core import ticket_chat, ticket_settings

SCHEMA = """
CREATE TABLE `tabRelay Ticket` (name, ticket_status, business_name, modified, creation, ai_disabled DEFAULT 0, active_scope_key, waiting_for, asked_again);
CREATE TABLE `tabRelay Ticket Message` (parent, parenttype, idx, message);
CREATE TABLE `tabRelay Message` (name, relay_contact, channel, direction, message_type, status, provider_id, sent_at, creation, automatic, by_ai);
CREATE TABLE `tabRelay Campaign Recipient` (provider_id);
CREATE TABLE `tabRelay Flow Event` (message, input_applied);
"""


class Row(dict):
    __getattr__ = dict.get

    def __setattr__(self, key, value):
        self[key] = value


class Site:
    """Frappe's database calls over SQLite, and the document calls as mocks."""
    PermissionError = PermissionError

    class QueryDeadlockError(Exception):
        pass

    def __init__(self):
        self.data = sqlite3.connect(':memory:')
        self.data.row_factory = sqlite3.Row
        self.data.executescript(SCHEMA)
        self.conf = types.SimpleNamespace(db_type='postgres')
        self.session = types.SimpleNamespace(user='hub@example.invalid')
        self.users = []
        self.db = types.SimpleNamespace(sql=self.sql, savepoint=Mock(), rollback=Mock(), get_value=Mock())
        self.utils = types.SimpleNamespace(get_datetime=lambda value: datetime.fromisoformat(str(value)), now_datetime=lambda: datetime(2027, 1, 10, 12),
                                           add_days=lambda date, days: date.replace(day=date.day + days), get_fullname=lambda user: user.split('@')[0].title())
        self.parse_json, self.log_error, self.get_traceback = json.loads, Mock(), Mock(return_value='')
        self.get_all, self.get_doc = Mock(return_value=[]), Mock()

    def throw(self, message, exception=ValueError):
        raise exception(message)

    def set_user(self, user):
        self.session.user = user
        self.users.append(user)

    def sql(self, query, values, as_dict=True, pluck=False):
        for key, value in values.items():
            if isinstance(value, tuple):
                query = query.replace(f'%({key})s', '(' + ','.join(repr(item) for item in value) + ')')
        values = {key: str(value) for key, value in values.items() if not isinstance(value, tuple)}
        rows = [Row(row) for row in self.data.execute(re.sub(r'%\((\w+)\)s', r':\1', query), values)]
        return [next(iter(row.values())) for row in rows] if pluck else rows

    def ticket(self, name, *, chat='C1', status='Open', business='', channel='WA', modified='2027-01-10 09:00:00', at='2027-01-10 08:00:00'):
        first = self.message(chat, 'Incoming', at, channel=channel)
        self.data.execute('INSERT INTO `tabRelay Ticket` (name, ticket_status, business_name, modified) VALUES (?,?,?,?)', (name, status, business, modified))
        self.data.execute("INSERT INTO `tabRelay Ticket Message` VALUES (?, 'Relay Ticket', 1, ?)", (name, first))

    def link(self, ticket, message, idx=2):
        self.data.execute("INSERT INTO `tabRelay Ticket Message` VALUES (?, 'Relay Ticket', ?, ?)", (ticket, idx, message))

    def message(self, chat, direction, at, *, channel='WA', kind='text', status='Delivered', provider_id='', automatic=0, by_ai=0):
        name = f"M-{self.data.execute('SELECT COUNT(*) FROM `tabRelay Message`').fetchone()[0]:04}"
        self.data.execute('INSERT INTO `tabRelay Message` VALUES (?,?,?,?,?,?,?,?,?,?,?)', (name, chat, channel, direction, kind, status, provider_id, None, at, automatic, by_ai))
        return name


@contextmanager
def site():
    fake = Site()
    with patch.object(ticket_chat, 'frappe', fake), patch('relay_core.timeline.frappe', fake), \
            patch('relay_core.ticket_dashboard.permitted_tickets', return_value="SELECT name FROM `tabRelay Ticket` WHERE name NOT IN ('HIDDEN', 'AI')"), \
            patch('relay_core.tickets._status_names', side_effect=lambda state: {'Open': ['Open', 'Started'], 'Closed': ['Done']}[state]), \
            patch.object(ticket_settings, 'is_closed', side_effect=lambda row: row.ticket_status == 'Done'), \
            patch.object(ticket_settings, 'status_of', side_effect=lambda state: state), \
            patch.object(ticket_settings, 'reopen_days', return_value=3):
        yield fake


class WaitingTests(unittest.TestCase):
    def test_a_ticket_waits_since_the_first_message_after_the_last_answer(self):
        with site() as s:
            s.ticket('T1')
            self.assertEqual(ticket_chat.open_chats(), {'T1': '2027-01-10 08:00:00'})
            s.message('C1', 'Outgoing', '2027-01-10 08:30:00')
            self.assertEqual(ticket_chat.open_chats(), {'T1': None})
            s.message('C1', 'Incoming', '2027-01-10 09:00:00')
            s.message('C1', 'Incoming', '2027-01-10 09:10:00')
            self.assertEqual(ticket_chat.open_chats(['T1']), {'T1': '2027-01-10 09:00:00'})

    def test_a_failed_send_or_a_campaign_is_no_answer_and_a_reaction_asks_for_none(self):
        with site() as s:
            s.ticket('T1')
            s.message('C1', 'Outgoing', '2027-01-10 08:30:00', status='Failed')
            s.message('C1', 'Outgoing', '2027-01-10 08:40:00', provider_id='camp-1')
            s.data.execute("INSERT INTO `tabRelay Campaign Recipient` VALUES ('camp-1')")
            self.assertEqual(ticket_chat.open_chats(), {'T1': '2027-01-10 08:00:00'})
            s.message('C1', 'Outgoing', '2027-01-10 08:50:00')
            s.message('C1', 'Incoming', '2027-01-10 09:00:00', kind='reaction')
            self.assertEqual(ticket_chat.open_chats(), {'T1': None})

    def test_what_the_ai_promised_stays_ours_until_a_person_answers(self):
        with site() as s:
            s.ticket('T1')
            s.message('C1', 'Outgoing', '2027-01-10 08:00:30', by_ai=1)
            self.assertEqual(ticket_chat.open_chats(), {'T1': '2027-01-10 08:00:00'}, 'Since the request, not since the answer of the AI')
            s.data.execute("UPDATE `tabRelay Ticket` SET waiting_for='customer'")
            self.assertEqual(ticket_chat.open_chats(), {'T1': None}, 'The AI asked something')
            s.link('T1', s.message('C1', 'Incoming', '2027-01-10 08:10:00'))
            self.assertEqual(ticket_chat.open_chats(), {'T1': '2027-01-10 08:10:00'})
            s.data.execute("UPDATE `tabRelay Ticket` SET waiting_for='us'")
            s.message('C1', 'Outgoing', '2027-01-10 08:30:00')
            s.message('C1', 'Outgoing', '2027-01-10 08:40:00', by_ai=1)
            self.assertEqual(ticket_chat.open_chats(), {'T1': None}, 'A person answered before')

    def test_small_talk_that_the_ai_answered_moves_no_ticket(self):
        with site() as s:
            s.ticket('T1')
            s.message('C1', 'Outgoing', '2027-01-10 08:30:00')
            s.message('C1', 'Incoming', '2027-01-10 09:00:00')
            s.message('C1', 'Outgoing', '2027-01-10 09:01:00', by_ai=1)
            self.assertEqual(ticket_chat.open_chats(), {'T1': None})

    def flow_answer(self, s, at, applied=1):
        name = s.message('C1', 'Incoming', at)
        s.data.execute('INSERT INTO `tabRelay Flow Event` VALUES (?, ?)', (name, applied))
        return name

    def test_a_flow_answers_nobody_and_an_answer_it_took_asks_for_none(self):
        with site() as s:
            s.ticket('T1')
            s.message('C1', 'Outgoing', '2027-01-10 08:30:00', automatic=1)
            self.assertEqual(ticket_chat.open_chats(), {'T1': '2027-01-10 08:00:00'})
            s.message('C1', 'Outgoing', '2027-01-10 08:40:00')
            self.flow_answer(s, '2027-01-10 08:50:00')
            self.assertEqual(ticket_chat.open_chats(), {'T1': None})
            self.flow_answer(s, '2027-01-10 09:00:00', applied=0)
            self.assertEqual(ticket_chat.open_chats(), {'T1': '2027-01-10 09:00:00'}, 'The flow did not understand this text')

    def test_an_answer_that_hands_the_chat_over_waits_for_the_team(self):
        with site() as s:
            s.ticket('T1')
            s.data.execute("INSERT INTO `tabRelay Flow Event` SELECT message, 1 FROM `tabRelay Ticket Message`")
            s.message('C1', 'Outgoing', '2027-01-10 08:00:05', automatic=1)
            self.assertEqual(ticket_chat.open_chats(), {'T1': '2027-01-10 08:00:00'})
            s.message('C1', 'Outgoing', '2027-01-10 08:30:00')
            again = self.flow_answer(s, '2027-01-10 09:00:00')
            self.assertEqual(ticket_chat.open_chats(), {'T1': None})
            s.data.execute("INSERT INTO `tabRelay Ticket Message` VALUES ('T1', 'Relay Ticket', 2, ?)", (again,))
            self.assertEqual(ticket_chat.open_chats(), {'T1': '2027-01-10 09:00:00'})

    def test_other_chats_channels_closed_and_unreadable_tickets_do_not_count(self):
        with site() as s:
            s.ticket('T1')
            s.message('C1', 'Outgoing', '2027-01-10 08:30:00')
            s.message('C2', 'Incoming', '2027-01-10 09:00:00')
            s.message('C1', 'Incoming', '2027-01-10 09:00:00', channel='TG')
            s.ticket('T2', chat='C3', status='Done')
            s.ticket('HIDDEN', chat='C4')
            self.assertEqual(ticket_chat.open_chats(), {'T1': None})
            self.assertEqual(ticket_chat.open_chats([]), {})

    def test_needed_lists_the_longest_waiting_first_and_waiting_the_answered(self):
        with site() as s:
            s.ticket('T1', chat='C1', at='2027-01-10 08:00:00')
            s.ticket('T2', chat='C2', at='2027-01-09 08:00:00')
            s.ticket('T3', chat='C3')
            s.message('C3', 'Outgoing', '2027-01-10 09:00:00')
            self.assertEqual(ticket_chat.by_reply('needed'), ['T2', 'T1'])
            self.assertEqual(ticket_chat.by_reply('waiting'), ['T3'])
            with self.assertRaises(ValueError):
                ticket_chat.by_reply('late')
            rows = [Row(name='T1'), Row(name='T3'), Row(name='T9')]
            ticket_chat.add_reply_state(rows)
            self.assertEqual([row.reply for row in rows], ['needed', 'waiting', ''])


def waiting(data):
    """What `open_chats` promises, message by message: {ticket: time of the first unanswered message, or None}."""
    rows = lambda query: [Row(row) for row in data.execute(query)]
    links, applied, campaign = {}, {row.message for row in rows('SELECT message FROM `tabRelay Flow Event` WHERE input_applied=1')}, {
        row.provider_id for row in rows('SELECT provider_id FROM `tabRelay Campaign Recipient`')}
    for row in rows("""SELECT l.parent, l.message FROM `tabRelay Ticket Message` l JOIN `tabRelay Ticket` t ON t.name=l.parent
                       WHERE t.ai_disabled=1 OR t.active_scope_key IS NULL"""):
        links.setdefault(row.message, set()).add(row.parent)
    messages = {row.name: row for row in rows('SELECT * FROM `tabRelay Message`')}
    result = {}
    for ticket in rows("""SELECT t.name, t.waiting_for, l.message FROM `tabRelay Ticket` t JOIN `tabRelay Ticket Message` l ON l.parent=t.name AND l.idx=1
                          WHERE t.ticket_status IN ('Open', 'Started') AND t.name NOT IN ('HIDDEN', 'AI')"""):
        first = messages[ticket.message]
        chat = [row for row in messages.values() if (row.relay_contact, row.channel) == (first.relay_contact, first.channel)]
        answers = [row for row in chat if row.direction == 'Outgoing' and not row.automatic and row.status != 'Failed'
                   and not (row.provider_id and row.provider_id in campaign)]
        in_chat = max((row.creation for row in answers), default='')
        to_ticket = max((row.creation for row in answers if ticket.name in links.get(row.name, {ticket.name})
                         and (not row.by_ai or ticket.waiting_for == 'customer')), default='')
        result[ticket.name] = min((row.creation for row in chat if row.direction == 'Incoming' and row.creation >= first.creation
            and row.creation > to_ticket and row.message_type not in ticket_chat.NO_ANSWER_TYPES and (ticket.name in links.get(row.name, ())
                or row.name not in links and row.creation > in_chat and row.name not in applied)), default=None)
    return result


class PlainRuleTests(unittest.TestCase):
    def test_the_query_follows_the_rule_in_chats_with_none_one_and_three_open_tickets(self):
        chance, seen = random.Random(7), {'needed': 0, 'waiting': 0, 'several': 0, 'asked': 0}
        for _ in range(450):
            with site() as s:
                at = lambda: f'2027-01-{chance.randint(8, 10):02} {chance.randint(8, 11):02}:{chance.choice("012345")}0:00'
                for chat, opened in (('C0', 0), ('C1', 1), ('C3', 3)):
                    tickets = [f'{chat}-{index}' for index in range(opened + 1)]
                    for name in tickets:  # The last one is closed.
                        s.ticket(name, chat=chat, at=at(), status='Done' if name == tickets[-1] else chance.choice(['Open', 'Started']))
                        s.data.execute('UPDATE `tabRelay Ticket` SET waiting_for=? WHERE name=?', (chance.choice([None, 'us', 'customer']), name))
                    for _ in range(chance.randint(0, 14)):
                        name = s.message(chat, chance.choice(['Incoming', 'Outgoing']), at(), channel=chance.choice(['WA', 'WA', 'WA', 'TG']),
                                         kind=chance.choice(['text', 'text', 'text', ticket_chat.NO_ANSWER_TYPES[0]]), provider_id=chance.choice(['', '', 'P1']),
                                         status=chance.choice(['Delivered', 'Delivered', 'Failed', None]), automatic=chance.choice([0, 0, 0, 1]), by_ai=chance.choice([0, 1]))
                        for ticket in chance.sample(tickets, chance.choice([0, 0, 1, min(2, len(tickets))])):
                            s.link(ticket, name)
                        if chance.random() < .2:
                            s.data.execute('INSERT INTO `tabRelay Flow Event` VALUES (?, ?)', (name, chance.choice([0, 1])))
                # The AI's own record of a conversation links some messages too, and staff do not see it.
                s.data.execute("INSERT INTO `tabRelay Ticket` (name, ticket_status, active_scope_key) VALUES ('AI', 'Open', 'key')")
                for (name,) in s.data.execute('SELECT name FROM `tabRelay Message` WHERE channel<>?', ('TG',)).fetchall():
                    if chance.random() < .2:
                        s.link('AI', name, 3)
                if chance.random() < .5:
                    s.data.execute("INSERT INTO `tabRelay Campaign Recipient` VALUES ('P1')")
                expected = waiting(s.data)
                with patch.object(s.db, 'sql', Mock(side_effect=s.sql)) as queries:
                    found = ticket_chat.open_chats()
                self.assertEqual(found, expected)
                self.assertEqual(queries.call_count, 1, 'One query, however many tickets there are')
                self.assertEqual({name: ticket_chat.open_chats([name])[name] for name in expected}, expected)
                seen['needed'] += sum(1 for since in expected.values() if since)
                seen['waiting'] += sum(1 for since in expected.values() if not since)
                seen['asked'] += sum(1 for name, since in expected.items() if not since and name.startswith('C1') and s.data.execute(
                    "SELECT 1 FROM `tabRelay Ticket` WHERE name=? AND waiting_for='customer'", (name,)).fetchone())
                seen['several'] += len({expected[name] for name in ('C3-0', 'C3-1', 'C3-2')}) > 1
        self.assertGreater(min(seen.values()), 30, f'The chats must differ enough to prove something: {seen}')


class SeveralTicketsTests(unittest.TestCase):
    """Two open tickets in one chat."""
    FIRST, SECOND = '2027-01-10 08:00:00', '2027-01-10 08:05:00'

    @contextmanager
    def chat(self):
        with site() as s:
            s.ticket('T1', at=self.FIRST)
            s.ticket('T2', at=self.SECOND)
            yield s

    def test_an_answer_of_one_ticket_leaves_the_other_waiting(self):
        with self.chat() as s:
            self.assertEqual(ticket_chat.open_chats(), {'T1': self.FIRST, 'T2': self.SECOND})
            s.link('T2', s.message('C1', 'Outgoing', '2027-01-10 08:30:00'))
            self.assertEqual(ticket_chat.open_chats(), {'T1': self.FIRST, 'T2': None})
            s.message('C1', 'Outgoing', '2027-01-10 08:40:00')
            self.assertEqual(ticket_chat.open_chats(), {'T1': None, 'T2': None}, 'An answer in the chat itself is for every ticket')

    def test_a_message_of_one_ticket_waits_only_there(self):
        with self.chat() as s:
            s.message('C1', 'Outgoing', '2027-01-10 08:30:00')
            s.link('T1', s.message('C1', 'Incoming', '2027-01-10 09:00:00'))
            self.assertEqual(ticket_chat.open_chats(), {'T1': '2027-01-10 09:00:00', 'T2': None})

    def test_an_unmatched_message_waits_in_every_open_ticket_until_anyone_answers(self):
        with self.chat() as s:
            s.message('C1', 'Outgoing', '2027-01-10 08:30:00')
            s.message('C1', 'Incoming', '2027-01-10 09:00:00')
            self.assertEqual(ticket_chat.open_chats(), {'T1': '2027-01-10 09:00:00', 'T2': '2027-01-10 09:00:00'})
            s.link('T1', s.message('C1', 'Outgoing', '2027-01-10 09:10:00'))
            self.assertEqual(ticket_chat.open_chats(), {'T1': None, 'T2': None})

    def test_one_message_with_two_problems_needs_two_answers(self):
        with site() as s:
            s.ticket('T1')
            s.data.execute("INSERT INTO `tabRelay Ticket` (name, ticket_status, business_name) VALUES ('T2', 'Open', '')")
            s.data.execute("INSERT INTO `tabRelay Ticket Message` SELECT 'T2', parenttype, idx, message FROM `tabRelay Ticket Message`")
            s.link('T1', s.message('C1', 'Outgoing', '2027-01-10 08:30:00'))
            self.assertEqual(ticket_chat.open_chats(), {'T1': None, 'T2': self.FIRST})

    def test_a_ticket_reads_its_own_messages_and_names_the_others(self):
        with self.chat() as s:
            own = s.data.execute("SELECT message FROM `tabRelay Ticket Message` WHERE parent='T1'").fetchone()[0]
            other = s.data.execute("SELECT message FROM `tabRelay Ticket Message` WHERE parent='T2'").fetchone()[0]
            self.assertEqual(ticket_chat.of_other_tickets(Row(name='T1'), 'C1', 'WA'), [other])
            loose = s.message('C1', 'Incoming', '2027-01-10 09:00:00')
            s.data.execute("INSERT INTO `tabRelay Ticket` (name, ticket_status, active_scope_key) VALUES ('AI', 'Open', 'key')")
            s.link('AI', own, 1)
            ticket = Row(name='T1', ticket_status='Open', check_permission=Mock(), messages=[Row(message=own)])
            s.get_doc.return_value = ticket
            s.db.get_value.return_value = Row(relay_contact='C1', channel='WA')
            s.get_all.side_effect = lambda doctype, **kw: [own, other] if doctype == 'Relay Ticket Message' else []
            s.get_list = Mock(return_value=[Row(name='T2', subject='LR', ticket_status='Open')])
            rows = [{'message': own, 'direction': 'Incoming'}, {'message': loose, 'direction': 'Incoming'}, {'message': 'M-9', 'direction': 'Outgoing'}]
            with patch.object(ticket_chat, 'require_access'), patch('relay_core.api.validate_reference'), \
                    patch.object(ticket_chat, 'messages', return_value=(rows, False)):
                result = ticket_chat.read('T1')
            self.assertEqual([row['unmatched'] for row in result['messages']], [False, True, False])
            s.link('AI', other, 1)
            self.assertEqual(ticket_chat.linked_anywhere([own, loose, other]), {own, other}, 'The record of the AI takes nothing away')
            s.link('AI', loose, 1)
            self.assertEqual((ticket_chat.linked_anywhere([loose]), ticket_chat.of_other_tickets(ticket, 'C1', 'WA')), (set(), [other]))
            self.assertEqual(result['other_tickets'], [{'name': 'T2', 'subject': 'LR', 'ticket_status': 'Open'}])
            self.assertEqual(s.get_list.call_args.kwargs['filters'], {'name': ['in', ['T2']]}, 'The AI record of the chat is no ticket')


class ReopenTests(unittest.TestCase):
    def reopen(self, s, *, closed='2027-01-09 10:00:00', conversation=None, ai=False, flow=False, agent=False, **message):
        doc = Row(name='M-9', relay_contact='C1', channel='WA', direction='Incoming', message_type='text', **message)
        self.ticket = Row(name='T1', ticket_status='Done', assigned_to='asha@example.invalid', conversation_key=conversation, modified=closed,
                          flags=types.SimpleNamespace(), save=Mock())
        s.get_doc.return_value = self.ticket
        s.get_all.return_value = [Row(owner='bala@example.invalid', creation=closed, data='{"changed":[["ticket_status","Open","Done"]]}')]
        with patch('relay_core.ticket_tags.notify') as self.notify, patch('relay_core.ai_features.is_enabled', return_value=ai), \
                patch('relay_core.ai.hand_over.handles_safely', return_value=agent), patch.object(ticket_chat, 'answers_flow', return_value=flow):
            return ticket_chat.reopen(doc)

    def test_a_new_message_opens_the_recently_closed_ticket_and_tells_its_owner(self):
        with site() as s:
            s.ticket('T1', status='Done')
            self.assertEqual(self.reopen(s), 'T1')
            self.assertEqual(self.ticket.ticket_status, 'Open')
            self.assertEqual(self.ticket.flags.updater_reference['label'], 'Customer wrote again')
            self.ticket.save.assert_called_once_with()
            self.assertEqual(self.notify.call_args.args[1:3], (['asha@example.invalid'], 'Alert'))
            self.assertEqual(s.users, ['Administrator', 'hub@example.invalid'])

    def test_an_older_closing_another_open_ticket_or_zero_days_opens_nothing(self):
        with site() as s:
            s.ticket('T1', status='Done')
            self.assertIsNone(self.reopen(s, closed='2027-01-05 10:00:00'), 'Edited lately but closed five days ago')
            with patch.object(ticket_settings, 'reopen_days', return_value=0):
                self.assertIsNone(self.reopen(s))
            s.ticket('T2', status='Started')
            self.assertIsNone(self.reopen(s))
            self.ticket.save.assert_not_called()

    def test_an_episode_of_the_ai_and_a_ticket_of_another_record_stay_closed(self):
        with site() as s:
            s.ticket('T1', status='Done', business='CUST-1')
            self.assertIsNone(self.reopen(s, conversation='key', ai=True))
            self.assertEqual(self.reopen(s, conversation='key', ai=False), 'T1')
            self.assertIsNone(self.reopen(s, business_name='CUST-2'))

    def test_the_agent_that_answers_the_chat_decides_itself(self):
        with site() as s:
            s.ticket('T1', status='Done')
            s.db.get_value, s.db.set_value = Mock(return_value=None), Mock()
            self.assertIsNone(self.reopen(s, agent=True))
            s.db.set_value.assert_called_once_with('Relay Ticket', 'T1', 'asked_again', 'M-9', update_modified=False)
            s.db.get_value.return_value = 'M-9'
            self.reopen(s, agent=True)
            s.db.set_value.assert_called_once()

    def settle(self, s, *, answered=False, status='Done'):
        ticket = Row(name='T1', ticket_status=status)
        s.get_doc.return_value, s.db.exists, s.db.set_value = ticket, Mock(return_value=answered), Mock()
        with patch.object(ticket_chat, 'may_open_again', return_value=True), patch.object(ticket_chat, 'open_again') as opened:
            ticket_chat.settle('T1', Row(name='M-9', relay_contact='C1', channel='WA', creation='2027-01-10 08:59:00'))
        s.db.set_value.assert_called_once_with('Relay Ticket', 'T1', 'asked_again', None, update_modified=False)
        return opened.called

    def test_a_silent_ai_leaves_no_ticket_closed(self):
        with site() as s:
            s.ticket('T1', status='Done')
            self.assertTrue(self.settle(s))
            self.assertFalse(self.settle(s, answered=True), 'A person answered it')
            self.assertFalse(self.settle(s, status='Open'))
            s.ticket('T2')
            self.assertFalse(self.settle(s), 'The open ticket shows the message')

    def test_the_job_waits_a_few_minutes_and_one_bad_ticket_stops_no_other(self):
        with site() as s:
            s.utils.add_to_date = lambda date, minutes: date.replace(hour=date.hour - 1, minute=60 + minutes)
            s.get_all.return_value = [Row(name='T1', asked_again='M-1'), Row(name='T2', asked_again='M-2'), Row(name='T3', asked_again='M-3')]
            at = {'M-1': datetime(2027, 1, 10, 11, 54), 'M-2': datetime(2027, 1, 10, 11, 56), 'M-3': datetime(2027, 1, 10, 11)}
            s.db.get_value.side_effect = lambda doctype, name, *args, **kw: Row(name=name, creation=at[name])
            s.db.commit = Mock()
            with patch.object(ticket_chat, 'settle', side_effect=[ValueError('no'), None]) as settle:
                ticket_chat.recover()
            self.assertEqual([call.args[0] for call in settle.call_args_list], ['T1', 'T3'])
            s.log_error.assert_called_once()

    def test_the_ai_says_what_it_looked_at(self):
        with site() as s, patch.object(ticket_chat, 'require_access'), patch('relay_core.tickets.contact_tickets', return_value=['T1', 'T2']):
            doc = Row(name='M-5', relay_contact='C1', check_permission=Mock())
            s.get_doc.return_value, s.db.set_value = doc, Mock()
            s.get_all.return_value = [Row(name='T1', asked_again='M-4'), Row(name='T2', asked_again='M-6')]
            self.assertEqual(ticket_chat.checked('M-5'), {'message': 'M-5'})
            s.db.set_value.assert_called_once_with('Relay Ticket', 'T1', 'asked_again', None, update_modified=False)
            doc.check_permission.side_effect = PermissionError
            with self.assertRaises(PermissionError):
                ticket_chat.checked('M-5')

    def test_an_answer_that_a_flow_takes_opens_nothing(self):
        with site() as s:
            s.ticket('T1', status='Done')
            self.assertIsNone(self.reopen(s, flow=True))
            self.ticket.save.assert_not_called()
            self.notify.assert_not_called()

    def test_a_flow_takes_a_tap_or_a_text_that_fits_its_step(self):
        step = {'kind': 'input', 'input_type': 'number', 'id': 'boxes', 'variable': 'boxes', 'text': 'How many?'}
        run = Row(status='Waiting', step=0, version='V1', campaign='C')
        message = Row(name='M-9', direction='Incoming', message_type='text', content='12')
        with site() as s, patch('relay_core.campaign_flows.claim', return_value=Row(run='R1')) as claim, \
                patch('relay_core.flows.service.run_nodes', return_value=[step]):
            s.db.get_value.side_effect = lambda doctype, *args, **kwargs: run if doctype == 'Relay Flow Run' else Row(nodes='[]')
            self.assertTrue(ticket_chat.answers_flow(message))
            self.assertFalse(ticket_chat.answers_flow(Row(message, content='Please call me')))
            tap = Row(message, content='Yes', message_data='{"selection_type": "button", "selection_id": "x"}')
            self.assertTrue(ticket_chat.answers_flow(tap))
            run.status = 'Completed'
            self.assertFalse(ticket_chat.answers_flow(message))
            self.assertTrue(ticket_chat.answers_flow(tap))
            claim.return_value = None
            self.assertFalse(ticket_chat.answers_flow(tap))

    def test_a_failure_never_stops_the_inbound_message(self):
        with site() as s, patch.object(ticket_chat, 'is_answer', return_value=True), patch.object(ticket_chat, 'reopen', side_effect=ValueError('no')) as opened:
            ticket_chat.on_message(Row(name='M-9'))
            s.db.rollback.assert_called_once_with(save_point='ticket_reopen')
            s.log_error.assert_called_once()
            opened.side_effect = s.QueryDeadlockError
            with self.assertRaises(s.QueryDeadlockError):
                ticket_chat.on_message(Row(name='M-9'))

    def test_imports_groups_reactions_opt_out_words_and_poll_taps_are_no_answer(self):
        message = dict(name='M-9', relay_contact='C1', direction='Incoming', message_type='text')
        with patch('relay_core.opt_out.is_keyword', side_effect=lambda doc: doc.content == 'STOP'), \
                patch('relay_core.campaign_polls.claims', side_effect=lambda doc: doc.content == 'poll'):
            self.assertTrue(ticket_chat.is_answer(Row(message, content='Thanks')))
            for change in (dict(direction='Outgoing'), dict(legacy_source='old'), dict(legacy_triage=1), dict(message_type='reaction'),
                           dict(content='STOP'), dict(content='poll'), dict(provider_context='{"group_id": "g"}')):
                with self.subTest(change=change):
                    self.assertFalse(ticket_chat.is_answer(Row({**message, **change})))


class HistoryTests(unittest.TestCase):
    def test_changes_are_oldest_first_with_names_and_the_reason_of_an_automatic_one(self):
        with site() as s:
            s.get_all.return_value = [
                Row(owner='Administrator', creation='3', data='{"changed":[["ticket_status","Done","Open"]],"updater_reference":{"label":"Customer wrote again"}}'),
                Row(owner='asha@x', creation='2', data='{"changed":[["ticket_status","Open","Done"],["brief","a","b"]]}'),
                Row(owner='asha@x', creation='1', data='{"changed":[["assigned_to",null,"bala@x"]]}')]
            rows = ticket_chat.history('T1')
        self.assertEqual([(row['field'], row['old'], row['new'], row['by_name'], row['reason']) for row in rows], [
            ('assigned_to', '', 'Bala', 'Asha', ''), ('ticket_status', 'Open', 'Done', 'Asha', ''),
            ('ticket_status', 'Done', 'Open', '', 'Customer wrote again')])

    def test_read_checks_the_ticket_and_a_closed_one_waits_for_nobody(self):
        with site() as s, patch.object(ticket_chat, 'require_access') as access, patch.object(ticket_chat, 'messages', return_value=([], False)) as messages:
            ticket = Row(name='TKT-00001', ticket_status='Done', modified='9', check_permission=Mock(), messages=[])
            s.get_doc.return_value = ticket
            s.get_all.return_value = [Row(owner='asha@x', creation='2', data='{"changed":[["ticket_status","Open","Done"]]}')]
            result = ticket_chat.read('TKT-00001')
            self.assertIsNone(result['waiting_since'])
            messages.assert_called_once_with(ticket, '2')
            access.assert_called_once_with()
            ticket.check_permission.side_effect = PermissionError
            with self.assertRaises(PermissionError):
                ticket_chat.read('TKT-00001')

    def test_only_people_are_named_as_senders(self):
        origin = lambda user, automatic=False: {'user': user, 'automatic': automatic, 'run': None}
        found = {'a': origin('asha@x'), 'b': origin('Administrator'), 'c': origin('asha@x', True), 'd': origin(None)}
        with patch('relay_core.message_display.origins', return_value=found) as origins, \
                patch.object(ticket_chat, 'person', side_effect=lambda user: 'Asha' if user else ''):
            self.assertEqual(ticket_chat.sent_by(list(found)), {
                'a': {'author': 'asha@x', 'author_name': 'Asha'}, 'b': {'author': None, 'author_name': ''},
                'c': {'author': None, 'author_name': 'Automation'}, 'd': {'author': None, 'author_name': ''}},
                'A flow that runs as Asha is not Asha')
            origins.reset_mock()
            self.assertEqual(ticket_chat.sent_by([]), {})
            origins.assert_not_called()


if __name__ == '__main__':
    unittest.main()
