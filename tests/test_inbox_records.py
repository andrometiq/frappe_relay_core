"""Inbox rows by business record from Relay Chat: one permission-checked list query, plain search and a stable cursor."""
import datetime
import unittest
from unittest.mock import MagicMock, Mock, patch

import frappe.utils
from frappe import _dict
from frappe.query_builder.utils import get_query_builder
from relay_core import inbox_records
from test_contact_primary import fake_frappe

CHAT = 'Relay Chat'
AT = datetime.datetime(2026, 10, 28, 10, 0)


def chat(name, doctype='Customer', record='C1', at=AT, **values):
    return _dict(name=name, business_doctype=doctype, business_name=record, title=values.pop('title', record), last_contact='R1',
                 last_message_preview='Hi', last_message_at=at, last_channel='CH-1', **{'unread_count': 0, **values})


class InboxRecordTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('relay_core.business_access.allowed_types', return_value={'Customer'}))
        self.enterContext(patch('relay_core.business_groups.title_field', return_value='customer_name'))
        self.fake = fake_frappe()
        self.fake.qb = MagicMock(wraps=get_query_builder('mariadb'))
        self.fake.qb.DocType = get_query_builder('mariadb').DocType
        self.fake.utils.get_datetime = frappe.utils.get_datetime
        self.fake.get_list.side_effect = self.get_list
        self.fake.get_all.return_value = []
        self.chats = []
        self.enterContext(patch.object(inbox_records, 'frappe', self.fake))
        self.enterContext(patch('relay_core.inbox.frappe', self.fake))
        self.endpoints = self.enterContext(patch.object(inbox_records, 'record_endpoints', return_value={}))
        self.titles = self.enterContext(patch('relay_core.endpoint_labels.contact_titles', return_value={}))
        self.enterContext(patch('relay_core.relay_chats.title', side_effect=lambda key:
            next((row.title for row in self.chats if (row.business_doctype, row.business_name) == key), key[1])))

    def get_list(self, doctype, **kwargs):
        if doctype == 'Relay Channel':
            return [('CH-1', 'WhatsApp')]
        if kwargs.get('fields') == [{'COUNT': '*', 'as': 'total'}]:
            return [_dict(total=1)]
        return self.chats

    def chat_call(self):
        return [call for call in self.fake.get_list.call_args_list if call.args[0] == CHAT][-1]

    def test_every_word_must_be_in_the_name_in_any_order(self):
        values = inbox_records.search_values('Kestrel traders')
        self.assertEqual({values['word0'], values['word1']}, {'%Kestrel%', '%traders%'})
        self.assertNotIn('endpoint', values, 'A name never searches numbers')
        sql = self.fake.qb.from_('Relay Contact').select('name').where(inbox_records.contact_search('Kestrel traders')).get_sql()
        self.assertIn("LIKE '%Kestrel%' AND", sql)
        self.assertIn("LIKE '%traders%'", sql)

    def test_a_number_or_email_matches_the_chat_endpoints(self):
        self.assertEqual(inbox_records.search_values('+91 98765 43210')['endpoint'], '%919876543210%')
        self.assertEqual(inbox_records.search_values('ann@example.invalid')['endpoint'], '%ann@example.invalid%')
        sql = self.fake.qb.from_('Relay Contact').select('name').where(inbox_records.contact_search('98765')).get_sql()
        self.assertIn("`endpoint` LIKE '%98765%'", sql)

    def test_a_limit_sets_the_page_size_up_to_the_maximum(self):
        self.chats = [chat('RC-1', title='Kestrel Traders')]
        for limit, size in ((None, inbox_records.PAGE), ('60', 60), (500, inbox_records.MAX_PAGE), (0, 1), ('bad', inbox_records.PAGE)):
            with self.subTest(limit=limit):
                inbox_records.page(**({} if limit is None else {'limit': limit}))
                self.assertEqual(self.chat_call().kwargs['limit_page_length'], size + 1)

    def test_search_text_cannot_act_as_a_wildcard(self):
        self.assertEqual(inbox_records.search_values('50%_off')['word0'], '%50\\%\\_off%')
        self.assertIn("LIKE '%50\\%\\_off%'", inbox_records.search_filters('50%_off')[0].get_sql())

    def test_a_search_finds_business_records_by_title_or_name(self):
        self.chats = [chat('RC-1', title='Kestrel Traders')]
        rows = inbox_records.page(query='Kestrel Traders')['items']
        search = self.chat_call().kwargs['filters'][-1].get_sql(quote_char='`')
        self.assertIn('`customer_name` LIKE', search)
        self.assertIn("OR `business_name` LIKE '%Kestrel%Traders%'", search)
        self.assertEqual([(row['kind'], row['doctype'], row['record'], row['title']) for row in rows],
                         [('business', 'Customer', 'C1', 'Kestrel Traders')])

    def test_a_number_search_also_finds_chats_whose_last_writer_has_it(self):
        self.fake.qb.from_ = MagicMock()
        self.fake.qb.from_.return_value.select.return_value.where.return_value.limit.return_value.run.return_value = [('R7',)]
        self.assertEqual(inbox_records.search_filters('98765 43210')[-1], [CHAT, 'last_contact', 'in', ['R7']])

    def test_the_list_is_one_permission_checked_query_newest_first(self):
        inbox_records.page(mode='unread', channels=['CH-1'], business_type='Customer', business_name='C1', contacts=['R1'])
        call = self.chat_call()
        self.assertEqual(sum(1 for row in self.fake.get_list.call_args_list if row.args[0] == CHAT), 1)
        self.assertEqual(call.kwargs['order_by'], 'last_message_at desc, name desc')
        self.assertEqual(call.kwargs['limit_page_length'], inbox_records.PAGE + 1)
        self.assertEqual(call.kwargs['filters'], [[CHAT, 'is_unread', '=', 1], [CHAT, 'business_doctype', '=', 'Customer'],
                                                  [CHAT, 'business_name', '=', 'C1'], [CHAT, 'last_channel', 'in', ['CH-1']],
                                                  [CHAT, 'last_contact', 'in', ['R1']]])
        self.fake.get_all.assert_not_called()

    def test_tabs_and_record_filters(self):
        self.assertEqual(inbox_records.scope_filters('read'), [[CHAT, 'is_unread', '=', 0]])
        for mode, business_type in [('unlinked', None), ('all', 'none')]:
            filters = inbox_records.scope_filters(mode, business_type=business_type)
            self.assertEqual(filters[0], [CHAT, 'business_doctype', '=', 'Relay Contact'])
            sql = filters[1].get_sql(quote_char='`')
            self.assertIn('NOT EXISTS', sql)
            self.assertIn('`tabRelay Contact`', sql)
            self.assertIn('`tabDynamic Link`', sql)
            self.assertIn("`parentfield`='links'", sql)
            self.assertIn('`enabled`=1', sql)
            self.assertNotIn('primary', sql)
        self.assertEqual(inbox_records.scope_filters('all'), [])

    def test_the_cursor_neither_repeats_nor_skips_rows_that_share_a_time(self):
        self.chats = [chat(f'RC-{index}', record=f'C{index}', at=AT if index > 28 else AT + datetime.timedelta(minutes=40 - index))
                      for index in range(31)]
        result = inbox_records.page()
        self.assertEqual(len(result['items']), inbox_records.PAGE)
        at, names = inbox_records.decode_cursor(result['next']['after'])
        self.assertEqual((at, names), (AT, ['RC-29']))
        self.chats = []
        inbox_records.page(after=result['next']['after'])
        self.assertEqual(self.chat_call().kwargs['filters'], [[CHAT, 'last_message_at', '<=', AT], [CHAT, 'name', 'not in', ['RC-29']]])
        for tampered in ('[]', '["2026-10-28", []]', '["x", ["a"]]', 'not json', '[1, ["a"]]'):
            with self.subTest(tampered=tampered), self.assertRaises(ValueError):
                inbox_records.decode_cursor(tampered)

    def test_a_chat_without_a_record_opens_as_its_contact(self):
        self.chats = [chat('RC-1', doctype='Relay Contact', record='R9', title='+91 98765')]
        self.fake.get_all.side_effect = lambda doctype, **kwargs: (
            [('R9', 'CONTACT-9')] if doctype == 'Relay Contact' else [_dict(relay_contact='R9', starred=1, folder='F1')])
        with patch('relay_core.contacts.linked_contacts', return_value=set()), patch('relay_core.inbox.state_key', side_effect=str):
            row = inbox_records.page()['items'][0]
        self.assertEqual((row['kind'], row['name'], row['contact'], row['display_name']), ('contact', 'R9', 'CONTACT-9', '+91 98765'))
        self.assertEqual((row['unlinked'], row['starred'], row['folder'], row['provider']), (True, 1, 'F1', 'WhatsApp'))

    def test_a_chat_saved_under_its_telegram_chat_id_shows_its_linked_mobile(self):
        self.chats = [chat('RC-1', doctype='Relay Contact', record='R9', title='55012345'), chat('RC-2', record='C2', title='Acme')]
        self.titles.return_value = {'R9': '+919000001234'}
        self.fake.get_all.side_effect = lambda doctype, **kwargs: [('R9', 'CONTACT-9')] if doctype == 'Relay Contact' else []
        with patch('relay_core.contacts.linked_contacts', return_value=set()), patch('relay_core.inbox.state_key', side_effect=str):
            first, second = inbox_records.page()['items']
        self.titles.assert_called_once_with({'R9': '55012345'})
        self.assertEqual((first['title'], first['display_name']), ('+919000001234', '+919000001234'), 'The numeric chat id is never the row title')
        self.assertEqual(second['title'], 'Acme', 'Record rows keep their record title')

    def test_a_row_marks_its_channels_and_the_ones_holding_unread_messages(self):
        self.chats = [chat('RC-1', unread_count=2, last_message='MSG-9'), chat('RC-2', record='C2')]
        self.endpoints.return_value = {('Customer', 'C1'): {('CH-1', '911'), ('CH-1', '922'), ('CH-X', 'hidden')}}
        tickets = [_dict(business_doctype='Customer', business_name='C1')] * 2

        def get_all(doctype, **kwargs):
            return {'Relay Message': [('MSG-9', 'Incoming')], 'Relay Ticket Status': ['Open']}.get(doctype, [])
        self.fake.get_all.side_effect = get_all
        self.fake.get_list.side_effect = lambda doctype, **kwargs: tickets if doctype == 'Relay Ticket' else self.get_list(doctype, **kwargs)
        with patch('relay_core.relay_chats.unread_by_chat', return_value={('Customer', 'C1'): {('R1', 'CH-1', '922'): (1, 'MSG-9', 'MSG-9')}}) as scan:
            first, second = inbox_records.page()['items']
        self.assertEqual(first['threads'], [{'channel': 'CH-1', 'provider': 'WhatsApp', 'endpoint': '922', 'unread': True},
                                            {'channel': 'CH-1', 'provider': 'WhatsApp', 'endpoint': '911', 'unread': False}],
                         'Unread threads come first and unreadable channels are left out')
        self.assertEqual((first['last_direction'], first['open_tickets']), ('Incoming', 2))
        self.assertEqual((second['threads'], second['last_direction'], second['open_tickets']), ([], None, 0))
        scan.assert_called_once_with([('Customer', 'C1')])
        ticket_filters = next(c.kwargs['filters'] for c in self.fake.get_list.call_args_list if c.args[0] == 'Relay Ticket')
        self.assertEqual(ticket_filters[-1], [['ai_disabled', '=', 1], 'or', ['active_scope_key', 'is', 'not set']],
                         'Episodes AI still owns are not counted as open tickets')

    def test_counts_use_the_same_unlinked_predicate_as_the_directory(self):
        self.chats = [_dict(business_doctype='Customer', total=5, unread=2, messages=7),
                      _dict(business_doctype='Relay Contact', total=3, unread=1, messages=1)]
        with patch.object(inbox_records, 'assigned_count', return_value=0):
            self.assertEqual(inbox_records.counts(['CH-1']), {'all': 8, 'unread': 3, 'read': 5, 'unlinked': 1, 'mine': 0, 'unread_messages': 8})
        calls = [call for call in self.fake.get_list.call_args_list if call.args[0] == CHAT]
        self.assertEqual(calls[1].kwargs['filters'][-1].get_sql(), inbox_records.scope_filters('unlinked')[-1].get_sql())
        call = calls[0]
        self.assertEqual(call.kwargs['group_by'], 'business_doctype')
        self.assertEqual(call.kwargs['filters'], [[CHAT, 'last_channel', 'in', ['CH-1']]])

    def test_assigned_to_me_counts_the_rows_of_my_assigned_chats_under_the_same_filters(self):
        with patch('relay_core.inbox.chosen_contacts', return_value=['R1', 'R2']) as chosen:
            self.assertEqual(inbox_records.assigned_count(['CH-1'], 'Customer'), 1)
        chosen.assert_called_once_with(assigned='me')
        self.assertEqual(self.chat_call().kwargs['filters'], [[CHAT, 'business_doctype', '=', 'Customer'], [CHAT, 'last_channel', 'in', ['CH-1']],
                                                              [CHAT, 'last_contact', 'in', ['R1', 'R2']]])
        self.fake.get_list.reset_mock()
        with patch('relay_core.inbox.chosen_contacts', return_value=[]):
            self.assertEqual(inbox_records.assigned_count(), 0)
        self.assertEqual(self.fake.get_list.call_count, 0, 'No assigned chat needs no count query')


    def test_reply_states_and_groups_narrow_the_rows_and_every_count(self):
        self.enterContext(patch('relay_core.chat_conditions.frappe', self.fake))
        self.enterContext(patch('relay_core.business_groups.frappe', self.fake))
        self.enterContext(patch('relay_core.business_groups.configuration', return_value=['customer_group']))
        self.fake.get_all.side_effect = lambda doctype, **kwargs: ['Open', 'Waiting'] if doctype == 'Relay Ticket Status' else []
        readable = get_query_builder('mariadb').DocType('Relay Ticket')
        self.fake.qb.get_query = Mock(return_value=get_query_builder('mariadb').from_(readable).select(readable.name)
                                      .where(readable.assigned_to == 'reader@example.invalid'))
        needed = inbox_records.scope_filters(reply='needed')[0].get_sql(quote_char='`')
        self.assertIn("EXISTS", needed)
        self.assertIn("`tabRelay Message`.`name`=`tabRelay Chat`.`last_message` AND `tabRelay Message`.`direction`='Incoming'", needed)
        waiting = inbox_records.scope_filters(reply='waiting')[0].get_sql(quote_char='`')
        self.assertIn("`direction`='Outgoing'", waiting)
        self.assertIn("`tabRelay Ticket`.`business_doctype`=`tabRelay Chat`.`business_doctype`", waiting)
        self.assertIn("`ticket_status` IN ('Open','Waiting')", waiting)
        self.assertIn("`tabRelay Ticket Message`.`idx`=1", waiting, 'A chat without a record has the ticket of its first message')
        self.assertIn("`ai_disabled`=1", waiting, 'Episodes AI still owns do not make a chat wait')
        self.assertEqual(waiting.count("`assigned_to`='reader@example.invalid'"), 2, 'Only tickets the user reads make a chat wait')
        self.fake.qb.get_query.assert_called_with('Relay Ticket', fields=[readable.name], ignore_permissions=False, order_by='')
        group = inbox_records.scope_filters(business_type='Customer', group='Retail')
        self.assertEqual(group[0], [CHAT, 'business_doctype', '=', 'Customer'])
        self.assertEqual(group[1].get_sql(quote_char='`'), "`business_name` IN (SELECT `name` FROM `tabCustomer` WHERE `customer_group`='Retail')")
        unset = inbox_records.scope_filters(business_type='Customer', group='')[1].get_sql(quote_char='`')
        self.assertIn("`customer_group` IS NULL OR `customer_group`=''", unset)
        for bad in (dict(reply='later'), dict(group='Retail'), dict(business_type='none', group='Retail'),
                    dict(business_type='Customer', group='x' * 141)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                inbox_records.scope_filters(**bad)
        self.chats = []
        inbox_records.page(reply='needed', business_type='Customer', group='Retail')
        self.assertEqual(len(self.chat_call().kwargs['filters']), 3)
        self.fake.get_list.reset_mock()
        with patch.object(inbox_records, 'assigned_count', return_value=0) as assigned:
            inbox_records.counts(None, 'Customer', reply='waiting', group='Retail')
        assigned.assert_called_once_with(None, 'Customer', None, reply='waiting', group='Retail')
        for call in [call for call in self.fake.get_list.call_args_list if call.args[0] == CHAT]:
            self.assertIn("`direction`='Outgoing'", call.kwargs['filters'][1].get_sql(quote_char='`'))

    def test_multi_level_group_path_and_batch_title_fetching(self):
        import json as _json
        self.fake.parse_json = _json.loads
        self.enterContext(patch('relay_core.business_groups.frappe', self.fake))
        self.enterContext(patch('relay_core.business_groups.configuration', return_value=['territory', 'customer_group']))
        path_filters = inbox_records.scope_filters(
            business_type='Customer',
            group_path='[{"field": "territory", "value": "India"}, {"field": "customer_group", "value": "Retail"}]',
        )
        sql = path_filters[1].get_sql(quote_char='`')
        self.assertIn("`territory`='India'", sql)
        self.assertIn("`customer_group`='Retail'", sql)
        with self.assertRaises(ValueError):
            inbox_records.scope_filters(business_type='Customer', group='Retail',
                                        group_path='[{"field": "territory", "value": "India"}]')
        with self.assertRaises(ValueError):
            inbox_records.scope_filters(group_path='[{"field": "territory", "value": "India"}]')
        # Batch title fetch: 2 Customers + 1 Supplier -> 1 get_all per DocType (never N+1 relay_chats.title).
        self.chats = [chat('RC-1', doctype='Customer', record='C1', title='Old C1'),
                      chat('RC-2', doctype='Customer', record='C2', title='Old C2'),
                      chat('RC-3', doctype='Supplier', record='S1', title='Old S1')]
        get_all_calls = []

        def fake_get_all(doctype, **kwargs):
            get_all_calls.append((doctype, kwargs.get('filters')))
            if doctype == 'Customer':
                return [('C1', 'Live C1'), ('C2', 'Live C2')]
            if doctype == 'Supplier':
                return [('S1', 'Live S1')]
            return []

        self.fake.get_all.side_effect = fake_get_all
        with patch('relay_core.relay_chats.title', side_effect=AssertionError('N+1 title() must not be called')):
            rows = inbox_records.items(self.chats)
        self.assertEqual([row['title'] for row in rows], ['Live C1', 'Live C2', 'Live S1'])
        title_calls = [dt for dt, _ in get_all_calls if dt in ('Customer', 'Supplier')]
        self.assertEqual(title_calls, ['Customer', 'Supplier'])


if __name__ == '__main__':
    unittest.main()
