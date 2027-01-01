"""Ticket numbers in notes: which text is a number, permission-checked lookup and the search behind "#"."""
import json
import types
import unittest
from unittest.mock import Mock, patch

from relay_core import ticket_refs


class Row(dict):
    __getattr__ = dict.get


class TicketReferenceTests(unittest.TestCase):
    def setUp(self):
        def throw(message, exception=ValueError):
            raise exception(message)
        self.f = types.SimpleNamespace(throw=throw, parse_json=json.loads, get_list=Mock(return_value=[]), get_doc=Mock(), _dict=Row,
                                       db=types.SimpleNamespace(get_value=Mock(return_value='RELAY-CON-0000000001')))
        self.access = Mock()
        self.enterContext(patch.multiple(ticket_refs, frappe=self.f, require_access=self.access))

    def test_only_whole_ticket_numbers_count(self):
        text = 'TKT-00042, #TKT-00043 (TKT-00042) TKT-12 XTKT-00044 TKT-00045-2 ?ticket=TKT-00046 tkt-00047'
        self.assertEqual(ticket_refs.numbers(text, None, 'TKT-00048.'), ['TKT-00042', 'TKT-00043', 'TKT-00048'])

    def test_resolve_reads_all_names_in_one_permission_checked_call(self):
        self.f.get_list.return_value = [Row(name='TKT-00042')]
        self.assertEqual(ticket_refs.resolve('["TKT-00042", "TKT-00099"]'), {'items': [{'name': 'TKT-00042'}]})
        self.access.assert_called_once_with()
        self.f.get_list.assert_called_once()
        self.assertEqual(self.f.get_list.call_args.kwargs['filters'], {'name': ['in', ['TKT-00042', 'TKT-00099']]})
        self.assertNotIn('ignore_permissions', self.f.get_list.call_args.kwargs)

    def test_resolve_refuses_other_names_too_many_and_a_user_without_access(self):
        for names in ('"TKT-00042"', '[1]', '["CUST-1"]', json.dumps(['TKT-00042'] * 51)):
            with self.subTest(names=names), self.assertRaises(ValueError):
                ticket_refs.resolve(names)
        self.access.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            ticket_refs.resolve([])
        with self.assertRaises(PermissionError):
            ticket_refs.search('late')

    def test_a_word_matches_the_title_or_a_part_of_the_number(self):
        self.assertEqual(ticket_refs.word_filters('late 42%', ('subject',)), [['subject', 'like', '%late%'], ['subject', 'like', '%42\\%%']])
        for word in ('1042', 'TKT-01042', 'tkt-1042'):
            self.assertEqual(ticket_refs.word_filters(word, ('subject', 'brief'))[0][-1], ['name', 'like', '%' + word[-4:].rjust(len(word.split('-')[-1]), '0') + '%'])

    def test_search_lists_the_customers_tickets_first_without_the_open_one(self):
        ticket = Row(business_doctype='Customer', business_name='C1', messages=[], check_permission=Mock())
        self.f.get_doc.return_value = ticket
        self.f.get_list.side_effect = [[Row(name='TKT-00002')], [Row(name='TKT-00009')]]
        found = ticket_refs.search('late', ticket='TKT-00001')['items']
        ticket.check_permission.assert_called_once_with('read')
        self.assertEqual([(row['name'], row['same_customer']) for row in found], [('TKT-00002', True), ('TKT-00009', False)])
        own, others = [call.kwargs['filters'] for call in self.f.get_list.call_args_list]
        self.assertIn(['business_name', '=', 'C1'], own)
        self.assertIn(['name', 'not in', ['TKT-00001']], own)
        self.assertIn(['name', 'not in', ['TKT-00002', 'TKT-00001']], others)
        self.assertEqual(self.f.get_list.call_args.kwargs['limit_page_length'], 7)

    def test_search_in_a_chat_uses_its_record_and_contact(self):
        with patch('relay_core.business_access.primary', return_value=('Customer', 'C1')), \
                patch('relay_core.tickets.contact_tickets', return_value=['TKT-00003']) as chat:
            self.assertEqual(ticket_refs.customer_scopes('', 'RELAY-CON-0000000001'),
                             [{'business_doctype': 'Customer', 'business_name': 'C1'}, {'name': ['in', ['TKT-00003']]}])
            chat.side_effect = PermissionError
            with self.assertRaises(PermissionError):
                ticket_refs.search('late', contact='RELAY-CON-0000000001')


if __name__ == '__main__':
    unittest.main()
