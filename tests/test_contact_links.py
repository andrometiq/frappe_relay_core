"""Contact create, link and primary APIs, and the business type configuration API."""
import hashlib
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from frappe import _dict
from relay_core import business_access as access, business_types, contacts, contact_lifecycle, locks
from test_contact_primary import fake_frappe

from relay_core.identity import phone_number as REAL_PHONE_NUMBER


class ContactApiTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('relay_core.team_access.restricted', return_value=False))  # Teams off
        self.fake = fake_frappe(flags=SimpleNamespace(), parse_json=Mock(side_effect=json.loads))
        self.enterContext(patch.object(contacts, 'frappe', self.fake))
        self.enterContext(patch.object(access, 'frappe', self.fake))
        self.types = self.enterContext(patch.object(access, 'allowed_types', return_value={'Customer', 'Supplier'}))
        self.enterContext(patch.object(contacts, 'allowed_types', self.types))
        self.enterContext(patch.object(contacts, 'require_person'))
        self.enterContext(patch.object(contact_lifecycle, 'frappe', self.fake))
        self.enterContext(patch.object(locks, 'frappe', self.fake))
        self.enterContext(patch.object(contact_lifecycle, 'bindings', return_value=iter(())))
        self.enterContext(patch.object(contacts, 'can_manage_links', return_value=False))
        self.fake.db.get_value.return_value = None
        self.access = self.enterContext(patch.object(contacts, 'require_access'))
        self.conversation = self.enterContext(patch.object(contacts, 'readable_contact'))
        self.records = {}
        self.inserted = []
        self.fake.db.exists.return_value = True

        def get_doc(value, name=None):
            if isinstance(value, dict):
                doc = Mock()
                doc.name = value['doctype'] + '-new'
                doc.get.side_effect = value.get
                doc.insert.side_effect = lambda **kwargs: self.inserted.append((value, kwargs)) or doc
                doc.save.side_effect = lambda **kwargs: self.inserted.append((dict(value, verified=doc.verified), kwargs)) or doc
                return doc
            return self.records.setdefault((value, name), Mock())
        self.fake.get_doc.side_effect = get_doc
        self.channel = self.fake.get_doc('Relay Channel', 'RELAY-CH-0000000001')
        self.channel.channel, self.channel.enabled, self.channel.name = 'WhatsApp', 1, 'RELAY-CH-0000000001'
        self.enterContext(patch('relay_core.identity.bindings', return_value=iter(())))
        self.enterContext(patch('relay_core.identity.phone_number', return_value='919876543210'))
        self.phones = self.enterContext(patch('relay_core.identity.contacts_by_phone', return_value={}))

    def create(self, links=None):
        return contacts.create('Ravi', '98765 43210', 'RELAY-CH-0000000001', links)

    def test_create_makes_contact_relay_contact_and_verified_endpoint(self):
        result = self.create([{'doctype': 'Customer', 'name': 'C1'}])
        self.access.assert_called_once_with(manage=True)
        self.assertEqual(result, {'contact': 'Contact-new', 'relay_contact': 'Relay Contact-new',
                                  'endpoint': 'Relay Contact Endpoint-new'})
        person, relay, endpoint = (row[0] for row in self.inserted)
        self.assertEqual(person['phone_nos'], [{'phone': '+919876543210', 'is_primary_mobile_no': 1}])
        self.assertEqual(person['links'], [{'link_doctype': 'Customer', 'link_name': 'C1'}])
        self.assertEqual(self.inserted[0][1], {'ignore_permissions': False}, 'Contact creation keeps Frappe permission checks')
        self.assertEqual((relay['contact'], relay['display_name']), ('Contact-new', 'Ravi'))
        self.assertEqual((endpoint['endpoint'], endpoint['verified']), ('919876543210', 1))
        self.records[('Customer', 'C1')].check_permission.assert_not_called()
        self.assertFalse(self.fake.flags.relay_contact_sync)

    def test_create_denies_users_unreadable_records_and_known_numbers(self):
        self.access.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            self.create()
        self.access.side_effect = None
        self.types.return_value = {'Supplier'}
        with self.assertRaises(PermissionError):
            self.create([{'doctype': 'Customer', 'name': 'private'}])
        with patch('relay_core.identity.bindings', return_value=iter([_dict(name='existing')])), self.assertRaises(KeyError):
            self.create()
        self.fake.db.exists.return_value = False
        with self.assertRaises(PermissionError):
            self.create([{'doctype': 'ToDo', 'name': 'T1'}])
        self.assertEqual(self.inserted, [])

    def test_create_for_a_number_of_one_contact_returns_that_contact(self):
        self.phones.return_value = {'919876543210': ['Asha']}
        self.fake.db.get_value.side_effect = lambda doctype, name, field: 'Asha Kumar' if (doctype, name) == ('Contact', 'Asha') else None
        self.assertEqual(self.create([{'doctype': 'Customer', 'name': 'C1'}]), {'existing': 'Asha', 'display_name': 'Asha Kumar'})
        self.phones.assert_called_once_with('919876543210')
        self.assertEqual(self.inserted, [])

    def test_create_for_a_number_of_several_contacts_creates_as_before(self):
        self.phones.return_value = {'919876543210': ['Asha', 'Asha copy']}
        self.assertEqual(self.create()['contact'], 'Contact-new')
        self.assertEqual([row[0]['doctype'] for row in self.inserted], ['Contact', 'Relay Contact', 'Relay Contact Endpoint'])

    def test_create_refused_by_a_contact_rule_returns_the_named_contact(self):
        error = ValueError('Already exists on Asha. Edit that contact and add the link.')
        error.existing_contact = 'Asha'
        with patch.object(contacts, 'new_person', side_effect=error):
            self.assertEqual(self.create(), {'existing': 'Asha', 'display_name': 'Asha'})
        self.fake.db.rollback.assert_called_once_with(save_point='relay_new_person')
        self.fake.clear_last_message.assert_called_once()
        self.assertEqual(self.inserted, [])
        with patch.object(contacts, 'new_person', side_effect=ValueError('Other rule')), self.assertRaisesRegex(ValueError, 'Other rule'):
            self.create()

    def test_create_reads_a_short_foreign_number_as_international(self):
        self.enterContext(patch('relay_core.identity.phone_number', REAL_PHONE_NUMBER))
        self.enterContext(patch('relay_core.identity.default_region', return_value='IN'))
        self.phones.side_effect = lambda number: {'916591234567': ['Indian']} if number == '916591234567' else {}
        self.assertEqual(contacts.create('Tan', '+6591234567', 'RELAY-CH-0000000001')['contact'], 'Contact-new')
        self.phones.assert_called_once_with('6591234567')
        self.assertEqual(self.inserted[0][0]['phone_nos'], [{'phone': '+6591234567', 'is_primary_mobile_no': 1}])
        identity_lock = 'relay-lock:relay-identity:' + hashlib.sha256(b'6591234567').hexdigest()
        self.assertIn(identity_lock, [call.args[0] for call in self.fake.cache.make_key.call_args_list])

    def test_inserted_or_existing_locks_each_identity_and_reuses_its_one_contact(self):
        self.phones.return_value = {'919876543210': ['Asha']}
        self.fake.get_all.side_effect = lambda doctype, filters, pluck: []
        insert = Mock()
        self.assertEqual(contacts.inserted_or_existing(insert, '+919876543210', ' Asha@Example.invalid ', None), (None, 'Asha'))
        insert.assert_not_called()
        keys = [call.args[0] for call in self.fake.cache.make_key.call_args_list]
        self.assertEqual(keys, ['relay-lock:relay-identity:' + hashlib.sha256(value.encode()).hexdigest()
                                for value in sorted(['919876543210', 'asha@example.invalid'])])

    def test_existing_owner_reads_phones_and_emails(self):
        self.assertIsNone(contacts.existing_owner('+919876543210'))
        self.phones.return_value = {'919876543210': ['Asha'], '919000000000': ['Other']}
        self.assertEqual(contacts.existing_owner('+919876543210'), 'Asha')
        self.phones.return_value = {'919876543210': ['Asha', 'Ravi']}
        self.assertIs(contacts.existing_owner('+919876543210'), contacts.MULTIPLE)
        rows = {'Contact Email': ['Asha'], 'Contact': ['Asha']}
        self.fake.get_all.side_effect = lambda doctype, filters, pluck: rows[doctype] if filters['email_id'] == 'asha@example.invalid' else []
        self.assertEqual(contacts.existing_owner(' Asha@Example.invalid '), 'Asha')
        rows['Contact'] = ['Ravi']
        self.assertIs(contacts.existing_owner('asha@example.invalid'), contacts.MULTIPLE)
        self.assertIsNone(contacts.existing_owner('other@example.invalid'))

    def test_set_links_replaces_readable_links_and_keeps_the_rest(self):
        person = self.fake.get_doc('Contact', 'P1')
        person.name = 'P1'
        person.links = [_dict(link_doctype='Customer', link_name='old'), _dict(link_doctype='Lead', link_name='private'),
                        _dict(link_doctype='Address', link_name='A1')]
        self.fake.get_all.return_value = ['Customer', 'Supplier']
        self.fake.get_doc('Customer', 'private').has_permission.return_value = False
        with patch.object(contacts, 'summary', return_value='summary'):
            self.assertEqual(contacts.set_links('P1', '[{"doctype": "Supplier", "name": "S1"}]'), 'summary')
        person.check_permission.assert_called_once_with('write')
        self.fake.parse_json.assert_called_once()
        rows = person.set.call_args.args[1]
        self.assertEqual({(row['link_doctype'], row['link_name']) for row in rows},
                         {('Lead', 'private'), ('Address', 'A1'), ('Supplier', 'S1')})
        person.save.assert_called_once_with()

    def test_set_links_denies_without_contact_write_or_record_read(self):
        person = self.fake.get_doc('Contact', 'P1')
        person.check_permission.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            contacts.set_links('P1', [{'doctype': 'Supplier', 'name': 'S1'}])
        person.check_permission.side_effect = None
        self.types.return_value = {'Customer'}
        with self.assertRaises(PermissionError):
            contacts.set_links('P1', [{'doctype': 'Supplier', 'name': 'S1'}])
        person.save.assert_not_called()

    def test_set_primary_marks_only_a_linked_readable_record(self):
        self.fake.db.get_value.return_value = 'RELAY-CON-0000000001'
        relay = self.fake.get_doc('Relay Contact', 'RELAY-CON-0000000001')
        with patch.object(contacts, 'summary', return_value='summary'), \
                patch.object(access, 'candidates', return_value=[('Customer', 'C1'), ('Supplier', 'S1')]), \
                patch('relay_core.relay_chats.merge') as merge:
            self.assertEqual(contacts.set_primary('P1', 'Supplier', 'S1'), 'summary')
            self.assertEqual((relay.primary_doctype, relay.primary_name), ('Supplier', 'S1'))
            relay.save.assert_called_once_with(ignore_permissions=True)
            merge.assert_called_once_with('RELAY-CON-0000000001', ('Supplier', 'S1'))
            with self.assertRaises(ValueError):
                contacts.set_primary('P1', 'Customer', 'C2')
            self.types.return_value = {'Supplier'}
            with self.assertRaises(PermissionError):
                contacts.set_primary('P1', 'Customer', 'C1')
            contacts.set_primary('P1')
            self.assertEqual((relay.primary_doctype, relay.primary_name), (None, None))
            merge.assert_called_once()

    def test_set_primary_denies_without_contact_write(self):
        self.fake.get_doc('Contact', 'P1').check_permission.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            contacts.set_primary('P1', 'Customer', 'C1')
        self.fake.get_doc('Relay Contact', 'RELAY-CON-0000000001').save.assert_not_called()


    def test_set_primary_denies_users_outside_the_conversation(self):
        self.fake.db.get_value.return_value = 'RELAY-CON-0000000001'
        self.conversation.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            contacts.set_primary('P1', 'Customer', 'C1')
        self.conversation.assert_called_once_with('RELAY-CON-0000000001')
        self.fake.get_doc('Relay Contact', 'RELAY-CON-0000000001').save.assert_not_called()


class BusinessTypeApiTests(unittest.TestCase):
    def setUp(self):
        self.fake = fake_frappe()
        self.fake._dict = _dict
        self.enterContext(patch.object(business_types, 'frappe', self.fake))
        self.enterContext(patch.object(access, 'allowed_types', return_value={'Customer'}))
        self.fake.get_doc.return_value.get.return_value = []
        self.groups = self.enterContext(patch('relay_core.business_groups.configuration', return_value=[]))
        self.access = self.enterContext(patch.object(business_types, 'require_access'))
        self.enterContext(patch.object(business_types, 'can_manage', lambda: bool({'System Manager', 'Relay Communication Manager'} & set(self.fake.get_roles()))))

    def test_list_shows_readable_types_and_disabled_only_to_system_managers(self):
        self.fake.get_all.return_value = [_dict(business_doctype='Customer'), _dict(business_doctype='Supplier')]
        self.fake.has_permission.side_effect = lambda doctype, ptype: doctype == 'Customer'
        self.fake.get_roles.return_value = ['Relay Communication User']
        self.assertEqual(business_types.list_types(), [_dict(business_doctype='Customer', grouping_field='', grouping_fields=[])])
        self.assertEqual(self.fake.get_all.call_args.kwargs['filters'], {'enabled': 1})
        self.fake.get_roles.return_value = ['System Manager']
        business_types.list_types()
        self.assertEqual(self.fake.get_all.call_args.kwargs['filters'], {})

    def test_save_is_system_manager_only_and_needs_a_readable_doctype(self):
        self.access.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            business_types.save('Customer')
        self.access.assert_called_with(manage=True)
        self.access.side_effect = None
        self.fake.get_meta.return_value = _dict(istable=0, issingle=0)
        self.fake.has_permission.return_value = False
        business_types.save('Customer')
        self.fake.get_meta.return_value = _dict(istable=1, issingle=0)
        with self.assertRaises(ValueError):
            business_types.save('Sales Invoice Item')
        self.fake.new_doc.return_value.save.assert_not_called()

    def test_save_creates_or_updates_one_type(self):
        self.fake.get_meta.return_value = _dict(istable=0, issingle=0)
        self.fake.has_permission.return_value = True
        self.fake.db.exists.side_effect = lambda doctype, name: doctype == 'DocType'
        doc = self.fake.new_doc.return_value
        doc.get.side_effect = lambda field: [] if field == 'users' else getattr(doc, field)
        result = business_types.save('Customer', '0', ' Customers ', 'customer_group')
        self.assertEqual((doc.business_doctype, doc.enabled, doc.label, doc.grouping_field),
                         ('Customer', 0, 'Customers', ''))
        doc.set.assert_called_once_with('grouping_fields', [{'fieldname': 'customer_group', 'priority': 1}])
        doc.save.assert_called_once_with()
        self.assertEqual(result['business_doctype'], 'Customer')
        with self.assertRaises(ValueError):
            business_types.save('Customer', 'yes')


if __name__ == '__main__':
    unittest.main()
