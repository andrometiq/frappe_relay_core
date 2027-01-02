"""Ticket service boundary tests; no site data is created."""
import importlib.util
from pathlib import Path
import sys
import json
import types
import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock, call, patch

import relay_core.inbound  # noqa: F401
import relay_core.ticket_chat  # noqa: F401  Loads with the real frappe, before the tests replace it.
import relay_core.ticket_problems  # noqa: F401
import relay_core.ticket_refs  # noqa: F401

class TicketTests(unittest.TestCase):
    def setUp(self):
        def throw(message, exception=ValueError): raise exception(message)
        self.f = types.SimpleNamespace(get_roles=lambda: ['Relay Communication User'], throw=throw, whitelist=lambda **kw: lambda fn: fn, get_doc=Mock(),
                                       has_permission=lambda doctype, ptype='read', **kwargs: False)
        spec = importlib.util.spec_from_file_location('tested_tickets', Path('relay_core/tickets.py'))
        self.api = types.ModuleType('relay_core.api')
        def reference(value, prefix):
            import re
            pattern = 'TKT-[0-9]{5,}' if prefix == 'TKT' else 'RELAY-'+prefix+'-[0-9]{10}'
            if not isinstance(value, str) or not re.fullmatch(pattern, value):
                throw('Invalid reference')
        self.api.validate_reference = reference
        def page_size(limit, maximum=200):
            if isinstance(limit, bool) or not str(limit).isdigit() or not 1 <= int(limit) <= maximum:
                throw('Invalid page size')
            return int(limit)
        self.api.page_size = page_size
        self.module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'frappe':self.f, 'relay_core.api':self.api}):
            spec.loader.exec_module(self.module)
        self.module.require_access = Mock()
        self.module.readable_contact = Mock()
        self.contact_titles, self.module.contact_titles = self.module.contact_titles, Mock()
        self.group_tickets = self.module.group_tickets
        self.can_take, self.module.can_take = self.module.can_take, Mock(return_value=False)
        self.enterContext(patch.object(relay_core.ticket_problems, 'frappe', self.f))
        self.open_parts = self.enterContext(patch.object(relay_core.ticket_problems, 'open_parts', return_value=[]))
        self.conversation_ticket = self.enterContext(patch.object(relay_core.ticket_problems, 'conversation_ticket', return_value=None))
        self.module.ticket_settings = Mock()
        self.module.ticket_chat = Mock()
        self.module.ticket_chat.open_chats.return_value = {}
        self.module.ticket_settings.is_closed.side_effect = lambda doc: doc.get('ticket_status') == 'Closed'
        self.module.ticket_settings.status_of.side_effect = lambda status_type: status_type
        self.message = types.SimpleNamespace(name='RELAY-MSG-0000000001',relay_contact='RELAY-CON-0000000001',channel='RELAY-CH-0000000001',check_permission=Mock(), apply_fieldlevel_read_permissions=Mock())
        self.contact = types.SimpleNamespace(check_permission=Mock())
        self.f.get_doc.side_effect = lambda doctype, name: self.message if doctype == 'Relay Message' else self.contact
        self.doc = types.SimpleNamespace(subject='Payment query', brief='Review attached evidence', ticket_status='Open', owner='Sim Staff', messages=[types.SimpleNamespace(message=self.message.name)])
        self.check_business, self.module.check_business = self.module.check_business, Mock()
        self.reference = self.enterContext(patch('relay_core.business_access.reference', return_value=None))

        self.doc.get_doc_before_save=lambda:None
        self.doc.has_permission=Mock(return_value=True)
        self.doc.get=lambda key:getattr(self.doc,key,None)
        self.f.PermissionError = PermissionError
        self.f.DoesNotExistError = LookupError
        self.f.get_all = Mock(return_value=[])
        self.f.db = types.SimpleNamespace(get_value=Mock(return_value='Sim Person'), get_single_value=Mock(return_value=None))
        self.f.utils = types.SimpleNamespace(cint=lambda value: int(value or 0))

    def test_create_stores_exactly_selected_messages(self):
        names = [self.message.name, 'RELAY-MSG-0000000002']
        inserted = Record(name='TKT-00002', ticket_status='Open', insert=Mock())
        self.f.get_doc.side_effect = None; self.f.get_doc.return_value = inserted
        with patch('relay_core.ticket_tags.message_business', return_value=('Customer', 'LOCAL-1')):
            result = self.module.create('Delivery issue', names)
        payload = self.f.get_doc.call_args.args[0]
        self.assertEqual(payload['messages'], [{'message': name} for name in names])
        self.assertEqual((payload['business_doctype'], payload['business_name']), ('Customer', 'LOCAL-1'))
        inserted.insert.assert_called_once()
        self.assertEqual(result['name'], 'TKT-00002')

    def test_a_repeated_create_request_key_returns_the_first_ticket(self):
        import contextlib
        import relay_core
        inserted = Record(name='TKT-00002', ticket_status='Open', insert=Mock())
        self.f.get_doc.side_effect = None; self.f.get_doc.return_value = inserted
        stored = {}
        self.f.db.get_value = Mock(side_effect=lambda doctype, filters, *args, **kwargs: stored.get(filters['request_key']))
        self.f.db.commit = Mock(side_effect=lambda: stored.setdefault(self.f.get_doc.call_args.args[0]['request_key'],
                                                                      Record(name='TKT-00002', ticket_status='Open')))
        locks = types.SimpleNamespace(lock=Mock(side_effect=lambda *args, **kwargs: contextlib.nullcontext()))
        messaging = types.SimpleNamespace(request_hash=lambda key: 'user-' + key)
        with patch('relay_core.ticket_tags.message_business', return_value=('Customer', 'LOCAL-1')), \
                patch.object(relay_core, 'locks', locks, create=True), patch.dict(sys.modules, {'relay_core.messaging': messaging}):
            results = [self.module.create('Delivery issue', [self.message.name], request_key='key-1') for _ in range(2)]
        self.assertEqual(results, [{'name': 'TKT-00002', 'ticket_status': 'Open'}] * 2)
        inserted.insert.assert_called_once()
        self.assertEqual(self.f.get_doc.call_args.args[0]['request_key'], 'user-key-1')

    def test_ai_evidence_appends_idempotently_and_uses_existing_decision(self):
        message = Record(name='RELAY-MSG-0000000002', direction='Incoming', content='Please replace the damaged parcel')
        first = Record(name=self.message.name, content='Please help')
        ticket = Record(name='TKT-00002', subject='Please help', brief='Please help', messages=[Record(message=first.name)])
        ticket.append = lambda field, row: ticket.messages.append(Record(**row))
        self.f.get_doc.side_effect = lambda *args, **kw: first
        run = Record(decision='{"reason":"Customer wants a replacement for the damaged parcel."}')
        for _ in range(2): self.module.enrich_episode(ticket, message, run)
        self.assertEqual([row.message for row in ticket.messages], [first.name, message.name])
        self.assertEqual(ticket.subject, 'Customer wants a replacement for the damaged parcel.')
        self.assertEqual(ticket.brief, ticket.subject)

    def test_ai_does_not_overwrite_human_edits_even_if_restored_to_fallback(self):
        message = Record(name=self.message.name, direction='Incoming', content='Please help')
        ticket = Record(name='TKT-00002', subject='Please help', brief='Staff instructions', messages=[Record(message=message.name)])
        self.f.get_doc.side_effect = lambda *args, **kw: message
        self.f.get_all.return_value = ['{"changed":[["subject","Edited","Please help"]]}']
        self.module.enrich_episode(ticket, message, Record(decision='{"reason":"Replace damaged parcel"}'))
        self.assertEqual((ticket.subject, ticket.brief), ('Please help', 'Staff instructions'))

    def test_ai_plain_fallback_and_evidence_beyond_manual_limit(self):
        message = Record(name='RELAY-MSG-0000000051', direction='Incoming', content='<b>Replace</b>\n  damaged parcel')
        ticket = Record(name='TKT-00002', subject='Human title', brief='Human brief', messages=[Record(message=str(n)) for n in range(50)])
        ticket.append = lambda field, row: ticket.messages.append(Record(**row))
        self.f.get_doc.side_effect = lambda *args, **kw: Record(content='Original')
        self.module.enrich_episode(ticket, message)
        self.assertEqual(len(ticket.messages), 51)
        self.assertEqual(ticket.subject, 'Human title')
        self.module.enrich_episode(ticket, message, new=True)
        self.assertEqual((ticket.subject, ticket.brief), ('Replace damaged parcel', 'Replace damaged parcel'))

    def test_new_episode_takes_a_configured_type_from_the_decision_and_ignores_others(self):
        self.module.ticket_settings.type_names.return_value = ['General', 'Return / Exchange']
        message = Record(name=self.message.name, direction='Incoming', content='Please help')
        for named, expected in (('Return / Exchange', 'Return / Exchange'), ('Refund', None), (7, None)):
            with self.subTest(named=named):
                ticket = Record(name='TKT-00002', messages=[Record(message=message.name)])
                run = Record(decision=json.dumps({'reason': 'Replace damaged parcel', 'ticket_type': named}))
                self.module.enrich_episode(ticket, message, run, new=True)
                self.assertEqual(ticket.ticket_type, expected)

    def test_decision_type_fills_only_an_empty_type_that_no_person_changed(self):
        self.module.ticket_settings.type_names.return_value = ['General', 'Return / Exchange']
        message = Record(name=self.message.name, direction='Incoming', content='Please help')
        self.f.get_doc.side_effect = lambda *args, **kw: message
        run = Record(decision='{"reason":"Please help","ticket_type":"Return / Exchange"}')
        cases = (('General', [], 'General'), (None, ['{"changed":[["ticket_type","General",null]]}'], None),
                 (None, [], 'Return / Exchange'))
        for current, versions, expected in cases:
            with self.subTest(current=current, versions=versions):
                self.f.get_all.return_value = versions
                ticket = Record(name='TKT-00002', subject='Please help', brief='Please help', ticket_type=current,
                                messages=[Record(message=message.name)])
                self.module.enrich_episode(ticket, message, run)
                self.assertEqual(ticket.ticket_type, expected)

    def test_create_and_type_change_check_the_ticket_type(self):
        self.module.ticket_settings.check_type.side_effect = ValueError('Unknown ticket type "Refund". Use one of: General')
        with self.assertRaisesRegex(ValueError, 'Use one of: General'):
            self.module.create('Late', business_type='Customer', business_record='LOCAL-1', ticket_type='Refund')
        self.f.get_doc.assert_not_called()
        doc = Record(name='TKT-00002', ticket_type=None, check_permission=Mock(), save=Mock())
        self.f.get_doc.side_effect = lambda *args, **kw: doc
        with self.assertRaises(ValueError):
            self.module.update_type('TKT-00002', 'Refund')
        doc.save.assert_not_called()
        self.module.ticket_settings.check_type.side_effect = lambda name: name
        self.assertEqual(self.module.update_type('TKT-00002', 'General'), {'name': 'TKT-00002', 'ticket_type': 'General'})
        doc.check_permission.assert_called_with('write')
        doc.save.assert_called_once()

    def test_each_link_requires_message_and_contact_read_permission(self):
        self.module.validate_ticket(self.doc)
        self.message.check_permission.assert_called_once_with('read')
        self.module.readable_contact.assert_called_once_with(self.message.relay_contact)
        self.message.check_permission.side_effect=PermissionError
        with self.assertRaises(PermissionError): self.module.validate_ticket(self.doc)

    def test_duplicate_and_oversize_message_lists_rejected(self):
        self.doc.messages *= 2
        with self.assertRaises(ValueError): self.module.validate_ticket(self.doc)
        self.doc.messages *= 26
        with self.assertRaises(ValueError): self.module.validate_ticket(self.doc)

    def test_status_is_set_by_ticket_settings(self):
        self.module.validate_ticket(self.doc)
        self.module.ticket_settings.apply.assert_called_once_with(self.doc)
        self.module.ticket_settings.apply.side_effect=ValueError
        with self.assertRaises(ValueError): self.module.validate_ticket(self.doc)

    def test_api_rejects_unbounded_or_malformed_create_before_insert(self):
        for messages in (['x']*51, [{}], True):
            with self.assertRaises(ValueError): self.module.create('subject',messages)
        self.f.get_doc.assert_not_called()

    def test_create_rejects_a_selected_record_that_does_not_own_the_message(self):
        with patch('relay_core.ticket_tags.message_business', return_value=('Supplier', 'LOCAL-1')):
            with self.assertRaisesRegex(ValueError, 'owns the selected messages'):
                self.module.create('Local ticket', [self.message.name], business_type='Supplier', business_record='LOCAL-2')
        self.f.get_doc.assert_not_called()

    def test_a_chat_without_a_record_links_its_contact_to_the_picked_record(self):
        found = [(None, None), ('Customer', 'LOCAL-1')]
        self.f.db.get_value = Mock(side_effect=lambda doctype, name, field: {'Relay Message': 'RELAY-CON-0000000001',
                                                                            'Relay Contact': 'person'}[doctype])
        contacts = types.SimpleNamespace(add_link=Mock())
        access = types.SimpleNamespace(candidates=Mock(return_value=[]))
        with patch('relay_core.ticket_tags.message_business', side_effect=lambda names: found.pop(0)), \
                patch.dict(sys.modules, {'relay_core.contacts': contacts, 'relay_core.business_access': access}):
            self.assertEqual(self.module.chat_business([self.message.name], 'Customer', 'LOCAL-1'), ('Customer', 'LOCAL-1'))
        contacts.add_link.assert_called_once_with('person', 'Customer', 'LOCAL-1')
        self.message.check_permission.assert_called_once_with('read')
        self.module.readable_contact.assert_called_once_with('RELAY-CON-0000000001')

    def test_a_pick_for_a_linked_contact_without_a_chat_record_gets_a_clear_error(self):
        self.f.db.get_value = Mock(side_effect=lambda doctype, name, field: {'Relay Message': 'RELAY-CON-0000000001',
                                                                            'Relay Contact': 'person'}[doctype])
        contacts = types.SimpleNamespace(add_link=Mock())
        access = types.SimpleNamespace(candidates=Mock(return_value=[('Customer', 'LOCAL-1'), ('Customer', 'LOCAL-2')]))
        with patch('relay_core.ticket_tags.message_business', return_value=(None, None)), \
                patch.dict(sys.modules, {'relay_core.contacts': contacts, 'relay_core.business_access': access}):
            with self.assertRaisesRegex(ValueError, 'no business record. Pick one'):
                self.module.chat_business([self.message.name], 'Customer', 'LOCAL-3')
            with self.assertRaisesRegex(ValueError, 'owns the selected messages'):
                self.module.chat_business([self.message.name], 'Customer', None)
        contacts.add_link.assert_not_called()

    def test_a_chat_without_a_record_gets_a_ticket_without_one(self):
        inserted = Record(name='TKT-00005', ticket_status='Open', insert=Mock())
        self.f.get_doc.side_effect = None; self.f.get_doc.return_value = inserted
        with patch('relay_core.ticket_tags.message_business', return_value=(None, None)):
            self.module.create('Wants to become a distributor', [self.message.name])
        payload = self.f.get_doc.call_args.args[0]
        self.assertEqual((payload['business_doctype'], payload['business_name']), (None, None))
        self.assertEqual(payload['messages'], [{'message': self.message.name}])
        inserted.insert.assert_called_once()

    def test_a_ticket_without_a_record_links_readable_messages_of_one_contact(self):
        self.module.check_business = self.check_business
        other = types.SimpleNamespace(name='RELAY-MSG-0000000002', relay_contact='RELAY-CON-0000000002', check_permission=Mock())
        messages = {self.message.name: self.message, other.name: other}
        self.f.get_doc.side_effect = lambda doctype, name: messages[name]
        self.module.validate_ticket(self.doc)
        self.message.check_permission.assert_called_once_with('read')
        self.module.readable_contact.assert_called_once_with(self.message.relay_contact)
        self.doc.messages = [types.SimpleNamespace(message=name) for name in messages]
        with self.assertRaisesRegex(ValueError, 'messages of one contact'):
            self.module.validate_ticket(self.doc)
        self.doc.messages = self.doc.messages[:1]
        self.message.check_permission.side_effect = PermissionError
        with self.assertRaises(PermissionError): self.module.validate_ticket(self.doc)

    def test_a_new_ticket_without_a_record_needs_a_chat_without_one(self):
        self.module.check_business = self.check_business
        self.reference.return_value = ('Customer', 'LOCAL-1')
        with self.assertRaisesRegex(ValueError, 'must match its conversation'):
            self.module.validate_ticket(self.doc)
        saved = Record(subject=self.doc.subject, messages=self.doc.messages)
        saved.update(get_doc_before_save=lambda: saved)
        self.module.validate_ticket(saved, check_assignment=False)

    def test_business_type_filter_and_page_enrichment_are_batched(self):
        self.f.get_list = Mock(return_value=[Record(name='TKT-00001', business_doctype='Supplier', business_name='LOCAL-1')])
        with patch('relay_core.business_inbox.check_type') as check_type, \
                patch('relay_core.business_groups.ticket_values', return_value=[{'fieldname': 'region', 'label': 'Region'}]) as values:
            result = self.module.directory(business_type='Supplier')
        check_type.assert_called_once_with('Supplier')
        self.assertEqual(listed(self.f.get_list.call_args), {'business_doctype': 'Supplier'})
        values.assert_called_once_with(result['items'], 'Supplier')
        self.assertEqual(result['group_fields'], [{'fieldname': 'region', 'label': 'Region'}])

    def test_list_names_the_first_contact_only_through_permission_checked_reads(self):
        rows = [Record(name='TKT-00001'), Record(name='TKT-00002'), Record(name='TKT-00003')]
        self.f.get_all = Mock(return_value=[Record(parent='TKT-00001', message='M1'), Record(parent='TKT-00001', message='M9'),
                                            Record(parent='TKT-00002', message='M2')])
        self.f.get_list = Mock(side_effect=lambda doctype, **kwargs: {
            'Relay Message': [Record(name='M1', relay_contact='C1')],
            'Relay Contact': [Record(name='C1', display_name='Ravi Textiles')]}[doctype])
        self.contact_titles(rows)
        self.assertEqual([row['contact_title'] for row in rows], ['Ravi Textiles', '', ''])
        self.assertEqual(self.f.get_list.call_args_list[0].kwargs['filters'], {'name': ['in', ['M1', 'M2']]})
        self.assertEqual(self.f.get_list.call_args_list[1].kwargs['filters'], {'name': ['in', ['C1']]})

    def test_read_rechecks_access_instead_of_exposing_stale_links(self):
        self.doc.name='TKT-00001';self.doc.check_permission=Mock()
        self.f.get_doc.side_effect=lambda doctype,name: self.doc if doctype=='Relay Ticket' else self.message if doctype=='Relay Message' else self.contact
        self.doc.creation = '2026-10-24 09:00:00'
        result=self.module.read(self.doc.name)
        self.assertEqual(result['creation'], self.doc.creation)
        self.assertEqual(result['messages'][0]['message'],self.message.name)
        self.assertEqual((result['owner'], result['contact'], result['contact_person']), ('Sim Staff', self.message.relay_contact, 'Sim Person'))
        self.f.db.get_value.assert_any_call('Relay Contact', self.message.relay_contact, 'contact')
        self.doc.check_permission.assert_called_once_with('read')
        self.doc.check_permission.side_effect=PermissionError
        with self.assertRaises(PermissionError):self.module.read(self.doc.name)


    def test_directory_filters_by_status_search_and_assigned_to_me(self):
        self.f.get_list = Mock(return_value=[])
        self.f.session = types.SimpleNamespace(user='agent@example.invalid')
        self.f.parse_json = json.loads
        self.module.directory(query='50%', ticket_status='Closed', mine='1')
        kwargs = self.f.get_list.call_args.kwargs
        self.assertEqual(listed(self.f.get_list.call_args), dict(ticket_status='Closed', assigned_to='agent@example.invalid'))
        self.assertEqual(listed_groups(self.f.get_list.call_args), [[['subject', 'like', '%50\\%%'], 'or', ['brief', 'like', '%50\\%%']]])
        self.assertEqual(kwargs['fields'], self.module.LIST_FIELDS)
        self.module.directory(mine='0')
        self.assertEqual(listed(self.f.get_list.call_args), {})
        for bad in (dict(query='x' * 81), dict(ticket_status='[1]'), dict(ticket_status=['x'] * 21),
                    dict(limit=0), dict(limit=201)):
            with self.subTest(bad=bad), self.assertRaises(ValueError): self.module.directory(**bad)

    def test_chat_ticket_search_pages_by_twenty_and_matches_every_word_and_any_picked_status(self):
        self.f.parse_json = json.loads
        rows = [Record(name=f'TKT-{n:05d}') for n in range(21, 0, -1)]
        self.f.get_list = Mock(return_value=rows)
        self.f.db.sql = Mock(return_value=['TKT-00004'])
        page = self.module.directory(contact='RELAY-CON-0000000001', query=' late  parcel ', limit='20',
                                     ticket_status='["Open", "Waiting"]', assigned_to='a@example.invalid', ticket_type='Delivery')
        call = self.f.get_list.call_args
        self.assertEqual(call.kwargs['page_length'], 21)
        self.assertEqual((len(page['items']), page['next']), (20, {'after': 'TKT-00002'}))
        self.assertEqual(listed(call), {'name': ['in', ['TKT-00004']], 'ticket_status': ['in', ['Open', 'Waiting']],
                                        'assigned_to': 'a@example.invalid', 'ticket_type': 'Delivery'})
        self.assertEqual(listed_groups(call), [[['subject', 'like', '%late%'], 'or', ['brief', 'like', '%late%']],
                                              [['subject', 'like', '%parcel%'], 'or', ['brief', 'like', '%parcel%']]])
        self.f.get_list.return_value = rows[:3]
        self.assertIsNone(self.module.directory(contact='RELAY-CON-0000000001', limit=20)['next'])

    def test_the_list_takes_several_types_and_tags_and_says_who_may_take_a_ticket(self):
        self.f.parse_json = json.loads
        self.f.get_list = Mock(return_value=[Record(name='TKT-00001', facts='note: Asked the godown'), Record(name='TKT-00002', assigned_to='a@example.invalid')])
        self.module.can_take_any = Mock(return_value=True)
        with patch.object(relay_core.ticket_problems, 'with_tags', return_value=['TKT-00001', 'TKT-00002']) as tags:
            rows = self.module.directory(ticket_type='["Order", ""]', tags='["Urgent"]')['items']
        tags.assert_called_once_with('["Urgent"]')
        call = self.f.get_list.call_args
        self.assertEqual(listed(call), {'name': ['in', ['TKT-00001', 'TKT-00002']]})
        self.assertEqual(listed_groups(call), [[['ticket_type', 'in', ['Order']], 'or', ['ticket_type', 'is', 'not set']]])
        self.assertEqual([row.can_take for row in rows], [True, False])
        self.assertEqual((rows[0].facts, rows[0].tags), ([{'text': 'Asked the godown', 'note': True}], []))

    def test_directory_honours_a_large_limit_and_counts_every_matching_ticket(self):
        rows = [Record(name=f'TKT-{n:05d}') for n in range(151, 0, -1)]
        self.f.get_list = Mock(side_effect=[[Record(tickets=420)], rows])
        page = self.module.directory(query='late', ticket_status='Open', limit=150, with_total=1, after='TKT-00999')
        counted, listed_call = self.f.get_list.call_args_list
        self.assertEqual(counted.kwargs['fields'], [{'COUNT': 'name', 'as': 'tickets'}])
        self.assertEqual(listed(counted), {'ticket_status': 'Open'})
        self.assertEqual(listed_call.kwargs['page_length'], 151)
        self.assertEqual(listed(listed_call)['creation'][0], '<')
        self.assertEqual((len(page['items']), page['next'], page['total']), (150, {'after': 'TKT-00002'}, 420))
        self.f.get_list = Mock(return_value=rows[:3])
        self.assertNotIn('total', self.module.directory())
        self.assertEqual(self.f.get_list.call_count, 1)

    def test_directory_filters_by_contact_of_the_first_linked_message(self):
        self.f.get_list = Mock(return_value=[])
        self.f.db.sql = Mock(return_value=['TKT-00004', 'TKT-00005'])
        self.module.directory(contact='RELAY-CON-0000000001')
        self.assertEqual(listed(self.f.get_list.call_args), {'name': ['in', ['TKT-00004', 'TKT-00005']]})
        self.module.readable_contact.assert_called_once_with('RELAY-CON-0000000001')
        sql, contact = self.f.db.sql.call_args.args
        self.assertIn('t.idx=1 AND m.relay_contact=%s', sql)
        self.assertEqual((contact, self.f.db.sql.call_args.kwargs), (('RELAY-CON-0000000001',), {'pluck': True}))
        self.module.mentioned_tickets = Mock(return_value=['TKT-00005', 'TKT-00006'])
        self.module.directory(contact='RELAY-CON-0000000001', mentioned='1')
        self.assertEqual(listed(self.f.get_list.call_args)['name'], ['in', ['TKT-00005']])
        self.f.db.sql.return_value = []
        self.module.directory(contact='RELAY-CON-0000000002')
        self.assertEqual(listed(self.f.get_list.call_args)['name'], ['in', ['']])
        self.module.readable_contact.side_effect = PermissionError
        with self.assertRaises(PermissionError): self.module.directory(contact='RELAY-CON-0000000003')
        with self.assertRaises(ValueError): self.module.directory(contact='Ravi')

    def test_dashboard_filters_apply_to_the_permission_checked_directory(self):
        self.f.get_list = Mock(return_value=[])
        self.module.directory(assigned_to='a@example.invalid', ticket_type='Delivery')
        self.assertEqual(listed(self.f.get_list.call_args),
                         {'assigned_to': 'a@example.invalid', 'ticket_type': 'Delivery'})
        self.module.directory(assigned_to='', ticket_type='')
        self.assertEqual(listed(self.f.get_list.call_args),
                         {'assigned_to': ['is', 'not set'], 'ticket_type': ['is', 'not set']})
        self.module.directory(exclude_assignees=['a@example.invalid'])
        self.assertEqual(listed_groups(self.f.get_list.call_args), [
            [['assigned_to', 'not in', ['a@example.invalid']], 'or', ['assigned_to', 'is', 'not set']]])
        self.module.directory(exclude_assignees=['', 'a@example.invalid'])
        self.assertEqual(listed(self.f.get_list.call_args)['assigned_to'],
                         ['not in', ['a@example.invalid', '']])
        for bad in (dict(assigned_to=['a']), dict(ticket_type='x' * 141),
                    dict(exclude_assignees=[]), dict(exclude_assignees=['a'] * 9),
                    dict(exclude_assignees=[None])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.module.directory(**bad)

    def test_needed_replies_page_in_waiting_order_and_waiting_tickets_by_age(self):
        names = ['TKT-00005', 'TKT-00002', 'TKT-00009']
        self.module.ticket_chat.by_reply.return_value = names
        rows = lambda doctype, pluck=None, **kwargs: names[::-1] if pluck else [Record(name=name) for name in sorted(names)
                                                                                if name in kwargs['filters']['name'][1]]
        self.f.get_list = Mock(side_effect=rows)
        page = self.module.directory(reply='needed', limit=2)
        self.assertEqual([row.name for row in page['items']], names[:2])
        self.assertEqual(page['next'], {'after': 'TKT-00002'})
        self.assertEqual(listed(self.f.get_list.call_args_list[0])['name'], ['in', sorted(names)])
        page = self.module.directory(reply='needed', limit=2, after='TKT-00002')
        self.assertEqual(([row.name for row in page['items']], page['next']), (['TKT-00009'], None))
        self.f.get_list = Mock(return_value=[])
        self.module.directory(reply='waiting')
        self.assertEqual(self.f.get_list.call_args.kwargs['order_by'], 'creation desc')
        self.module.ticket_chat.add_reply_state.assert_called_with([])

    def test_staff_lists_hide_episodes_ai_still_owns(self):
        owned = self.module.STAFF_TICKETS
        self.assertEqual(self.module.staff_filters({}), [owned])
        self.assertEqual(self.module.staff_filters({'ticket_type': 'Delivery', 'name': ['in', ['TKT-00001']]},
                                                   [['assigned_to', '=', 'a'], 'or', ['assigned_to', 'is', 'not set']]),
                         [['ticket_type', '=', 'Delivery'], 'and', ['name', 'in', ['TKT-00001']], 'and',
                          [['assigned_to', '=', 'a'], 'or', ['assigned_to', 'is', 'not set']], 'and', owned])
        self.assertEqual(owned, [['ai_disabled', '=', 1], 'or', ['active_scope_key', 'is', 'not set']])

    def test_directory_pages_newest_first_by_creation(self):
        rows = [Record(name=f'TKT-{n:05d}') for n in range(31, 0, -1)]
        self.f.get_list = Mock(return_value=rows)
        self.f.db = types.SimpleNamespace(get_value=Mock(return_value='2026-10-28 10:00:00'))
        page = self.module.directory(after='TKT-99999')
        kwargs = self.f.get_list.call_args.kwargs
        self.assertEqual(listed(self.f.get_list.call_args)['creation'], ['<', '2026-10-28 10:00:00'])
        self.assertEqual((kwargs['order_by'], kwargs['page_length']), ('creation desc', 31))
        self.assertEqual((len(page['items']), page['next']), (30, {'after': 'TKT-00002'}))
        with self.assertRaises(ValueError): self.module.directory(after='RELAY-TKT-0000000001')

    def statuses(self):
        self.module.ticket_settings.STATUS_TYPES = ('Open', 'Closed')
        self.module.ticket_settings.DOCTYPES = {'status': 'Relay Ticket Status'}
        self.versions = [Record(docname='TKT-00007', creation='2026-10-30 10:00:00', data='{"changed": [["ticket_status", "Open", "Done"]]}'),
                         Record(docname='TKT-00008', creation='2026-10-30 11:00:00', data='{"changed": [["ticket_status", "Done", "Open"]]}'),
                         Record(docname='TKT-00002', creation='2026-10-30 12:00:00',
                                data='{"changed": [["ticket_status", "Done", "Done"], ["subject", "a", "b"]]}')]
        self.candidates = [Record(name='TKT-00007', creation='2026-10-01 09:00:00'), Record(name='TKT-00008', creation='2026-10-02 09:00:00'),
                           Record(name='TKT-00002', creation='2026-10-03 09:00:00'), Record(name='TKT-00009', creation='2026-10-30 08:00:00')]

        def get_all(doctype, filters, pluck=None, fields=None, **kwargs):
            if doctype == 'Version':
                return self.versions
            if doctype == 'Relay Ticket':
                return self.candidates
            return {'Open': ['Open', 'Started'], 'Closed': ['Done']}[filters['state']]
        self.f.get_all = Mock(side_effect=get_all)
        self.f.parse_json = __import__('json').loads
        self.f.utils.today = lambda: '2026-10-30'
        self.f.utils.get_datetime = lambda value: value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
        self.f.utils.add_days = lambda value, days: value + timedelta(days=days)

    def test_dashboard_sums_open_workload_from_one_permission_checked_query_set(self):
        self.statuses()
        groups = [Record(ticket_status='Open', assigned_to='a@example.invalid', business_doctype='Customer', ticket_type='Delivery', tickets=4),
                  Record(ticket_status='Started', assigned_to='a@example.invalid', business_doctype=None, ticket_type=None, tickets=2),
                  Record(ticket_status='Open', assigned_to=None, business_doctype='Customer', ticket_type='Delivery', tickets=1),
                  Record(ticket_status='Open', assigned_to=None, business_doctype='Customer', ticket_type=None, tickets=2),
                  Record(ticket_status='Done', assigned_to='b@example.invalid', business_doctype='Supplier', ticket_type='Delivery', tickets=9)]
        recent = [Record(name='TKT-00009')]
        oldest = [Record(name='TKT-00001', subject='Old', creation='2026-10-01')]
        self.f.get_list = Mock(side_effect=[groups, [Record(tickets=5)], recent, oldest, [Record(tickets=1)]])
        self.module.mentioned_tickets = Mock(return_value=['TKT-00009'])
        self.module.ticket_chat.open_chats.return_value = {'TKT-00001': '2026-10-01', 'TKT-00002': None, 'TKT-00003': None}
        result = self.module.dashboard()
        self.module.require_access.assert_called_once_with()
        self.assertEqual(result['totals'], {'open': 9, 'assigned': 6, 'unassigned': 3, 'resolved_today': 5, 'mentioned': 1,
                                            'needs_reply': 1, 'waiting': 2})
        self.assertEqual(result['oldest_open'].name, 'TKT-00001')
        self.assertEqual(result['recent'], recent)
        self.assertEqual(result['assignees'], [{'assigned_to': 'a@example.invalid', 'tickets': 6}, {'assigned_to': '', 'tickets': 3}])
        self.assertEqual(result['business_types'], [{'business_doctype': 'Customer', 'tickets': 7}, {'business_doctype': '', 'tickets': 2}])
        self.assertEqual(result['statuses'], [{'ticket_status': 'Done', 'tickets': 9}, {'ticket_status': 'Open', 'tickets': 7},
                                              {'ticket_status': 'Started', 'tickets': 2}])
        self.assertEqual(result['ticket_types'], [{'ticket_type': 'Delivery', 'tickets': 5}, {'ticket_type': '', 'tickets': 4}])
        calls = self.f.get_list.call_args_list
        self.assertEqual(len(calls), 5)
        self.assertEqual(listed(calls[4])['name'], ['in', ['TKT-00009']])
        self.assertEqual(calls[0].kwargs['group_by'], 'ticket_status, assigned_to, business_doctype, ticket_type')
        self.assertEqual(listed(calls[0]), {})
        self.assertTrue(all(call.args == ('Relay Ticket',) for call in calls))
        self.assertEqual(listed(calls[1]), {'ticket_status': ['in', ['Done']], 'name': ['in', ['TKT-00007', 'TKT-00009']]})
        self.assertEqual((calls[2].kwargs['order_by'], calls[2].kwargs['limit_page_length']), ('creation desc', 10))

    def test_resolved_today_counts_only_tickets_closed_today(self):
        self.statuses()
        self.assertEqual(self.module._resolved_today(), ['TKT-00007', 'TKT-00009'])
        today = datetime(2026, 10, 30)
        ticket_call = next(c for c in self.f.get_all.call_args_list if c.args[0] == 'Relay Ticket')
        self.assertEqual(ticket_call.kwargs['filters'], {'ticket_status': ['in', ['Done']], 'modified': ['>=', today]})
        version_call = next(c for c in self.f.get_all.call_args_list if c.args[0] == 'Version')
        self.assertEqual(version_call.kwargs['filters'], [['ref_doctype', '=', 'Relay Ticket'],
                                                          ['docname', 'in', ['TKT-00007', 'TKT-00008', 'TKT-00002', 'TKT-00009']],
                                                          ['creation', '>=', today], ['data', 'like', '%"ticket_status"%']])

    def test_resolved_between_keeps_the_latest_close_in_the_range(self):
        self.statuses()
        start, end = datetime(2026, 10, 30), datetime(2026, 10, 31)
        self.versions[:0] = [Record(docname='TKT-00002', creation='2026-10-30 09:00:00', data='{"changed": [["ticket_status", "Open", "Done"]]}')]
        self.versions.append(Record(docname='TKT-00007', creation='2026-10-31 09:00:00', data='{"changed": [["ticket_status", "Started", "Done"]]}'))
        found = self.module.resolved_between(start, end)
        self.assertEqual(found, {'TKT-00002': '2026-10-30 09:00:00', 'TKT-00009': '2026-10-30 08:00:00'},
                         'TKT-00007 was closed again after the range; TKT-00009 was created closed')
        self.candidates[:] = []
        self.assertEqual(self.module.resolved_between(start, end), {})
        self.assertFalse([c for c in self.f.get_all.call_args_list[-1:] if c.args[0] == 'Version'],
                         'No candidate ticket reads no Version')

    def test_dashboard_links_filter_the_directory_by_state_owner_link_and_resolved_today(self):
        self.statuses()
        self.f.get_list = Mock(return_value=[])
        self.module.directory(state='Open', assigned='1', unlinked='1')
        self.assertEqual(listed(self.f.get_list.call_args), {
            'business_doctype': ['is', 'not set'], 'ticket_status': ['in', ['Open', 'Started']], 'assigned_to': ['is', 'set']})
        self.module.directory(resolved_today='1')
        self.assertEqual(listed(self.f.get_list.call_args), {
            'name': ['in', ['TKT-00007', 'TKT-00009']], 'ticket_status': ['in', ['Done']]})
        self.module.directory(state='Open', ticket_status='Done', assigned='1', assigned_to='')
        self.assertEqual(listed(self.f.get_list.call_args), {'ticket_status': 'Done', 'assigned_to': ['is', 'not set']})
        with self.assertRaises(ValueError): self.module.directory(state='Pending')

    def test_directory_filters_by_creation_and_resolution_time(self):
        self.statuses()
        self.f.get_list = Mock(return_value=[])
        self.module.directory(created_after='2026-10-01 00:00:00', created_before='2026-10-08 00:00:00')
        self.assertEqual(listed_groups(self.f.get_list.call_args), [])
        conditions = self.f.get_list.call_args.kwargs['filters'][::2][:-1]
        self.assertEqual(conditions, [['creation', '>=', datetime(2026, 10, 1)], ['creation', '<', datetime(2026, 10, 8)]])
        self.module.resolved_between = Mock(return_value={'TKT-00007': '2026-10-30 10:00:00'})
        self.module.directory(resolved_after='2026-10-30 00:00:00', resolved_before='2026-10-31 00:00:00', assigned_to='a@example.invalid')
        self.module.resolved_between.assert_called_once_with(datetime(2026, 10, 30), datetime(2026, 10, 31))
        self.assertEqual(listed(self.f.get_list.call_args), {'ticket_status': ['in', ['Done']], 'assigned_to': 'a@example.invalid',
                                                             'name': ['in', ['TKT-00007']]})
        for bad in (dict(created_after='yesterday'), dict(created_before='2026-10-01 00:00:00' + ' ' * 20),
                    dict(created_after=['2026-10-01']), dict(resolved_after='2026-10-30 00:00:00'),
                    dict(resolved_before='2026-10-30 00:00:00')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.module.directory(**bad)

    def test_directory_group_needs_a_business_type_and_keeps_its_tickets(self):
        from frappe.query_builder.utils import get_query_builder
        self.statuses()
        qb = get_query_builder('mariadb')
        ticket = qb.DocType('Relay Ticket')
        criterion = (ticket.business_doctype == 'Customer') & ticket.business_name.isin(
            qb.from_('tabCustomer').select('name').where(qb.Field('customer_group') == 'Retail'))
        where_calls = []

        class FakeQuery:
            def where(self, cond):
                where_calls.append(cond)
                return self

            def run(self, as_dict=True):
                return []

        self.f.qb = types.SimpleNamespace(DocType=qb.DocType, from_=qb.from_, get_query=Mock(return_value=FakeQuery()))
        self.module.group_tickets = Mock(return_value=criterion)
        with patch('relay_core.business_inbox.check_type'), patch('relay_core.business_groups.ticket_values', return_value=[]):
            self.module.directory(state='Open', business_type='Customer', group='Retail')
        self.module.group_tickets.assert_called_once_with('Customer', 'Retail', ['in', ['Open', 'Started']], None, None, group_path=None)
        self.assertEqual(where_calls, [criterion])
        self.assertEqual(listed(self.f.qb.get_query.call_args), {'business_doctype': 'Customer', 'ticket_status': ['in', ['Open', 'Started']]})
        self.module.group_tickets = self.group_tickets
        for bad in (dict(group='Retail'), dict(group='Retail', unlinked='1')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.module.directory(**bad)
        with patch('relay_core.business_inbox.check_type'):
            with self.assertRaises(ValueError):
                self.module.directory(business_type='Customer', group='Retail',
                                      group_path='[{"field":"customer_group","value":"Retail"}]')
        with patch('relay_core.business_inbox.check_type'), patch('relay_core.business_groups.group_records',
                                                                    side_effect=ValueError('Invalid group or search value')):
            with self.assertRaises(ValueError): self.module.directory(business_type='Customer', group='x' * 141)

    def test_group_tickets_read_only_the_status_and_creation_window_of_the_list(self):
        from frappe.query_builder.utils import get_query_builder
        self.f.qb = get_query_builder('mariadb')
        self.f.utils = types.SimpleNamespace(get_datetime=str)
        customer = self.f.qb.DocType('Customer')
        records = self.f.qb.from_(customer).select(customer.name).where(customer.customer_group == 'Retail')
        with patch('relay_core.business_groups.group_records', return_value=records) as mock_records:
            cond1 = self.module.group_tickets('Customer', 'Retail', ['in', ['Open', 'Started']],
                                              '2026-10-01 00:00:00', '2026-10-08 00:00:00')
            cond2 = self.module.group_tickets('Customer', 'Retail', 'Closed')
            cond3 = self.module.group_tickets('Customer', group_path=[{'field': 'customer_group', 'value': 'Retail'}])
        sql1 = cond1.get_sql(quote_char='`')
        sql2 = cond2.get_sql(quote_char='`')
        sql3 = cond3.get_sql(quote_char='`')
        self.assertIn("`business_name` IN (SELECT `name` FROM `tabCustomer` WHERE `customer_group`='Retail')", sql1)
        self.assertIn("`ticket_status` IN ('Open','Started')", sql1)
        self.assertIn("`creation`>='2026-10-01 00:00:00' AND `creation`<'2026-10-08 00:00:00'", sql1)
        self.assertIn("`ticket_status`='Closed'", sql2)
        self.assertNotIn('`creation`', sql2)
        self.assertIn("`business_doctype`='Customer'", sql3)
        self.assertEqual(mock_records.call_args_list[-1].kwargs, {'group_path': [{'field': 'customer_group', 'value': 'Retail'}]})

    def test_linked_drafts_recheck_document_and_scope_without_accounting_fields(self):
        self.doc.name = 'TKT-00001'
        self.doc.check_permission = Mock()
        self.doc.creation = '2026-10-25'
        self.doc.company, self.doc.business_doctype, self.doc.business_name = 'Sim Company', 'Supplier', 'Sim Supplier'
        fields = [Record(fieldname='company', fieldtype='Link', options='Company'),
                  Record(fieldname='party', fieldtype='Dynamic Link', options='party_type')]
        target = Record(doctype='Payment Entry', name='Sim Draft', docstatus=0,
            company='Sim Company', party_type='Supplier', party='Sim Supplier', paid_amount=1250,
            meta=Record(fields=fields), check_permission=Mock())
        self.f.get_all.return_value = [Record(target_doctype=target.doctype, target_name=target.name)]
        self.f.get_doc.side_effect = lambda dt, name: self.doc if dt == 'Relay Ticket' else self.message if dt == 'Relay Message' else target
        result = self.module.read(self.doc.name)
        self.assertEqual(result['linked_drafts'], [dict(doctype='Payment Entry', name='Sim Draft', docstatus=0)])
        target.check_permission.assert_called_once_with('read')
        target.company = 'Sim Other Company'
        self.assertEqual(self.module.read(self.doc.name)['linked_drafts'], [])
        target.company, target.party = 'Sim Company', 'Sim Other Supplier'
        self.assertEqual(self.module.read(self.doc.name)['linked_drafts'], [])
        target.party = 'Sim Supplier'
        target.check_permission.side_effect = PermissionError
        self.assertEqual(self.module.read(self.doc.name)['linked_drafts'], [])

    def test_business_tag_cannot_differ_from_linked_conversation(self):
        self.doc.business_doctype = 'Supplier'; self.doc.business_name = 'SUP-B'
        access = types.SimpleNamespace(reference=lambda doc: ('Supplier', 'SUP-A'))
        with patch.dict(sys.modules, {'relay_core.business_access': access}):
            with self.assertRaises(ValueError): self.module.validate_ticket(self.doc)

    def test_episode_scope_cannot_be_cleared_or_forged_in_document_saves(self):
        original = Record(company='Sim Company', conversation_key='Sim Conversation',
            active_scope_key='Sim Scope', source_action_key='Sim Source', generation=7, ai_disabled=1)
        self.doc.get_doc_before_save = lambda: original
        for changes in ({'company': None}, {'conversation_key': ''}, {'active_scope_key': None},
                {'generation': 0}, {'ai_disabled': 0}, {'ownership_actor': 'Forged'},
                {'company': None, 'conversation_key': None, 'active_scope_key': None}):
            with self.subTest(changes=changes):
                for key, value in (original | changes).items(): setattr(self.doc, key, value)
                with self.assertRaises(PermissionError): self.module.validate_ticket(self.doc)
        self.doc.get_doc_before_save = lambda: None
        self.doc.company = 'Sim Company'
        with self.assertRaises(PermissionError): self.module.validate_ticket(self.doc)


class StandaloneTicketTests(unittest.TestCase):
    """Tickets created from the Tickets screen: one business record, no chat, mentioned colleagues."""
    def setUp(self):
        TicketTests.setUp(self)
        self.module.check_business = self.check_business
        self.covered = Mock(return_value=True)
        access = types.SimpleNamespace(allowed_types=lambda user=None: {'Customer'}, record_covered=self.covered,
                                       document_name=lambda value: value, allowed=Mock(return_value=False),
                                       reference=Mock(), relay_user=lambda user: True)
        self.agents = Mock()
        self.f.session = Record(user='creator@example.invalid')
        modules = {'relay_core.business_access': access,
                   'relay_core.teams': types.SimpleNamespace(validate_agent=self.agents),
                   'relay_core.permissions': types.SimpleNamespace(can_read_contact_as=Mock(return_value=True))}
        self.enterContext(patch.dict(sys.modules, modules))
        self.access = access
        self.doc = Record(subject='Price list change', brief='', ticket_status='Open', messages=[], watchers=[],
                          business_doctype='Customer', business_name='LOCAL-C1', assigned_to=None,
                          get_doc_before_save=lambda: None)

    def test_a_new_ticket_needs_one_reachable_business_record(self):
        self.module.validate_ticket(self.doc, check_assignment=False)
        self.covered.assert_called_once_with('Customer', 'LOCAL-C1')
        self.covered.return_value = False
        with self.assertRaises(PermissionError): self.module.validate_ticket(self.doc, check_assignment=False)
        with self.assertRaisesRegex(ValueError, 'business record of the ticket'):
            self.module.validate_ticket(Record(self.doc, business_name=None), check_assignment=False)
        with self.assertRaises(PermissionError):
            self.module.validate_ticket(Record(self.doc, business_doctype='Supplier'), check_assignment=False)

    def test_a_saved_ticket_without_a_business_record_still_saves(self):
        old = Record(self.doc, business_doctype=None, business_name=None, messages=[Record(message=self.message.name)])
        self.covered.return_value = False
        self.module.validate_ticket(Record(old, get_doc_before_save=lambda: old), check_assignment=False)
        self.covered.assert_not_called()
        with self.assertRaisesRegex(ValueError, 'business record of the ticket'):
            self.module.validate_ticket(Record(old, get_doc_before_save=lambda: self.doc), check_assignment=False)

    def test_mentions_are_distinct_relay_users_on_a_ticket_without_a_chat(self):
        self.doc.watchers = [Record(user='agent@example.invalid')]
        self.module.validate_ticket(self.doc, check_assignment=False)
        self.agents.assert_called_once_with('agent@example.invalid')
        for watchers, messages, message in (([Record(user='a@example.invalid')] * 2, [], 'distinct'),
                                            ([Record(user='a@example.invalid')], [Record(message=self.message.name)], 'comment')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.module.validate_ticket(Record(self.doc, watchers=watchers, messages=messages), check_assignment=False)
        self.agents.side_effect = PermissionError('The user needs a Relay communication role')
        with self.assertRaises(PermissionError): self.module.validate_ticket(self.doc, check_assignment=False)

    def test_the_assignee_must_reach_the_business_record(self):
        self.f.set_user = Mock()
        self.doc.assigned_to = 'owner@example.invalid'
        self.module.validate_ticket(self.doc)
        self.covered.side_effect = [True, False]
        with self.assertRaisesRegex(PermissionError, 'agent cannot reach'):
            self.module.validate_ticket(self.doc)
        self.f.set_user.assert_called_with('creator@example.invalid')

    def team_fixture(self, rows, members, roles=None, teams_on=True):
        """Team rows and members for team_assignee; every user is enabled and reaches the record unless roles say."""
        import relay_core
        roles = roles or {}
        tables = {'Relay Team Business': [Record(row) for row in rows], 'Relay Team Member': [Record(row) for row in members]}
        self.f.get_all = Mock(side_effect=lambda doctype, **kwargs: tables[doctype])
        self.f.db.get_value = Mock(side_effect=lambda doctype, name, field: 'North' if doctype == 'Customer' else 1)
        self.f.db.get_single_value = Mock(return_value=None)
        self.f.get_roles = lambda user: roles.get(user, ['Relay Communication User'])
        self.f.has_permission = lambda doctype, ptype='read', **kwargs: True
        self.f.set_user = Mock()
        sys.modules['relay_core.permissions'].__dict__.update(
            AI_AGENT='Relay AI Agent', ALL_RECORDS_ROLES=frozenset({'Relay Communication Manager', 'System Manager'}),
            company_allowed=Mock(return_value=True), is_read_only=lambda user, roles: 'Relay Read Only' in roles)
        access = types.SimpleNamespace(ALL='All records', GROUP='Group', RECORD='Record', group_field=lambda doctype: 'territory')
        features = types.SimpleNamespace(is_enabled=lambda name: teams_on)
        self.enterContext(patch.dict(sys.modules, {'relay_core.team_access': access}))
        self.enterContext(patch.object(relay_core, 'features', features, create=True))

    def test_a_new_ticket_goes_to_the_member_of_the_narrowest_covering_team(self):
        self.team_fixture(
            rows=[dict(parent='TEAM-A', access='Group', value='North', grouping_field='territory'),
                  dict(parent='TEAM-B', access='Record', value='LOCAL-C1', grouping_field=''),
                  dict(parent='TEAM-C', access='Group', value='North', grouping_field='old_field')],
            members=[dict(parent='TEAM-A', user='a@example.invalid'), dict(parent='TEAM-B', user='ai@example.invalid'),
                     dict(parent='TEAM-B', user='manager@example.invalid'), dict(parent='TEAM-B', user='b@example.invalid'),
                     dict(parent='TEAM-C', user='0@example.invalid')],
            roles={'ai@example.invalid': ['Relay Communication User', 'Relay AI Agent'],
                   'manager@example.invalid': ['Relay Communication Manager']})
        self.module.validate_ticket(self.doc)
        self.assertEqual(self.doc.assigned_to, 'b@example.invalid', 'A Record row wins; AI agents and managers are skipped')
        self.f.set_user.assert_any_call('b@example.invalid')
        self.covered.side_effect = lambda doctype, name, user=None: user != 'b@example.invalid'
        self.assertEqual(self.module.team_assignee(self.doc), 'a@example.invalid', 'A member who cannot reach it is skipped')

    def test_no_narrow_team_or_an_explicit_assignee_leaves_the_owner_as_chosen(self):
        self.team_fixture(rows=[], members=[])
        self.module.validate_ticket(self.doc)
        self.assertIsNone(self.doc.assigned_to, 'All records rows and teams without rows never assign')
        self.team_fixture(rows=[dict(parent='TEAM-B', access='Record', value='LOCAL-C1', grouping_field='')],
                          members=[dict(parent='TEAM-B', user='b@example.invalid')])
        self.doc.assigned_to = 'owner@example.invalid'
        self.module.validate_ticket(self.doc)
        self.assertEqual(self.doc.assigned_to, 'owner@example.invalid')
        self.f.get_all.assert_not_called()
        self.team_fixture(rows=[dict(parent='TEAM-B', access='Record', value='LOCAL-C1', grouping_field='')],
                          members=[dict(parent='TEAM-B', user='b@example.invalid')], teams_on=False)
        self.assertIsNone(self.module.team_assignee(Record(self.doc, assigned_to=None)), 'Teams off: no team owns a record')

    def test_a_ticket_no_team_owns_goes_to_the_ai_handoff_owner(self):
        self.team_fixture(rows=[], members=[])
        self.f.db.get_single_value = Mock(return_value='fallback@example.invalid')
        self.module.validate_ticket(self.doc)
        self.assertEqual(self.doc.assigned_to, 'fallback@example.invalid')
        self.f.db.get_value = Mock(side_effect=lambda doctype, name, field: 0 if doctype == 'User' else 'North')
        self.assertIsNone(self.module.fallback_assignee(self.doc), 'A disabled handoff owner gets nothing')

    def saved_ticket(self, owner=''):
        """One stored ticket; each locked read gives a copy of what the last save wrote."""
        self.f.set_user = Mock()
        self.f.utils.get_fullname = lambda user: {'bala@example.invalid': 'Bala Kumaran'}.get(user, user)
        stored = {**self.doc, 'name': 'TKT-00005', 'assigned_to': owner}

        def get_doc(doctype, name, for_update=False):
            self.assertTrue(for_update, 'The ticket is read under its row lock')
            doc = Record(stored, check_permission=Mock(), has_permission=lambda ptype: True)
            doc['get_doc_before_save'] = lambda: Record(stored)
            doc['save'] = lambda: (self.module.validate_ticket(doc), stored.update(assigned_to=doc.assigned_to))
            return doc
        self.f.get_doc.side_effect = get_doc
        self.module.read, self.module.can_take = lambda name: Record(stored), self.can_take

        def require_access(*args, manage=False, **kwargs):
            if manage and not self.manager: raise PermissionError('Only communication managers')
        self.manager = False
        self.module.require_access = require_access
        sys.modules['relay_core.permissions'].can_manage = lambda: self.manager
        self.module.ticket_settings.agents_take.return_value = True
        return stored

    def test_of_two_people_who_take_a_ticket_the_first_gets_it_and_the_second_reads_who(self):
        stored = self.saved_ticket()
        self.f.session.user = 'bala@example.invalid'
        self.assertEqual(self.module.take('TKT-00005').assigned_to, 'bala@example.invalid')
        self.assertEqual(self.module.take('TKT-00005').assigned_to, 'bala@example.invalid', 'A repeated click changes nothing')
        for user, manager in (('asha@example.invalid', False), ('boss@example.invalid', True)):
            self.f.session.user, self.manager = user, manager
            with self.subTest(user=user), self.assertRaisesRegex(ValueError, 'Bala Kumaran already has this ticket'):
                self.module.take('TKT-00005')
        self.assertEqual(stored['assigned_to'], 'bala@example.invalid')

    def test_a_ticket_that_changed_since_the_request_began_is_read_again(self):
        """MariaDB refuses the row lock of the second person (1020) instead of showing the new owner."""
        stored = self.saved_ticket()
        self.f.db.rollback = Mock()
        self.f.QueryDeadlockError = type('QueryDeadlockError', (Exception,), {})
        self.f.session.user, read, conflicts = 'asha@example.invalid', self.f.get_doc.side_effect, []

        def conflict_once(*args, **kwargs):
            if not conflicts:
                conflicts.append(1)
                stored['assigned_to'] = 'bala@example.invalid'
                raise self.f.QueryDeadlockError(1020, 'Record has changed since last read')
            return read(*args, **kwargs)
        self.f.get_doc.side_effect = conflict_once
        with patch('relay_core.inbound.frappe', self.f), self.assertRaisesRegex(ValueError, 'Bala Kumaran already has this ticket'):
            self.module.take('TKT-00005')
        self.f.db.rollback.assert_called_once_with()

    def test_only_a_manager_moves_a_ticket_and_the_setting_keeps_taking_for_managers(self):
        stored = self.saved_ticket(owner='bala@example.invalid')
        self.f.session.user = 'asha@example.invalid'
        with self.assertRaises(PermissionError): self.module.assign('TKT-00005', 'chitra@example.invalid')
        with self.assertRaises(PermissionError): self.module.assign('TKT-00005', '')
        with self.assertRaisesRegex(ValueError, 'already has this ticket'): self.module.assign('TKT-00005', 'asha@example.invalid')
        stored['assigned_to'] = ''
        with self.assertRaises(PermissionError): self.module.assign('TKT-00005', 'chitra@example.invalid')
        self.module.ticket_settings.agents_take.return_value = False
        with self.assertRaises(PermissionError): self.module.take('TKT-00005')
        with self.assertRaises(PermissionError): self.module.assign('TKT-00005', 'asha@example.invalid')
        self.assertEqual(stored['assigned_to'], '')
        self.manager = True
        self.assertEqual(self.module.take('TKT-00005').assigned_to, 'asha@example.invalid')
        self.assertEqual(self.module.assign('TKT-00005', 'chitra@example.invalid').assigned_to, 'chitra@example.invalid')

    def test_a_ticket_says_whether_the_user_may_take_it(self):
        self.saved_ticket()
        ticket = lambda owner='', write=True: Record(assigned_to=owner, has_permission=lambda ptype: write)
        self.assertTrue(self.can_take(ticket()))
        self.assertFalse(self.can_take(ticket('bala@example.invalid')))
        self.assertFalse(self.can_take(ticket(write=False)), 'A reader takes no ticket')
        self.module.ticket_settings.agents_take.return_value = False
        self.assertFalse(self.can_take(ticket()))
        self.manager = True
        self.assertTrue(self.can_take(ticket()))

    def test_assignee_and_mentioned_people_read_it_outside_their_teams(self):
        self.doc.update(name='TKT-00003', assigned_to='owner@example.invalid', watchers=[Record(user='mentioned@example.invalid')])
        self.assertTrue(self.module.permission(self.doc, 'owner@example.invalid'))
        self.assertTrue(self.module.permission(self.doc, 'mentioned@example.invalid'))
        self.assertTrue(self.module.permission(self.doc, 'mentioned@example.invalid', 'read'))
        self.assertTrue(self.module.permission(self.doc, 'owner@example.invalid', 'write'), 'The assignee works the ticket')
        for ptype in ('write', 'delete', 'share'):
            self.assertFalse(self.module.permission(self.doc, 'mentioned@example.invalid', ptype),
                             'Mentioned people cannot change, reassign, close or mention')
        self.assertFalse(self.module.permission(self.doc, 'other@example.invalid'))
        self.access.allowed.return_value = True
        self.assertTrue(self.module.permission(self.doc, 'other@example.invalid'), 'Team members read it through the record')
        self.assertTrue(self.module.permission(self.doc, 'mentioned@example.invalid', 'write'),
                        'A mentioned person whose teams cover the record works it like any team member')
        chat = Record(self.doc, messages=[Record(message=self.message.name)])
        self.assertEqual(self.module.named_people(chat), set(), 'A chat ticket keeps its chat permissions')

    def test_query_lists_named_tickets_without_widening_chat_tickets(self):
        import sqlite3
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.executescript("""CREATE TABLE `tabRelay Ticket` (name TEXT, business_doctype TEXT, business_name TEXT, assigned_to TEXT,
                source_hub_event TEXT, source_provider_message_key TEXT, company TEXT, conversation_key TEXT);
            CREATE TABLE `tabRelay Ticket Message` (parent TEXT, parenttype TEXT, message TEXT);
            CREATE TABLE `tabRelay Ticket Watcher` (parent TEXT, parenttype TEXT, user TEXT);
            CREATE TABLE `tabRelay Message` (name TEXT, relay_contact TEXT, business_doctype TEXT, business_name TEXT);
            INSERT INTO `tabRelay Ticket` (name, business_doctype, business_name, assigned_to) VALUES
                ('assigned', 'Customer', 'C1', 'me'), ('mentioned', 'Customer', 'C1', NULL), ('chat', 'Customer', 'C1', 'me'),
                ('other', 'Customer', 'C1', NULL);
            INSERT INTO `tabRelay Ticket Watcher` VALUES ('mentioned', 'Relay Ticket', 'me'), ('chat', 'Relay Ticket', 'me');
            INSERT INTO `tabRelay Ticket Message` VALUES ('chat', 'Relay Ticket', 'M1');""")
        self.f.qb = types.SimpleNamespace(get_query=lambda doctype, **kw: types.SimpleNamespace(get_sql=lambda: 'SELECT NULL WHERE 0'))
        self.f.db.escape = lambda value: "'" + value + "'"
        self.access.explicit_condition = lambda doctype, user, allow_empty: '1=0'
        condition = self.module.query_condition('me')
        rows = {row[0] for row in db.execute(f'SELECT name FROM `tabRelay Ticket` WHERE {condition}')}
        self.assertEqual(rows, {'assigned', 'mentioned'})
        rows = {row[0] for row in db.execute(f'SELECT name FROM `tabRelay Ticket` WHERE {self.module.query_condition("someone")}')}
        self.assertEqual(rows, set())

    def test_a_chat_ticket_without_a_record_is_seen_only_by_readers_of_its_chat(self):
        readable = sys.modules['relay_core.permissions'].can_read_contact_as
        self.message.has_permission = Mock(return_value=True)
        self.f.get_doc.side_effect = lambda doctype, name: self.message
        chat = Record(name='TKT-00006', business_doctype=None, business_name=None, assigned_to='owner@example.invalid',
                      messages=[Record(message=self.message.name)], watchers=[])
        self.assertTrue(self.module.permission(chat, 'reader@example.invalid'))
        self.access.allowed.assert_not_called()
        readable.return_value = False
        self.assertFalse(self.module.permission(chat, 'reader@example.invalid'), 'Outside the contact\'s teams')
        self.assertFalse(self.module.permission(chat, 'owner@example.invalid'), 'Assignment alone does not open a chat')
        readable.return_value = True
        self.message.has_permission.return_value = False
        self.assertFalse(self.module.permission(chat, 'reader@example.invalid'))

    def test_query_lists_a_chat_ticket_without_a_record_only_to_readers_of_its_chat(self):
        import sqlite3
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.executescript("""CREATE TABLE `tabRelay Ticket` (name TEXT, business_doctype TEXT, business_name TEXT, assigned_to TEXT,
                source_hub_event TEXT, source_provider_message_key TEXT, company TEXT, conversation_key TEXT);
            CREATE TABLE `tabRelay Ticket Message` (parent TEXT, parenttype TEXT, message TEXT);
            CREATE TABLE `tabRelay Ticket Watcher` (parent TEXT, parenttype TEXT, user TEXT);
            CREATE TABLE `tabRelay Message` (name TEXT, relay_contact TEXT, business_doctype TEXT, business_name TEXT);
            INSERT INTO `tabRelay Ticket` (name) VALUES ('readable'), ('hidden'), ('empty');
            INSERT INTO `tabRelay Message` VALUES ('M1', 'C1', NULL, NULL), ('M2', 'C2', NULL, NULL);
            INSERT INTO `tabRelay Ticket Message` VALUES ('readable', 'Relay Ticket', 'M1'), ('hidden', 'Relay Ticket', 'M2');""")
        sql = {'Relay Message': "SELECT 'M1'", 'Relay Contact': "SELECT 'C1'"}
        self.f.qb = types.SimpleNamespace(get_query=lambda doctype, **kw: types.SimpleNamespace(get_sql=lambda: sql[doctype]))
        self.f.db.escape = lambda value: "'" + value + "'"
        self.access.explicit_condition = lambda doctype, user, allow_empty: (
            "(COALESCE(`tabRelay Ticket`.business_doctype,'')='' AND COALESCE(`tabRelay Ticket`.business_name,'')='')")
        rows = {row[0] for row in db.execute(f'SELECT name FROM `tabRelay Ticket` WHERE {self.module.query_condition("me")}')}
        self.assertEqual(rows, {'readable'})

    def test_create_without_messages_stores_the_record_and_mentions(self):
        inserted = Record(name='TKT-00004', ticket_status='Open', insert=Mock())
        self.f.get_doc.side_effect = None; self.f.get_doc.return_value = inserted
        self.f.parse_json = __import__('json').loads
        with patch('relay_core.ticket_tags.message_business') as message_business:
            self.module.create('Price list change', business_type='Customer', business_record='LOCAL-C1',
                               mentions='["agent@example.invalid"]', assigned_to='owner@example.invalid')
        message_business.assert_not_called()
        payload = self.f.get_doc.call_args.args[0]
        self.assertEqual((payload['business_doctype'], payload['business_name'], payload['messages']), ('Customer', 'LOCAL-C1', []))
        self.assertEqual(payload['watchers'], [{'user': 'agent@example.invalid'}])
        with self.assertRaisesRegex(ValueError, 'business record of the ticket'):
            self.module.create('Price list change', business_type='Customer')
        with self.assertRaisesRegex(ValueError, 'at most 50'):
            self.module.create('Price list change', messages=['x'] * 51, business_type='Customer', business_record='LOCAL-C1')

    def test_colleagues_and_mentions_view(self):
        self.module.require_access.reset_mock()
        with patch('relay_core.teams._agent_options', create=True) as options:
            sys.modules['relay_core.teams']._agent_options = options
            options.return_value = [Record(name='agent@example.invalid', full_name='Local Agent')]
            self.assertEqual(self.module.colleagues('Lo_'), [{'value': 'agent@example.invalid', 'label': 'Local Agent'}])
            options.assert_called_once_with('Lo\\_', colleague_of='creator@example.invalid')
            self.module.colleagues('Lo', mention='1')
            options.assert_called_with('Lo', colleague_of=None)
        self.module.require_access.assert_called_with()
        with self.assertRaises(ValueError): self.module.colleagues('x' * 81)
        self.f.get_list = Mock(return_value=[])
        self.module.mentioned_tickets = Mock(return_value=['TKT-00004'])
        self.module.directory(mentioned='1')
        self.assertEqual(listed(self.f.get_list.call_args), {'name': ['in', ['TKT-00004']]})
        self.module._status_names = Mock(return_value=['Closed'])
        for closed, expected in ((['TKT-00004', 'TKT-00005'], ['TKT-00004']), (['TKT-00005'], [''])):
            self.module._resolved_today = Mock(return_value=closed)
            self.module.directory(mentioned='1', resolved_today='1')
            self.assertEqual(listed(self.f.get_list.call_args)['name'], ['in', expected],
                             'Mentioned and resolved today both apply')


def listed(call, module=None):
    """The dict filters of a staff ticket list call; it fails unless the AI-owned episode filter is applied."""
    nested = call.kwargs['filters']
    conditions = nested[::2]
    assert all(operator == 'and' for operator in nested[1::2]), nested
    assert conditions[-1] == [['ai_disabled', '=', 1], 'or', ['active_scope_key', 'is', 'not set']], nested
    plain = [row for row in conditions[:-1] if row[1] != 'or']
    return {field: value[0] if operator == '=' else [operator, *value] for field, operator, *value in plain}


def listed_groups(call):
    nested = call.kwargs['filters']
    return [row for row in nested[::2][:-1] if row[1] == 'or']


class Record(dict):
    def __getattr__(self, key):
        return self.get(key)

    def __setattr__(self, key, value):
        self[key] = value


class EpisodeTests(unittest.TestCase):
    def setUp(self):
        TicketTests.setUp(self)
        self.message = Record(name='RELAY-MSG-0000000001', channel='Sim Channel',
            relay_contact='Sim Contact', sender_endpoint='sim@example.invalid',
            conversation_key='Sim Conversation', provider_message_key='Sim Provider Key')
        self.scope = dict(company='Sim Company', conversation_key='Sim Conversation',
                          business_doctype='Customer', business_name='Sim Customer')
        self.ticket = None
        self.module._episode_scope = Mock(return_value=(self.scope, 'scope-key'))
        self.module._lock_episode_routing = Mock()
        self.module.episode_owner_allowed = Mock(return_value=True)
        self.f.QueryDeadlockError = type("QueryDeadlockError", (Exception,), {})
        self.f.db = Mock()
        self.f.db.get_value.side_effect = self.lookup
        self.f.db.set_value.side_effect = self.set_value
        self.f.get_doc.side_effect = self.get_doc
        self.module.require_access = Mock()
        self.permissions = types.SimpleNamespace(require_administrator=Mock())
        self.patcher = patch.dict(sys.modules, {'relay_core.permissions': self.permissions})
        self.patcher.start(); self.addCleanup(self.patcher.stop)

    def lookup(self, doctype, filters, *args, **kwargs):
        if doctype == 'Relay Ticket' and self.ticket and all(self.ticket.get(k) == v for k,v in filters.items()):
            return self.ticket.name

    def set_value(self, doctype, name, key, value, **kwargs):
        if doctype == 'Relay Message': self.message[key] = value

    def get_doc(self, doctype, name=None, **kwargs):
        if isinstance(doctype, dict):
            self.ticket = Record(doctype, name='TKT-00001')
            self.ticket.messages = [Record(row) for row in self.ticket.get('messages') or []]
            self.ticket.insert = Mock(return_value=self.ticket)
            self.ticket.save = Mock(return_value=self.ticket)
            return self.ticket
        return self.message if doctype == 'Relay Message' else self.ticket

    def test_ai_handoff_episode_gets_the_decision_type(self):
        self.module.ticket_settings.type_names.return_value = ['General', 'Return / Exchange']
        run = Record(name='RUN-1', message=self.message.name,
                     decision='{"reason":"Replace damaged parcel","ticket_type":"Return / Exchange"}')
        self.message.direction = 'Incoming'
        ticket = self.module.ensure_episode(self.message, owner='Sim Agent', run=run)
        self.assertEqual((ticket.subject, ticket.ticket_type), ('Replace damaged parcel', 'Return / Exchange'))

    def test_same_source_replays_closed_released_ticket_without_reopening(self):
        ticket = self.module.ensure_episode(self.message, owner='Sim Agent')
        key = ticket.source_action_key
        ticket.ticket_status, ticket.active_scope_key = 'Closed', None
        self.module.ensure_episode(self.message, owner='Sim Agent')
        self.assertEqual(ticket.source_action_key, key)
        self.assertEqual(ticket.ticket_status, 'Closed')
        ticket.insert.assert_called_once()

    def test_replay_preserves_staff_assignment_even_if_automatic_owner_is_unavailable(self):
        ticket = self.module.ensure_episode(self.message, owner='Sim Agent')
        ticket.assigned_to, ticket.ticket_status = 'Sim Staff', 'Closed'
        self.module.episode_owner_allowed.side_effect = lambda user, message: user == 'Sim Staff'
        self.module.ensure_episode(self.message, owner='Unavailable automatic owner')
        self.assertEqual((ticket.assigned_to, ticket.ticket_status), ('Sim Staff', 'Closed'))
        self.module.episode_owner_allowed.return_value = False
        self.module.episode_owner_allowed.side_effect = None
        with self.assertRaisesRegex(ValueError, 'authorized assignment'):
            self.module.ensure_episode(self.message, owner='Sim Agent')
        self.assertEqual(ticket.assigned_to, 'Sim Staff')

    def test_failed_transition_cannot_authorize_a_later_document_save(self):
        ticket = self.module.ensure_episode(self.message, owner='Sim Agent')
        ticket.save.side_effect = ValueError('Local validation failure')
        with self.assertRaises(ValueError): self.module.ensure_episode(self.message, owner='Sim Agent')
        self.assertIsNone(self.module._episode_transition.get())

    def test_new_message_reopens_hold_and_reuses_active_scope_without_growing_evidence(self):
        ticket = self.module.ensure_episode(self.message, owner='Sim Agent')
        ticket.ticket_status, ticket.ai_disabled, ticket.generation = 'Closed', 1, 9
        self.message.update(name='RELAY-MSG-0000000002', ticket=None, provider_message_key='Second source')
        result = self.module.ensure_episode(self.message, owner='Sim Agent')
        self.assertIs(result, ticket)
        self.assertEqual((ticket.ticket_status, ticket.ai_disabled, ticket.generation), ('Open', 1, 9))
        self.assertEqual(len(ticket.messages), 1)

    def test_a_held_chat_with_several_tickets_leaves_a_new_message_unmatched(self):
        ticket = self.module.ensure_episode(self.message, owner='Sim Agent')
        ticket.ticket_status, ticket.ai_disabled = 'Closed', 1
        self.open_parts.return_value = ['TKT-00002']
        self.message.update(name='RELAY-MSG-0000000002', ticket=None, provider_message_key='Second source')
        self.assertIs(self.module.ensure_episode(self.message, owner='Sim Agent'), ticket)
        self.assertEqual((ticket.ticket_status, [row.message for row in ticket.messages]), ('Closed', ['RELAY-MSG-0000000001']))

    def test_released_scope_creates_new_episode_only_for_new_source(self):
        first = self.module.ensure_episode(self.message, owner='Sim Agent')
        first.active_scope_key = None
        self.message.update(name='RELAY-MSG-0000000002', ticket=None, provider_message_key='Second source')
        second = self.module.ensure_episode(self.message, owner='Sim Agent')
        self.assertIsNot(first, second)
        self.assertNotEqual(first.source_action_key, second.source_action_key)

    def test_assignment_failure_rolls_back_without_link_or_ticket(self):
        self.module.episode_owner_allowed.return_value = False
        with self.assertRaisesRegex(ValueError, 'owner'):
            self.module.ensure_episode(self.message, owner='Disabled')
        self.assertIsNone(self.ticket)
        self.f.db.set_value.assert_not_called()
        self.f.db.rollback.assert_called_once_with(save_point='ensure_episode')

    def test_linked_ticket_scope_mismatch_fails_closed(self):
        ticket = self.module.ensure_episode(self.message, owner='Sim Agent')
        ticket.company = 'Other Company'
        with self.assertRaisesRegex(ValueError, 'scope'):
            self.module.ensure_episode(self.message, owner='Sim Agent')

    def test_changed_message_scope_is_rejected_before_assignment(self):
        self.module._episode_scope.side_effect = [(self.scope, 'scope'), (self.scope, 'changed')]
        with self.assertRaisesRegex(ValueError, 'scope changed'):
            self.module.ensure_episode(self.message, owner='Sim Agent')
        self.module.episode_owner_allowed.assert_not_called()

    def test_retryable_database_error_is_not_masked_by_missing_savepoint(self):
        self.module._lock_episode_routing.side_effect = self.f.QueryDeadlockError('retry transaction')
        with self.assertRaises(self.f.QueryDeadlockError):
            self.module.ensure_episode(self.message, owner='Sim Agent')
        self.f.db.rollback.assert_not_called()

    def test_legacy_linked_handoff_keeps_original_key_and_gains_episode_scope(self):
        ticket = self.module.ensure_episode(self.message, owner='Sim Agent')
        ticket.conversation_key = None
        ticket.active_scope_key = None
        ticket.messages = [Record(message=self.message.name)]
        key = ticket.source_action_key
        self.module.ensure_episode(self.message, owner='Sim Agent')
        self.assertEqual(ticket.source_action_key, key)
        self.assertEqual(ticket.conversation_key, self.scope['conversation_key'])
        self.assertEqual(ticket.active_scope_key, 'scope-key')

    def test_run_cannot_reassign_another_source(self):
        run = Record(name='Sim Run', message='Other source')
        with self.assertRaisesRegex(ValueError, 'another source'):
            self.module.ensure_episode(self.message, owner='Sim Agent', run=run)
        self.assertIsNone(self.ticket)

    def test_message_link_advances_version_and_replay_does_not_rewrite_it(self):
        ticket = self.module.ensure_episode(self.message, owner='Sim Agent')
        self.f.db.set_value.assert_called_once_with('Relay Message', self.message.name, 'ticket', ticket.name)
        self.module.ensure_episode(self.message, owner='Sim Agent')
        self.f.db.set_value.assert_called_once()


class TranscriptTests(unittest.TestCase):
    def setUp(self):
        TicketTests.setUp(self)
        self.ticket = Record(name='TKT-00001', check_permission=Mock(),
            company='Sim Company', conversation_key='Sim Conversation', business_doctype='Customer', business_name='Sim Customer')
        self.rows = [Record(name=f'RELAY-MSG-{i:010d}', ticket=self.ticket.name,
            conversation_key=self.ticket.conversation_key, business_doctype='Customer', business_name='Sim Customer',
            relay_contact='Sim Contact', channel='Sim Channel', content='Quantity 25, amount 1250',
            check_permission=Mock(), apply_fieldlevel_read_permissions=Mock()) for i in range(1, 62)]
        self.f.get_doc.side_effect = lambda dt, name: self.ticket if dt == 'Relay Ticket' else (
            next(row for row in self.rows if row.name == name) if dt == 'Relay Message' else Record(company='Sim Company', check_permission=Mock()))
        self.f.get_list = Mock(side_effect=lambda dt, **kw: [r for r in self.rows if not kw['filters'].get('name')
            or r.name > kw['filters']['name'][1]][:kw['page_length']])

    def test_transcript_over_fifty_uses_bounded_keyset_pages(self):
        first = self.module.transcript(self.ticket.name)
        second = self.module.transcript(self.ticket.name, **first['next'])
        self.assertEqual((len(first['items']), len(second['items']), second['next']), (50, 11, None))
        self.assertEqual(len({row['name'] for row in first['items']+second['items']}), 61)
        self.assertEqual(set(first), {'items', 'next'})
        self.rows[0].apply_fieldlevel_read_permissions.assert_called_once()

    def test_transcript_checks_ticket_message_scope_and_cursor(self):
        self.ticket.check_permission.side_effect = PermissionError
        with self.assertRaises(PermissionError): self.module.transcript(self.ticket.name)
        self.ticket.check_permission.side_effect = None
        self.rows[0].check_permission.side_effect = PermissionError
        with self.assertRaises(PermissionError): self.module.transcript(self.ticket.name)
        self.rows[0].check_permission.side_effect = None
        self.f.PermissionError = PermissionError
        self.f.throw = lambda message, *args: (_ for _ in ()).throw(PermissionError(message))
        self.rows[0].ticket = 'Other'
        with self.assertRaises(PermissionError): self.module.transcript(self.ticket.name, after=self.rows[0].name)
        self.rows[0].ticket = self.ticket.name
        self.rows[0].business_name = 'Other Business'
        with self.assertRaises(PermissionError): self.module.transcript(self.ticket.name)

    def test_transcript_rejects_invalid_page_limits(self):
        for limit in (0, 101, True, 'bad', -1):
            with self.assertRaises(ValueError): self.module.transcript(self.ticket.name, limit=limit)

    def test_legacy_transcript_uses_only_explicit_links_and_read_permissions(self):
        self.ticket.company = None
        self.ticket.conversation_key = None
        self.ticket.messages = [Record(message=row.name) for row in self.rows[:2]]
        for row in self.rows[:2]:
            row.ticket = None
            row.business_name = 'Other readable business'
        self.f.get_list.side_effect = lambda dt, **kw: [row for row in self.rows
            if row.name in kw['filters']['name'][1]][:kw['page_length']]
        first = self.module.transcript(self.ticket.name, limit=1)
        second = self.module.transcript(self.ticket.name, limit=1, **first['next'])
        self.assertEqual([row['name'] for row in first['items'] + second['items']],
                         [row.name for row in self.rows[:2]])
        self.assertIsNone(second['next'])
        self.assertEqual(set(first['items'][0]), {'name','content','direction','status','creation','sent_at','message_type','channel'})
        with self.assertRaises(PermissionError):
            self.module.transcript(self.ticket.name, after=self.rows[2].name)
        self.rows[0].check_permission.side_effect = PermissionError
        with self.assertRaises(PermissionError): self.module.transcript(self.ticket.name)
        self.rows[0].check_permission.side_effect = None
        self.module.readable_contact.side_effect = PermissionError
        with self.assertRaises(PermissionError): self.module.transcript(self.ticket.name)
        self.module.readable_contact.side_effect = None
        original = self.f.get_doc.side_effect
        self.f.get_doc.side_effect = lambda dt, name: Record(check_permission=Mock(side_effect=PermissionError)) if dt == 'Relay Channel' else original(dt,name)
        with self.assertRaises(PermissionError): self.module.transcript(self.ticket.name)

    def test_linked_transcript_follows_message_time_for_imported_history(self):
        self.ticket.company = None
        live, imported = self.rows[0], self.rows[1]
        live.creation = live.sent_at = '2026-10-25 10:00:00'
        imported.creation, imported.sent_at = '2026-10-27 18:00:00', '2026-10-21 09:00:00'
        self.ticket.messages = [Record(message=row.name) for row in (live, imported)]
        self.f.get_list.side_effect = lambda dt, **kw: [row for row in self.rows if row.name in kw['filters']['name'][1]]
        first = self.module.transcript(self.ticket.name, limit=1)
        second = self.module.transcript(self.ticket.name, limit=1, **first['next'])
        self.assertEqual([row['name'] for row in first['items'] + second['items']], [imported.name, live.name])
        self.assertIsNone(second['next'])

    def test_legacy_journals_are_empty_and_cannot_use_episode_cursors(self):
        self.ticket.company = None
        for method in (self.module.ai_history, self.module.deliveries):
            self.assertEqual(method(self.ticket.name), {'items': [], 'next': None})
            with self.assertRaises(PermissionError): method(self.ticket.name, before='RELAY-AR-0000000001')
            self.ticket.check_permission.side_effect = PermissionError
            with self.assertRaises(PermissionError): method(self.ticket.name)
            self.ticket.check_permission.side_effect = None
        self.f.get_all.assert_not_called()


class CompanyPermissionTests(unittest.TestCase):
    def setUp(self):
        from relay_core import permissions
        self.module = permissions
        self.f = types.SimpleNamespace(session=Record(user='Sim Agent'), has_permission=Mock(return_value=True),
            qb=types.SimpleNamespace(get_query=Mock()), get_doc=Mock(), db=types.SimpleNamespace(exists=Mock(return_value=True)),
            permissions=types.SimpleNamespace(has_permission=Mock(
                side_effect=lambda doctype, ptype, doc, user=None, print_logs=True: doc.has_permission(ptype, user=user))))
        self.f.qb.get_query.return_value.run.return_value = [('Sim Company',)]
        self.f.qb.get_query.return_value.get_sql.return_value = 'SELECT name FROM allowed_companies'
        self.f.get_doc.return_value.has_permission.return_value = True
        self.patcher = patch.dict(sys.modules, {'frappe': self.f})
        self.patcher.start(); self.addCleanup(self.patcher.stop)

    def test_company_requires_query_and_document_permission(self):
        self.assertTrue(self.module.company_allowed('Sim Company'))
        self.f.qb.get_query.return_value.run.return_value = []
        self.assertFalse(self.module.company_allowed('Other Company'))
        self.f.qb.get_query.return_value.run.return_value = [('Sim Company',)]
        self.f.get_doc.return_value.has_permission.return_value = False
        self.assertFalse(self.module.company_allowed('Sim Company'))
        self.assertFalse(self.module.company_allowed(None))

    def test_company_query_filters_before_pagination_and_preserves_manual_tickets(self):
        condition = self.module.company_condition('Relay Ticket')
        self.assertIn('company IN (SELECT name FROM allowed_companies)', condition)
        self.f.has_permission.return_value = False
        self.assertFalse(self.module.company_allowed('Sim Company'))
        self.assertEqual(self.module.company_condition('Relay Ticket'), "COALESCE(`tabRelay Ticket`.company,'')=''")
        self.assertEqual(self.module.company_condition('Relay Ticket', 'Administrator'), '1=1')


class EpisodeScopeTests(unittest.TestCase):
    def setUp(self):
        TicketTests.setUp(self)
        self.f.local = Record(site='relay.test')
        self.f.db = Mock()
        self.f.db.get_value.return_value = 'Sim Company'
        self.message = Record(name='RELAY-MSG-0000000001', relay_contact='Sim Contact', channel='Sim Channel',
            conversation_key='Sim Conversation', sender_endpoint='sim@example.invalid')
        self.business = types.SimpleNamespace(reference=Mock(return_value=('Customer','Shared Party')))
        self.provenance = types.SimpleNamespace(context_of=lambda doc: {}, conversation_key=lambda *args:'Fallback conversation')
        self.patch = patch.dict(sys.modules, {'relay_core.business_access':self.business,
            'relay_core.automation.provenance':self.provenance})
        self.patch.start(); self.addCleanup(self.patch.stop)

    def test_scope_separates_site_company_business_type_and_contact(self):
        scope, original = self.module._episode_scope(self.message)
        self.assertEqual(scope['company'], 'Sim Company')
        self.message.generation = 20
        self.assertEqual(self.module._episode_scope(self.message)[1], original)
        self.business.reference.return_value = ('Supplier','Shared Party')
        self.assertNotEqual(self.module._episode_scope(self.message)[1], original)
        self.business.reference.return_value = ('Customer','Shared Party')
        self.f.db.get_value.return_value = 'Other Company'
        self.assertNotEqual(self.module._episode_scope(self.message)[1], original)
        self.f.db.get_value.return_value = 'Sim Company'
        self.f.local.site = 'other.local'
        self.assertNotEqual(self.module._episode_scope(self.message)[1], original)
        self.f.local.site = 'relay.test'; self.message.relay_contact = 'Other Contact'
        self.assertNotEqual(self.module._episode_scope(self.message)[1], original)

    def test_incomplete_scope_cannot_create_an_episode(self):
        self.f.db.get_value.return_value = None
        with self.assertRaises(ValueError): self.module._episode_scope(self.message)
        self.f.db.get_value.return_value = 'Sim Company'
        self.business.reference.return_value = None
        with self.assertRaises(ValueError): self.module._episode_scope(self.message)

    def test_existing_routing_mutex_rejects_identity_changes(self):
        self.f.get_doc.side_effect = None
        self.f.get_doc.return_value = Record(relay_contact='Other Contact', channel='Sim Channel', endpoint='sim@example.invalid')
        automation = types.SimpleNamespace(internal_save=Mock())
        with patch.dict(sys.modules, {'relay_core.automation.service':automation}):
            with self.assertRaisesRegex(ValueError, 'routing identity'):
                self.module._lock_episode_routing(self.message, 'Sim Conversation')
        self.f.get_doc.assert_called_once_with('Relay Business Routing', 'Sim Company', for_update=True)
        automation.internal_save.assert_not_called()

    def test_concurrent_unique_routing_insert_reuses_the_winner(self):
        self.f.DuplicateEntryError = type('DuplicateEntryError', (Exception,), {})
        self.f.UniqueValidationError = type('UniqueValidationError', (Exception,), {})
        self.f.db.get_value.side_effect = ['Sim Contact', None, 'Sim Routing Winner']
        self.f.get_doc.side_effect = None
        self.f.get_doc.return_value = Record(relay_contact='Sim Contact', channel='Sim Channel', endpoint='sim@example.invalid')
        automation = types.SimpleNamespace(internal_save=Mock(side_effect=self.f.UniqueValidationError()))
        with patch.dict(sys.modules, {'relay_core.automation.service':automation}):
            self.module._lock_episode_routing(self.message, 'Sim Conversation')
        self.f.db.rollback.assert_called_once_with(save_point='episode_routing')
        self.f.get_doc.assert_called_with('Relay Business Routing', 'Sim Routing Winner', for_update=True)

    def test_contact_is_locked_before_the_routing_row(self):
        self.f.get_doc.side_effect = None
        self.f.get_doc.return_value = Record(relay_contact='Sim Contact', channel='Sim Channel', endpoint='sim@example.invalid')
        order = Mock()
        order.attach_mock(self.f.db.get_value, 'get_value')
        order.attach_mock(self.f.get_doc, 'get_doc')
        with patch.dict(sys.modules, {'relay_core.automation.service':types.SimpleNamespace(internal_save=Mock())}):
            self.module._lock_episode_routing(self.message, 'Sim Conversation')
        self.assertEqual(order.mock_calls[0], call.get_value('Relay Contact', 'Sim Contact', 'name', for_update=True))
        self.assertEqual(order.mock_calls[-1], call.get_doc('Relay Business Routing', 'Sim Company', for_update=True))


class OwnershipTests(unittest.TestCase):
    def setUp(self):
        TicketTests.setUp(self)
        self.doc = Record(name='TKT-00001', ai_disabled=0, generation=4,
            active_scope_key='Sim Scope', ticket_status='Open',
            check_permission=Mock(), save=Mock())
        self.f.session = Record(user='Sim Staff')
        self.f.db = Mock()
        self.f.get_doc.side_effect = None
        self.f.get_doc.return_value = self.doc
        self.enterContext(patch.dict(sys.modules, {'frappe.utils': types.SimpleNamespace(now_datetime=lambda: 'now')}))

    def test_claim_locks_checks_access_and_changes_ownership_once(self):
        result = self.module.claim(self.doc.name)
        self.assertEqual(result, dict(name=self.doc.name, ai_disabled=True, generation=5))
        self.f.get_doc.assert_called_with('Relay Ticket', self.doc.name, for_update=True)
        self.doc.check_permission.assert_called_with('write')
        self.assertEqual((self.doc.ownership_actor, self.doc.ownership_at), ('Sim Staff','now'))
        self.assertEqual(self.module.claim(self.doc.name), result)
        self.doc.save.assert_called_once()
        self.assertIsNone(self.module._episode_transition.get())

    def test_staff_claim_records_actor_even_when_triage_already_holds(self):
        self.doc.ai_disabled, self.doc.ownership_actor = 1, 'Administrator'
        self.assertEqual(self.module.claim(self.doc.name)['generation'], 5)
        self.assertEqual(self.doc.ownership_actor, 'Sim Staff')
        self.module.hold_episode(self.doc.name)
        self.assertEqual(self.doc.generation, 5)

    def test_denied_claim_and_resume_never_mutate(self):
        self.doc.check_permission.side_effect = PermissionError
        for method in (self.module.claim, self.module.resume_ai):
            with self.assertRaises(PermissionError): method(self.doc.name)
        self.doc.save.assert_not_called()
        self.assertEqual(self.doc.generation, 4)

    def test_resume_requires_active_episode_and_keeps_old_workers_fenced(self):
        run = Record(ticket=self.doc.name, ownership_generation=4)
        self.module.check_episode(run)
        self.module.claim(self.doc.name)
        with self.assertRaises(ValueError): self.module.check_episode(run)
        result = self.module.resume_ai(self.doc.name)
        self.assertEqual(result, dict(name=self.doc.name, ai_disabled=False, generation=6))
        with self.assertRaises(ValueError): self.module.check_episode(run)
        self.module.check_episode(Record(ticket=self.doc.name, ownership_generation=6))
        self.doc.active_scope_key = None
        with self.assertRaises(ValueError): self.module.resume_ai(self.doc.name)
        with self.assertRaises(ValueError): self.module.check_episode(Record(ticket=self.doc.name, ownership_generation=6))

    def test_close_without_an_episode_only_sets_the_closed_status(self):
        self.doc.active_scope_key = None
        result = self.module.close_and_release(self.doc.name)
        self.assertEqual((result['ticket_status'], self.doc.generation, self.doc.ai_disabled), ('Closed', 4, 0))
        self.doc.save.assert_called_once_with()
        self.doc.check_permission.assert_called_with('write')

    def test_the_ai_stays_held_until_the_last_ticket_of_the_hand_over_closes(self):
        self.open_parts.return_value = ['TKT-00002']
        self.module.close_and_release(self.doc.name)
        self.assertEqual((self.doc.ticket_status, self.doc.active_scope_key), ('Closed', 'Sim Scope'))
        part = Record(name='TKT-00002', ticket_status='Closed')
        self.conversation_ticket.return_value = self.doc.name
        self.module.release_conversation(part)
        self.assertEqual(self.doc.active_scope_key, 'Sim Scope', 'A third ticket is still open')
        self.open_parts.return_value = []
        self.module.release_conversation(Record(name='TKT-00002', ticket_status='Open'))
        self.assertEqual(self.doc.active_scope_key, 'Sim Scope')
        self.module.release_conversation(part)
        self.assertIsNone(self.doc.active_scope_key)
        self.doc.save.assert_called_with(ignore_permissions=True)

    def test_explicit_release_clears_scope_and_fences_old_workers(self):
        result = self.module.close_and_release(self.doc.name)
        self.assertEqual(result['ticket_status'], 'Closed')
        self.assertTrue(result['ai_disabled'])
        self.assertIsNone(self.doc.active_scope_key)
        self.assertEqual(self.doc.generation, 5)
        self.module.close_and_release(self.doc.name)
        self.assertEqual(self.doc.generation, 5)

    def test_manual_message_holds_only_current_business_scope(self):
        scope = dict(conversation_key='Sim Conversation')
        self.module._episode_scope = Mock(return_value=(scope, 'Sim Business Scope'))
        self.module._lock_episode_routing = Mock()
        self.module.hold_episode = Mock()
        source = Record(name='Sim Source', channel='Sim Channel', ticket='Old Episode', business_name='Sim Supplier')
        self.f.db.get_value.side_effect = lambda dt, *a, **kw: 'Sim Company' if dt == 'Relay Channel' else self.doc.name
        self.module.manual_takeover(source)
        self.module.hold_episode.assert_called_once_with(self.doc.name, claim=True)
        self.f.db.get_value.assert_any_call('Relay Ticket', {'active_scope_key':'Sim Business Scope'}, 'name', for_update=True)
        self.module.hold_episode.reset_mock()
        source.name = None
        self.module.manual_takeover(source)
        self.module.hold_episode.assert_called_once_with(self.doc.name, claim=True)
        self.module.hold_episode.reset_mock()
        self.f.db.get_value.side_effect = lambda dt, *a, **kw: 'Sim Company' if dt == 'Relay Channel' else None
        self.module.manual_takeover(source)
        self.module.hold_episode.assert_not_called()  # A released episode stays released.

    def test_failed_save_restores_private_transition_guard(self):
        self.doc.save.side_effect = ValueError('Journal transaction failed')
        with self.assertRaises(ValueError): self.module.claim(self.doc.name)
        self.assertIsNone(self.module._episode_transition.get())


    def test_staff_status_change_holds_the_episode(self):
        for status in ('Waiting', 'Closed'):
            with self.subTest(status=status):
                previous = Record(generation=4, ticket_status='Open', conversation_key='Sim Conversation',
                    active_scope_key='Sim Scope', ai_disabled=0)
                doc = Record(previous, name=self.doc.name, subject='Staff review',
                    messages=[Record(message=self.message.name)], ticket_status=status, check_permission=Mock(),
                    get_doc_before_save=lambda: previous)
                self.f.get_doc.side_effect = lambda dt, *a, **kw: previous if dt=='Relay Ticket' else self.message
                self.module._episode_scope = Mock(return_value=({'conversation_key':'Sim Conversation'},'Sim Scope'))
                self.module.validate_ticket(doc)
                self.assertEqual((doc.ai_disabled, doc.generation), (1,5))
                self.assertEqual(doc.active_scope_key, 'Sim Scope')

    def test_legacy_channel_manual_message_does_not_require_episode_configuration(self):
        self.f.db.get_value.return_value = None
        self.module._episode_scope = Mock()
        self.module.manual_takeover(Record(name='Source', channel='Legacy Channel', business_name='Supplier'))
        self.module._episode_scope.assert_not_called()

    def test_staff_reply_with_ai_off_touches_no_episode(self):
        self.module._episode_scope = Mock()
        with patch.object(self.module.ai_features, 'is_enabled', return_value=False):
            self.module.manual_takeover(Record(name='Sim Source', channel='Sim Channel', business_name='Sim Supplier'))
        self.module._episode_scope.assert_not_called()
        self.f.db.get_value.assert_not_called()

    def test_staff_reply_without_an_episode_opens_no_ticket(self):
        self.module._episode_scope = Mock(return_value=(dict(conversation_key='Sim Conversation'), 'Sim Business Scope'))
        self.module._lock_episode_routing = Mock()
        self.module.hold_episode = Mock()
        self.module.ensure_episode = Mock()
        self.f.db.get_value.side_effect = lambda dt, *a, **kw: 'Sim Company' if dt == 'Relay Channel' else None
        source = Record(name='Sim Source', channel='Sim Channel', business_name='Sim Supplier', check_permission=Mock())
        self.module.manual_takeover(source)
        self.module.ensure_episode.assert_not_called()
        self.module.hold_episode.assert_not_called()
        self.assertIsNone(source.ticket)


class TicketHistoryTests(unittest.TestCase):
    def setUp(self):
        import json
        self.json = json
        TicketTests.setUp(self)
        self.ticket = Record(name='TKT-00001', company='Sim Company',
            conversation_key='Sim Conversation', business_doctype='Supplier', business_name='Sim Supplier',
            generation=2, ai_disabled=0, check_permission=Mock())
        self.source = Record(ticket=self.ticket.name, company='Sim Company', conversation_key='Sim Conversation',
            business_doctype='Supplier', business_name='Sim Supplier', channel='Sim Channel', relay_contact='Sim Contact',
            check_permission=Mock(), apply_fieldlevel_read_permissions=Mock())
        self.channel = Record(company='Sim Company', check_permission=Mock())
        self.run = Record(name='RELAY-AR-0000000002', message='RELAY-MSG-0000000001', ticket=self.ticket.name,
            skill='Sim Event', skill_version='version', status='Completed', stage='Event', creation='now', ownership_generation=2,
            search_plan=json.dumps({'plan':{'reference':'ledger', 'purpose':'Check October', 'arguments':{'secret':'private'}}, 'confirmed_by':'Sim Yes'}),
            decision=json.dumps({'reads':[{'arguments':{'secret':'private'},'digest':'private','tool':'ledger'}], 'reply':'private'}))
        self.action = Record(name='Sim Action', action='create_draft', step=0, status='Completed', approval_evidence='private')
        self.delivery = Record(name='Sim Delivery', status='Uncertain', payload=json.dumps({'automation_run':self.run.name,'secret':'private'}))
        self.f.get_doc.side_effect = lambda dt, name: {'Relay Ticket':self.ticket, 'Relay Message':self.source,
            'Relay Channel':self.channel, 'Relay Automation Run':self.run}[dt]
        self.f.db = Mock(get_value=Mock(return_value='Payment review'))
        self.f.get_all.side_effect = lambda dt, **kw: {'Relay Automation Run':[self.run],
            'Relay Flow Action':[self.action], 'Relay Message Action':[self.delivery]}[dt]

    def test_delivery_projection_pages_and_checks_permissions(self):
        row = Record(name='Sim Delivery', kind='Message', status='Queued', creation='now',
            source_message=self.run.message, channel='Sim Channel')
        self.module._delivery_rows = Mock(return_value=[row])
        result = self.module.deliveries(self.ticket.name)
        self.assertEqual(result, {'items':[dict(name=row.name,kind='Message',status='Queued',creation='now')],'next':None})
        self.channel.company = 'Other Company'
        with self.assertRaises(PermissionError): self.module.deliveries(self.ticket.name)
        self.channel.company = 'Sim Company'
        self.source.check_permission.side_effect = PermissionError
        with self.assertRaises(PermissionError): self.module.deliveries(self.ticket.name)
        self.module._delivery_rows.return_value = []
        with self.assertRaises(PermissionError): self.module.deliveries(self.ticket.name,before='Other Delivery')
        for limit in (True,0,101,{},'bad'):
            with self.assertRaises(ValueError): self.module.deliveries(self.ticket.name,limit=limit)

    def test_history_is_bounded_operational_projection_without_raw_data(self):
        result = self.module.ai_history(self.ticket.name)
        self.assertEqual(set(result), {'items','next'})
        row = result['items'][0]
        self.assertEqual(row['event'], 'Payment review')
        self.assertEqual(row['read_count'], 1)
        self.assertTrue(row['search']['confirmed'])
        self.assertEqual(row['actions'][0], dict(name='Sim Action', action='create_draft', step=1, status='Completed', approval='Recorded',
            capability_hash=None, expires_on=None, rejection_reason=None, duplicate_of=None))
        self.assertEqual(row['deliveries'], [dict(name='Sim Delivery',status='Uncertain')])
        self.assertNotIn('private', self.json.dumps(result))
        self.f.get_all.assert_any_call('Relay Automation Run', filters={'ticket':self.ticket.name},
            fields=['name','message','skill','skill_version','status','stage','creation','search_plan','decision','ownership_generation'],
            order_by='name desc', limit_page_length=21)

    def test_history_denies_ticket_message_channel_and_cross_company_access(self):
        for doc in (self.ticket, self.source, self.channel):
            doc.check_permission.side_effect = PermissionError
            with self.assertRaises(PermissionError): self.module.ai_history(self.ticket.name)
            doc.check_permission.side_effect = None
        self.channel.company = 'Other Company'
        with self.assertRaises(PermissionError): self.module.ai_history(self.ticket.name)

    def test_cursor_scope_and_limits_are_checked(self):
        for limit in (0, 51, True, {}, 'bad'):
            with self.assertRaises(ValueError): self.module.ai_history(self.ticket.name, limit=limit)
        self.run.ticket = 'Other ticket'
        with self.assertRaises(PermissionError): self.module.ai_history(self.ticket.name, before=self.run.name)

    def test_history_pages_use_the_ticket_bound_cursor(self):
        older = Record(self.run, name='RELAY-AR-0000000001')
        original = self.f.get_all.side_effect
        def rows(dt, **kwargs):
            if dt != 'Relay Automation Run': return original(dt, **kwargs)
            return [older] if kwargs['filters'].get('name') else [self.run, older]
        self.f.get_all.side_effect = rows
        first = self.module.ai_history(self.ticket.name, limit=1)
        self.assertEqual(first['next'], {'before':self.run.name})
        second = self.module.ai_history(self.ticket.name, limit=1, **first['next'])
        self.assertEqual(second['items'][0]['name'], older.name)
        self.assertIsNone(second['next'])

    def test_takeover_invalidates_pending_approval_but_preserves_completed_history(self):
        self.ticket.ai_disabled = 1
        self.action.status = 'Approved'
        action = self.module.ai_history(self.ticket.name)['items'][0]['actions'][0]
        self.assertEqual((action['status'], action['approval']), ('Stopped','Invalidated'))
        self.ticket.ai_disabled = 0; self.ticket.generation = 3
        self.assertEqual(self.module.ai_history(self.ticket.name)['items'][0]['actions'][0]['status'], 'Stopped')
        self.action.status = 'Completed'
        self.assertEqual(self.module.ai_history(self.ticket.name)['items'][0]['actions'][0]['status'], 'Completed')

    def test_malformed_optional_history_never_discloses_internal_text(self):
        self.run.search_plan = 'broken'; self.run.decision = '[]'
        self.delivery.payload = 'broken'
        row = self.module.ai_history(self.ticket.name)['items'][0]
        self.assertIsNone(row['search']); self.assertEqual(row['read_count'], 0); self.assertEqual(row['deliveries'], [])

    def test_realtime_journals_reach_ticket_readers_without_payload_and_after_commit(self):
        from relay_core import realtime
        fake = types.SimpleNamespace(publish_realtime=Mock(), get_all=Mock(return_value=[]),
                                     parse_json=lambda value: json.loads(value) if isinstance(value, str) else value, db=types.SimpleNamespace(get_value=Mock(return_value=None)))
        ticketed = (Record(doctype='Relay Automation Run', ticket=self.ticket.name, input_snapshot='private'),
                    Record(doctype='Relay Flow Action', ticket=self.ticket.name),
                    Record(doctype='Relay Message Action', payload={'ticket': self.ticket.name}),
                    Record(doctype='Relay Message Action', payload='{"delivery_episodes": [["T-1", 1]]}'),
                    Record(doctype='Relay Message', ticket=self.ticket.name))
        with patch.object(realtime, 'frappe', fake), patch('frappe.permissions.get_doctype_roles', return_value=['Relay Communication User']):
            for doc in ticketed:
                fake.publish_realtime.reset_mock()
                realtime.changed(doc)
                fake.publish_realtime.assert_any_call('relay_changed', {'kind':'tickets'}, user='Administrator', after_commit=True)

    def test_chat_sends_and_untracked_automation_do_not_reload_ticket_screens(self):
        from relay_core import realtime
        fake = types.SimpleNamespace(publish_realtime=Mock(), get_all=Mock(return_value=[]),
                                     parse_json=lambda value: json.loads(value) if isinstance(value, str) else value, db=types.SimpleNamespace(get_value=Mock(return_value=None)))
        with patch.object(realtime, 'frappe', fake), patch('frappe.permissions.get_doctype_roles', return_value=['Relay Communication User']):
            for doc in (Record(doctype='Relay Automation Run'), Record(doctype='Relay Flow Action'),
                        Record(doctype='Relay Message Action', payload={'text': 'ok'}, source_message='MSG-1'),
                        Record(doctype='Relay Message Action', payload='broken')):
                realtime.changed(doc)
            fake.publish_realtime.assert_not_called()
            fake.db.get_value.return_value = self.ticket.name
            realtime.changed(Record(doctype='Relay Message Action', payload={'text': 'ok'}, source_message='MSG-1'))
            fake.publish_realtime.assert_called_once_with('relay_changed', {'kind':'tickets'}, user='Administrator', after_commit=True)

def setUpModule():
    """These tests cover AI behavior, so the AI features switch is on."""
    from unittest import addModuleCleanup, mock
    switch = mock.patch('relay_core.ai_features.is_enabled', return_value=True)
    switch.start()
    addModuleCleanup(switch.stop)
