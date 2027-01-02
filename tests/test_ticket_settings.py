"""Ticket settings: Open and Closed status types, manager-only writes, in-use protection and the patch. No site data is touched."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

import relay_core.business_access  # noqa: F401  Loads with the real frappe, before the tests replace it.


class Doc(types.SimpleNamespace):
    def get(self, key):
        return getattr(self, key, None)

    def get_doc_before_save(self):
        return self.before


def load(name, path, frappe):
    spec = importlib.util.spec_from_file_location(name, Path(path))
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {'frappe': frappe}):
        spec.loader.exec_module(module)
    return module


class TicketSettingsTests(unittest.TestCase):
    def setUp(self):
        def throw(message, exception=ValueError):
            raise exception(message)
        self.statuses = {'Open': 'Open', 'Started': 'Open', 'Done': 'Closed'}
        self.f = types.SimpleNamespace(throw=throw, PermissionError=PermissionError, whitelist=lambda **kw: lambda fn: fn,
            db=types.SimpleNamespace(get_value=Mock(side_effect=lambda doctype, name, field: self.statuses.get(name)),
                                     count=Mock(return_value=0), exists=Mock(return_value=False)),
            get_all=Mock(return_value=['Open']), has_permission=Mock(return_value=False), get_doc=Mock())
        self.module = load('tested_ticket_settings', 'relay_core/ticket_settings.py', self.f)

    def test_seeding_creates_only_the_missing_status_types(self):
        self.f.db.exists = Mock(side_effect=lambda doctype, filters: filters == {'state': 'Open'})
        self.module.seed_defaults()
        inserted = [call.args[0] for call in self.f.get_doc.call_args_list]
        self.assertEqual([(row['label'], row['state']) for row in inserted], [('Closed', 'Closed')])

    def test_seeding_creates_no_ticket_types(self):
        self.module.seed_defaults()
        self.assertEqual({call.args[0]['doctype'] for call in self.f.get_doc.call_args_list}, {'Relay Ticket Status'})

    def test_everyone_takes_tickets_until_a_manager_switches_it_off(self):
        self.f.db.get_single_value = Mock(return_value=None)
        self.assertTrue(self.module.agents_take())
        self.f.db.get_single_value.return_value = 1
        self.assertFalse(self.module.agents_take())
        self.f.db.set_single_value = Mock()
        with self.assertRaises(PermissionError):
            self.module.save_agents_take(1)
        self.f.has_permission.return_value = True
        self.module.read = Mock()
        with self.assertRaises(ValueError):
            self.module.save_agents_take('maybe')
        self.f.db.set_single_value.assert_not_called()
        for allowed, stored in ((0, 1), ('1', 0)):
            self.module.save_agents_take(allowed)
            self.f.db.set_single_value.assert_called_with('Relay Settings', 'ticket_owner_by_managers', stored)

    def test_reopening_is_off_until_chosen_starts_at_three_days_on_a_new_site_and_only_a_manager_changes_it(self):
        self.f.db.get_single_value = Mock(return_value=None)
        self.assertEqual(self.module.reopen_days(), 0)
        self.f.db.set_single_value = Mock()
        self.module.install_defaults()
        self.f.db.set_single_value.assert_called_once_with('Relay Settings', 'ticket_reopen_days', '3')
        self.f.db.get_single_value.return_value = '0'
        self.assertEqual(self.module.reopen_days(), 0)
        self.f.db.set_single_value = Mock()
        with self.assertRaises(PermissionError):
            self.module.save_reopen_days(7)
        self.f.has_permission.return_value = True
        self.module.read = Mock()
        with self.assertRaises(ValueError):
            self.module.save_reopen_days('5')
        self.f.db.set_single_value.assert_not_called()
        self.module.save_reopen_days(7)
        self.f.db.set_single_value.assert_called_once_with('Relay Settings', 'ticket_reopen_days', '7')

    def test_an_unknown_ticket_type_fails_with_the_valid_names(self):
        self.f.get_all = Mock(return_value=['Order Request', 'General'])
        self.assertEqual(self.module.check_type('General'), 'General')
        with self.assertRaisesRegex(ValueError, 'Unknown ticket type "Refund". Use one of: Order Request, General'):
            self.module.check_type('Refund')

    def test_a_ticket_without_status_starts_in_the_first_open_status(self):
        doc = Doc(ticket_status=None)
        self.module.apply(doc)
        self.assertEqual(doc.ticket_status, 'Open')
        self.assertEqual(self.f.get_all.call_args.kwargs['filters'], {'state': 'Open'})
        doc = Doc(ticket_status='Done')
        self.module.apply(doc)
        self.assertEqual(doc.ticket_status, 'Done')

    def test_a_missing_status_type_is_reported(self):
        self.f.get_all.return_value = []
        with self.assertRaisesRegex(ValueError, 'type Closed'):
            self.module.status_of('Closed')

    def test_a_ticket_is_closed_by_the_type_of_its_status(self):
        self.assertTrue(self.module.is_closed(Doc(ticket_status='Done')))
        self.assertFalse(self.module.is_closed(Doc(ticket_status='Started')))

    def test_an_ai_chooses_from_the_types_with_a_description_or_from_all_when_none_has_one(self):
        rows = [types.SimpleNamespace(name='Order Request', description=None, fallback=0), types.SimpleNamespace(name='Order', description='A new order', fallback=0)]
        self.f.get_all = Mock(return_value=rows)
        self.assertEqual(self.module.types_for_ai(), [{'name': 'Order', 'description': 'A new order', 'fallback': False}])
        self.f.get_all.return_value = rows[:1]
        self.assertEqual([row['name'] for row in self.module.types_for_ai()], ['Order Request'])

    def test_staff_add_a_tag_but_only_a_manager_changes_one(self):
        self.f.has_permission = Mock(side_effect=lambda doctype, ptype='read': ptype == 'create')
        self.f.get_roles = lambda: ['Relay Communication User']
        self.f.utils = types.SimpleNamespace(cint=int)
        tag = self.f.new_doc = Mock(return_value=types.SimpleNamespace(save=Mock()))
        self.module.read = Mock()
        self.module.save('tag', ' New   shop ', colour='green')
        self.assertEqual((tag.return_value.label, tag.return_value.colour), ('New shop', 'green'))
        for call in (lambda: self.module.save('tag', 'Other', name='New shop'), lambda: self.module.remove('tag', 'New shop'),
                     lambda: self.module.save('type', 'Other')):
            with self.assertRaises(PermissionError):
                call()
        with self.assertRaises(ValueError):
            self.module.save('tag', 'x' * 41)
        self.f.get_roles = lambda: ['Relay Communication User', 'Relay AI Agent']
        self.assertFalse(self.module.can_create_tags())

    def test_a_tag_in_use_is_switched_off_not_deleted(self):
        self.f.db.exists = Mock(return_value=True)
        with self.assertRaisesRegex(ValueError, 'Switch it off'):
            self.module.block_used_setting(types.SimpleNamespace(doctype='Relay Ticket Tag', name='Urgent'))
        self.f.db.exists.assert_called_with('Relay Ticket Tag Link', {'tag': 'Urgent'})

    def test_only_one_type_is_for_everything_else(self):
        self.f.db.set_value = Mock()
        self.module.keep_one_fallback(Doc(name='Other', fallback=1))
        self.f.db.set_value.assert_called_once_with('Relay Ticket Type', {'fallback': 1, 'name': ['!=', 'Other']}, 'fallback', 0)
        self.module.keep_one_fallback(Doc(name='Order', fallback=0))
        self.f.db.set_value.assert_called_once()

    def test_writes_are_for_managers_only(self):
        for call in (lambda: self.module.save('status', 'Waiting', state='Open'), lambda: self.module.reorder('type', ['General']),
                     lambda: self.module.remove('type', 'General')):
            with self.assertRaises(PermissionError):
                call()
        with self.assertRaises(ValueError):
            self.module.save('category', 'x')
        self.f.get_doc.assert_not_called()
        self.f.has_permission.assert_any_call('Relay Ticket Status', 'write')

    def test_a_value_in_use_cannot_be_deleted(self):
        self.f.db.exists = Mock(return_value=True)
        with self.assertRaises(ValueError):
            self.module.block_used_setting(types.SimpleNamespace(doctype='Relay Ticket Type', name='Billing'))
        self.f.db.exists.assert_called_with('Relay Ticket', {'ticket_type': 'Billing'})

    def test_the_last_status_of_a_type_cannot_be_deleted(self):
        status = types.SimpleNamespace(doctype='Relay Ticket Status', name='Done', state='Closed')
        with self.assertRaisesRegex(ValueError, 'type Closed'):
            self.module.block_used_setting(status)
        self.f.db.count.assert_called_with('Relay Ticket Status', {'state': 'Closed', 'name': ['!=', 'Done']})
        self.f.db.count.return_value = 1
        self.module.block_used_setting(status)

    def test_the_type_of_a_status_that_tickets_use_cannot_change(self):
        self.f.db.count = Mock(return_value=3)
        doc = Doc(doctype='Relay Ticket Status', name='Waiting', state='Closed', before=types.SimpleNamespace(state='Open'))
        with self.assertRaisesRegex(ValueError, '3 tickets use this status. Create a new status instead.'):
            self.module.validate_status(doc)
        self.f.db.count.assert_any_call('Relay Ticket', {'ticket_status': 'Waiting'})
        self.f.db.count.side_effect = lambda doctype, filters: 0 if doctype == 'Relay Ticket' else 1
        self.module.validate_status(doc)


class StatusTypePatchTests(unittest.TestCase):
    def test_patch_maps_old_states_and_fills_empty_statuses(self):
        updates = []
        frappe = types.SimpleNamespace(
            whitelist=lambda **kw: lambda fn: fn,
            db=types.SimpleNamespace(sql=lambda query, values: updates.append(values), exists=Mock(return_value=True),
                                     has_column=Mock(return_value=True)),
            get_all=Mock(side_effect=lambda doctype, filters, **kw: [filters['state']]), get_doc=Mock())
        settings = load('tested_settings_for_patch', 'relay_core/ticket_settings.py', frappe)
        package = types.ModuleType('relay_core')
        package.ticket_settings = settings
        with patch.dict(sys.modules, {'frappe': frappe, 'relay_core': package}):
            spec = importlib.util.spec_from_file_location('tested_patch', Path('relay_core/patches/v1_0/use_open_and_closed_ticket_statuses.py'))
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module.execute()
        self.assertEqual(updates, [('Open', 'In progress'), ('Closed', 'Resolved'),
            ('Open', 'Open'), ('Open', 'In progress'), ('Closed', 'Resolved'), ('Closed', 'Closed')])
        frappe.get_doc.assert_not_called()
