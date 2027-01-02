"""Ticket dashboard metrics: range rules, the per-person and per-group sums and the to-do board; no site data is created."""
import importlib.util
import sys
import types
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch


class Record(dict):
    def __getattr__(self, key):
        return self.get(key)


def throw(message, exception=ValueError):
    raise exception(message)


def get_datetime(value):
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.f = types.SimpleNamespace(throw=throw, whitelist=lambda **kw: lambda fn: fn, PermissionError=PermissionError,
                                       session=types.SimpleNamespace(user='a@example.invalid'),
                                       utils=types.SimpleNamespace(today=lambda: '2026-12-03', getdate=date.fromisoformat,
                                                                   get_datetime=get_datetime, now_datetime=lambda: datetime(2026, 12, 3, 15),
                                                                   add_to_date=lambda value, hours: value + timedelta(hours=hours)))
        spec = importlib.util.spec_from_file_location('tested_ticket_dashboard', Path('relay_core/ticket_dashboard.py'))
        self.permissions = types.ModuleType('relay_core.permissions')
        self.permissions.require_access = Mock()
        self.permissions.can_manage = Mock(return_value=False)
        self.module = importlib.util.module_from_spec(spec)
        self.enterContext(patch.dict(sys.modules, {'frappe': self.f, 'relay_core.permissions': self.permissions}))
        spec.loader.exec_module(self.module)

    def test_each_period_ends_tomorrow_at_midnight(self):
        end = datetime(2026, 12, 4)
        self.assertEqual(self.module.date_range('today'), (datetime(2026, 12, 3), end))
        self.assertEqual(self.module.date_range('7d'), (datetime(2026, 11, 27), end))
        self.assertEqual(self.module.date_range('30d'), (datetime(2026, 11, 4), end))
        self.assertEqual(self.module.date_range('custom', '2026-11-01', '2026-11-30'), (datetime(2026, 11, 1), datetime(2026, 12, 1)))
        self.assertEqual(self.module.date_range('custom', '2026-09-03', '2026-12-03'), (datetime(2026, 9, 3), end), '92 days is the limit')

    def test_a_bad_range_is_refused(self):
        for bad in (('year',), ('custom', '2026-09-02', '2026-12-03'), ('custom', '2026-12-01', '2026-12-04'),
                    ('custom', '2026-11-10', '2026-11-09'), ('custom', None, '2026-11-09'), ('custom', '2026-11-1', '2026-11-09'),
                    ('custom', '2026-13-01', '2026-11-09'), ('custom', ['2026-11-01'], '2026-11-09')):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'Invalid dashboard range'):
                self.module.date_range(*bad)

    def test_people_sum_open_resolved_and_first_response_per_person(self):
        work = {'a@example.invalid': {'open': 3, 'overdue': 1, 'oldest_open': {'name': 'TKT-00001'}},
                '': {'open': 9, 'overdue': 9, 'oldest_open': {'name': 'TKT-00002'}},
                'b@example.invalid': {'open': 5, 'overdue': 0, 'oldest_open': {'name': 'TKT-00003'}}}
        resolved = [{'name': 'TKT-00010', 'assigned_to': 'a@example.invalid', 'creation': '2026-12-01 10:00:00', 'closed_at': '2026-12-01 12:00:00'},
                    {'name': 'TKT-00011', 'assigned_to': 'a@example.invalid', 'creation': '2026-12-01 10:00:00', 'closed_at': '2026-12-01 14:00:00'},
                    {'name': 'TKT-00012', 'assigned_to': 'a@example.invalid', 'creation': '2026-12-02 10:00:00', 'closed_at': '2026-12-02 10:00:00'},
                    {'name': 'TKT-00013', 'assigned_to': 'c@example.invalid', 'creation': '2026-12-02 10:00:00', 'closed_at': '2026-12-02 10:00:00'}]
        responses = [Record(name='TKT-00020', assigned_to='a@example.invalid', since='2026-12-01 10:00:00', first_reply='2026-12-01 10:10:00'),
                     Record(name='TKT-00021', assigned_to='a@example.invalid', since='2026-12-01 10:00:00', first_reply='2026-12-01 10:20:00'),
                     Record(name='TKT-00022', assigned_to='a@example.invalid', since='2026-12-01 10:00:00', first_reply=None),
                     Record(name='TKT-00023', assigned_to='d@example.invalid', since='2026-12-01 10:00:00', first_reply=None)]
        rows = self.module.people(work, resolved, responses)
        self.assertEqual([row['user'] for row in rows], ['b@example.invalid', 'a@example.invalid', 'c@example.invalid', 'd@example.invalid', ''],
                         'Most open first, Unassigned last')
        person = rows[1]
        self.assertEqual((person['open'], person['overdue'], person['resolved']), (3, 1, 3))
        self.assertEqual(person['resolution_avg'], 3 * 3600, 'A ticket created closed adds no zero to the average')
        self.assertEqual(person['first_response'], {'answered': 2, 'waiting': 1, 'avg': 900})
        self.assertEqual((rows[2]['resolved'], rows[2]['resolution_avg']), (1, None))
        self.assertEqual(rows[3]['first_response'], {'answered': 0, 'waiting': 1, 'avg': None})
        self.assertEqual((rows[4]['open'], rows[4]['oldest_open']), (9, {'name': 'TKT-00002'}))

    def test_open_work_counts_overdue_at_the_cutoff_and_finds_each_oldest_ticket(self):
        counts = [Record(assigned_to='a@example.invalid', tickets=4, oldest='2026-11-01 09:00:00'), Record(assigned_to=None, tickets=2, oldest='2026-12-03 08:00:00')]
        overdue = [Record(assigned_to='a@example.invalid', tickets=3)]
        oldest = [Record(name='TKT-00001', subject='Old', creation='2026-11-01 09:00:00', assigned_to='b@example.invalid'),
                  Record(name='TKT-00002', subject='Old', creation='2026-11-01 09:00:00', assigned_to='a@example.invalid'),
                  Record(name='TKT-00003', subject='Same time', creation='2026-11-01 09:00:00', assigned_to='a@example.invalid'),
                  Record(name='TKT-00004', subject='New', creation='2026-12-03 08:00:00', assigned_to=None)]
        self.f.get_list = Mock(side_effect=[counts, overdue, oldest])
        tickets = types.ModuleType('relay_core.tickets')
        tickets._status_names = Mock(return_value=['Open'])
        tickets.staff_filters = lambda filters, *groups: filters
        with patch.dict(sys.modules, {'relay_core.tickets': tickets}):
            work = self.module.open_work(datetime(2026, 12, 1, 12))
        self.assertEqual(work, {'a@example.invalid': {'open': 4, 'overdue': 3, 'oldest_open': {'name': 'TKT-00002', 'subject': 'Old', 'creation': '2026-11-01 09:00:00'}},
                                '': {'open': 2, 'overdue': 0, 'oldest_open': {'name': 'TKT-00004', 'subject': 'New', 'creation': '2026-12-03 08:00:00'}}})
        calls = self.f.get_list.call_args_list
        self.assertEqual(len(calls), 3, 'Three queries, none per person')
        self.assertEqual(calls[1].kwargs['filters']['creation'], ['<', datetime(2026, 12, 1, 12)])
        self.assertEqual(calls[2].kwargs['filters']['creation'], ['in', ['2026-11-01 09:00:00', '2026-12-03 08:00:00']])

    def test_open_work_groups_by_ticket_type_with_the_same_three_queries(self):
        counts = [Record(ticket_type='Complaint', tickets=2, oldest='2026-12-01 09:00:00'), Record(ticket_type=None, tickets=1, oldest='2026-12-03 08:00:00')]
        oldest = [Record(name='TKT-00001', subject='Old', creation='2026-12-01 09:00:00', ticket_type='Complaint'),
                  Record(name='TKT-00002', subject='New', creation='2026-12-03 08:00:00', ticket_type=None)]
        self.f.get_list = Mock(side_effect=[counts, [Record(ticket_type='Complaint', tickets=1)], oldest])
        tickets = types.ModuleType('relay_core.tickets')
        tickets._status_names = Mock(return_value=['Open'])
        tickets.staff_filters = lambda filters, *groups: filters
        with patch.dict(sys.modules, {'relay_core.tickets': tickets}):
            work = self.module.open_work(datetime(2026, 12, 2, 15), 'ticket_type')
        self.assertEqual(work, {'Complaint': {'open': 2, 'overdue': 1, 'oldest_open': {'name': 'TKT-00001', 'subject': 'Old', 'creation': '2026-12-01 09:00:00'}},
                                '': {'open': 1, 'overdue': 0, 'oldest_open': {'name': 'TKT-00002', 'subject': 'New', 'creation': '2026-12-03 08:00:00'}}})
        for call in self.f.get_list.call_args_list[:2]:
            self.assertEqual(call.kwargs['group_by'], 'ticket_type')
        self.assertEqual(self.f.get_list.call_args_list[2].kwargs['fields'], ['name', 'subject', 'creation', 'ticket_type'])

    def test_todo_cards_follow_the_type_order_and_add_no_type_only_when_it_has_tickets(self):
        self.f.get_all = Mock(return_value=[Record(name='Order', label='Orders', colour='blue'), Record(name='Complaint', label='', colour=None)])
        work = {'Complaint': {'open': 2, 'overdue': 1, 'oldest_open': {'name': 'TKT-00001'}}}
        cards = self.module.todo_types(work, {'Complaint': 3, '': 1}, {'Order': 2})
        self.assertEqual(cards, [
            {'ticket_type': 'Order', 'label': 'Orders', 'colour': 'blue', 'open': 0, 'overdue': 0, 'oldest_open': None, 'created_today': 0, 'closed_today': 2},
            {'ticket_type': 'Complaint', 'label': 'Complaint', 'colour': 'gray', 'open': 2, 'overdue': 1, 'oldest_open': {'name': 'TKT-00001'},
             'created_today': 3, 'closed_today': 0},
            {'ticket_type': '', 'label': 'No type', 'colour': 'gray', 'open': 0, 'overdue': 0, 'oldest_open': None, 'created_today': 1, 'closed_today': 0}])
        self.assertEqual(self.f.get_all.call_args.kwargs['order_by'], 'sort_order asc, name asc')
        self.assertEqual([card['ticket_type'] for card in self.module.todo_types({}, {}, {})], ['Order', 'Complaint'], 'No empty No type card')

    def test_today_counts_per_type_come_from_one_grouped_query_and_the_resolved_tickets(self):
        self.f.get_list = Mock(return_value=[Record(ticket_type='Order', tickets='2'), Record(ticket_type=None, tickets=1)])
        tickets = types.ModuleType('relay_core.tickets')
        tickets.staff_filters = lambda filters, *groups: [filters, *groups]
        start, end = datetime(2026, 12, 3), datetime(2026, 12, 4)
        with patch.dict(sys.modules, {'relay_core.tickets': tickets}):
            created = self.module.created_by_type(start, end)
        self.assertEqual(created, {'Order': 2, '': 1})
        self.assertEqual(self.f.get_list.call_args.kwargs['filters'], [{}, ['creation', '>=', start], ['creation', '<', end]])
        self.assertEqual(self.f.get_list.call_args.kwargs['group_by'], 'ticket_type')
        self.module.resolved_tickets = Mock(return_value=[{'name': 'TKT-00001', 'ticket_type': 'Order'}, {'name': 'TKT-00002', 'ticket_type': None},
                                                          {'name': 'TKT-00003', 'ticket_type': 'Order'}])
        self.assertEqual(self.module.closed_by_type(start, end), {'Order': 2, '': 1})
        self.module.resolved_tickets.assert_called_once_with(start, end)

    def test_todo_gives_the_user_their_queue_and_the_assignee_table_to_managers_only(self):
        work = {'a@example.invalid': {'open': 3, 'overdue': 1, 'oldest_open': {'name': 'TKT-00001'}},
                '': {'open': 9, 'overdue': 9, 'oldest_open': None}, 'b@example.invalid': {'open': 5, 'overdue': 0, 'oldest_open': None}}
        self.module.open_work = Mock(side_effect=lambda before, field='assigned_to': work if field == 'assigned_to' else {})
        self.module.todo_types = Mock(return_value=[])
        self.module.created_by_type = Mock(return_value={})
        self.module.closed_by_type = Mock(return_value={})
        result = self.module.todo()
        self.assertEqual(result['overdue_before'], '2026-12-02 15:00:00', '24 hours before now')
        self.assertEqual(result['today'], {'start': '2026-12-03 00:00:00', 'end': '2026-12-04 00:00:00'})
        self.assertEqual(result['mine'], work['a@example.invalid'])
        self.assertEqual((result['manager'], result['assignees']), (False, []), 'No per-person table without the manager role')
        self.module.open_work.assert_any_call(datetime(2026, 12, 2, 15), 'ticket_type')
        self.module.created_by_type.assert_called_once_with(datetime(2026, 12, 3), datetime(2026, 12, 4))
        self.permissions.can_manage.return_value = True
        self.f.session.user = 'nobody@example.invalid'
        result = self.module.todo()
        self.assertEqual(result['mine'], {'open': 0, 'overdue': 0, 'oldest_open': None})
        self.assertEqual([(row['user'], row['open']) for row in result['assignees']],
                         [('b@example.invalid', 5), ('a@example.invalid', 3), ('', 9)], 'Most open first, Unassigned last')

    def test_todo_is_refused_without_ticket_access(self):
        self.permissions.require_access.side_effect = PermissionError('Not permitted')
        self.f.get_list = Mock()
        with self.assertRaises(PermissionError):
            self.module.todo()
        self.f.get_list.assert_not_called()

    def test_group_rows_are_capped_and_ordered_by_open_tickets(self):
        found = [Record(value=f'Group {index:02d}', ticket_type='', open=index % 7, created=index) for index in range(40)]
        found += [Record(value='', ticket_type='Complaint', open=9, created=1), Record(value='', ticket_type='', open=1, created=2)]
        rows = self.module.group_rows(found)
        self.assertEqual(len(rows), self.module.MAX_GROUPS)
        self.assertEqual(rows[0], {'value': '', 'label': 'Not set', 'open': 10, 'created': 3,
                                   'types': [{'ticket_type': 'Complaint', 'open': 9, 'created': 1}, {'ticket_type': '', 'open': 1, 'created': 2}]})
        opens = [row['open'] for row in rows]
        self.assertEqual(opens, sorted(opens, reverse=True))

    def test_types_the_user_cannot_browse_fold_into_one_group_without_links(self):
        rows = [Record(dt='Customer', ticket_type='', open=2, created=1), Record(dt='Supplier', ticket_type='Complaint', open=1, created=0),
                Record(dt='Lead', ticket_type='Complaint', open=3, created=2), Record(dt='', ticket_type='', open=1, created=1)]
        self.f.db = types.SimpleNamespace(sql=Mock(return_value=rows))
        tickets = types.ModuleType('relay_core.tickets')
        tickets._status_names = Mock(return_value=['Open'])
        groups_module = types.ModuleType('relay_core.business_groups')
        groups_module.identifier = lambda value: value
        self.module.business_types = Mock(return_value=[('Customer', 'Customers', '')])
        self.module.field_label = Mock(return_value='')
        with patch.dict(sys.modules, {'relay_core.tickets': tickets, 'relay_core.business_groups': groups_module}):
            groups = self.module.ticket_groups('SELECT name FROM `tabRelay Ticket`', {'start': 1, 'end': 2})
        self.assertEqual([(group['business_doctype'], group['label'], group['linked'], group['open'], group['created']) for group in groups],
                         [('Customer', 'Customers', True, 2, 1), (None, 'Other business types', False, 4, 2), ('', 'Not linked', True, 1, 1)])
        self.assertEqual(groups[1]['types'], [{'ticket_type': 'Complaint', 'open': 4, 'created': 2}], 'One row per ticket type')
        self.assertEqual(self.f.db.sql.call_count, 1, 'No grouping query for a type without a grouping field')

    def test_averages_round_and_are_null_without_samples(self):
        self.assertIsNone(self.module.average([]))
        self.assertEqual(self.module.average([1, 2]), 2)
        self.assertEqual(self.module.count_values(None), dict.fromkeys(self.module.COUNTS, 0))
        self.assertEqual(self.module.count_values({'needs_reply': '4', 'waiting': None}), {'needs_reply': 4, 'waiting': 0, 'unread_chats': 0, 'unread_messages': 0})


class FirstResponseQueryTests(unittest.TestCase):
    def test_the_chat_is_read_before_the_actions_whatever_the_table_sizes_say(self):
        from relay_core import ticket_dashboard as dashboard
        for db_type, join in (('mariadb', 'STRAIGHT_JOIN'), ('postgres', ' JOIN')):
            db = Mock(db_type=db_type)
            with patch.object(dashboard, 'frappe', Mock(db=db)), patch('relay_core.timeline.index_hint', return_value=''), \
                    patch('relay_core.timeline.timeline_sql', return_value='m.relay_timeline_time'):
                dashboard.first_responses('SELECT 1', {})
            query = db.sql.call_args.args[0]
            self.assertEqual(query.count(f'{join} `tabRelay Message Action` a'), 2)
            self.assertEqual('STRAIGHT_JOIN' in query, db_type == 'mariadb')

    def test_the_minute_job_of_lost_transcripts_has_its_index(self):
        from relay_core.relay_core.doctype.relay_message import relay_message
        with patch.object(relay_message, 'frappe') as frappe:
            relay_message.on_doctype_update()
        frappe.db.add_index.assert_any_call('Relay Message', ['transcript_status', 'modified'], 'relay_transcript_pending')


if __name__ == '__main__':
    unittest.main()
