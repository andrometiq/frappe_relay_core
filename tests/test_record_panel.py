"""Standardized app-extensible business record side panel hook (`relay_record_panel`)."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import frappe
from frappe import _dict
from relay_core import business_inbox, record_panel


class RecordPanelTests(unittest.TestCase):
    def setUp(self):
        self.fake = Mock()
        self.fake.has_permission.return_value = True
        self.fake.get_hooks.return_value = []
        self.enterContext(patch.object(record_panel, 'frappe', self.fake))

    def test_denies_without_read_permission_before_calling_any_hook(self):
        self.fake.has_permission.return_value = False
        self.fake.get_hooks.return_value = ['acme.panel.get_record_panel']
        result = record_panel.get_record_panel('Customer', 'CUST-0001')
        self.assertEqual(result, {'kpis': [], 'cards': [], 'actions': []})
        self.fake.has_permission.assert_called_once_with('Customer', 'read', 'CUST-0001')
        self.fake.get_attr.assert_not_called()

    def test_merges_and_normalizes_multiple_hooks_and_isolates_failures(self):
        def good_hook(doctype, name):
            return {
                'kpis': [
                    {'label': 'Outstanding', 'value': '₹ 42,000', 'tone': 'WARNING'},
                    {'label': 'Orders', 'value': 12, 'tone': 'unknown-tone'},
                    {'label': '', 'value': 'ignored'},
                    'bad-item',
                ],
                'cards': [
                    {
                        'title': 'Recent Orders',
                        'items': [
                            {'label': 'SO-001', 'value': 'Delivered'},
                            {'label': '', 'value': 'drop'},
                        ],
                    },
                    {'title': ''},
                ],
                'actions': [
                    {'id': 'send-ledger', 'label': 'Send Ledger', 'method': 'relay_yrp.panel.send_ledger',
                     'style': 'primary', 'confirm': 'Send ledger PDF?'},
                    {'id': 'bad-method', 'label': 'Evil', 'method': 'javascript:alert(1)'},
                ],
            }

        def broken_hook(doctype, name):
            raise RuntimeError('downstream timeout')

        def second_hook(doctype, name):
            return {
                'kpis': [{'label': 'Tier', 'value': 'Gold', 'tone': 'positive'}],
                'actions': [
                    {'id': 'send-ledger', 'label': 'Duplicate ignored', 'method': 'other.app.dup'},
                    {'id': 'sync', 'label': 'Sync', 'method': 'relay_sihma.panel.sync', 'confirm': True},
                ],
            }

        hooks = {'app_a.panel': good_hook, 'app_b.broken': broken_hook, 'app_c.panel': second_hook}
        self.fake.get_hooks.return_value = list(hooks)
        self.fake.get_attr.side_effect = hooks.get

        result = record_panel.get_record_panel('Customer', 'CUST-0001')
        self.assertEqual(result['kpis'], [
            {'label': 'Outstanding', 'value': '₹ 42,000', 'tone': 'warning'},
            {'label': 'Orders', 'value': '12', 'tone': 'neutral'},
            {'label': 'Tier', 'value': 'Gold', 'tone': 'positive'},
        ])
        self.assertEqual(result['cards'], [
            {'title': 'Recent Orders', 'items': [{'label': 'SO-001', 'value': 'Delivered'}]},
        ])
        self.assertEqual(result['actions'], [
            {'id': 'send-ledger', 'label': 'Send Ledger', 'method': 'relay_yrp.panel.send_ledger',
             'style': 'primary', 'confirm': 'Send ledger PDF?'},
            {'id': 'sync', 'label': 'Sync', 'method': 'relay_sihma.panel.sync', 'style': 'default', 'confirm': True},
        ])
        self.fake.log_error.assert_called_once()
        self.assertIn('app_b.broken', self.fake.log_error.call_args.kwargs['message'])

    def test_supports_doctype_keyed_dict_hooks(self):
        called = []
        self.fake.get_hooks.return_value = {'*': 'app.all_panel', 'Customer': 'app.customer_panel', 'Supplier': 'app.supplier_panel'}
        self.fake.get_attr.side_effect = lambda path: (lambda dt, name: called.append((path, dt, name)) or {'kpis': [{'label': path, 'value': 'ok'}]})
        result = record_panel.get_record_panel('Customer', 'CUST-1')
        self.assertEqual(called, [('app.all_panel', 'Customer', 'CUST-1'), ('app.customer_panel', 'Customer', 'CUST-1')])
        self.assertEqual([k['label'] for k in result['kpis']], ['app.all_panel', 'app.customer_panel'])

    def test_business_inbox_context_and_record_panel_endpoint_gate_access(self):
        panel_data = {'kpis': [{'label': 'Due', 'value': '0', 'tone': 'positive'}], 'cards': [], 'actions': []}
        doc = _dict(name='CUST-1', customer_name='Acme', territory='India')
        with patch.object(business_inbox, 'check_type') as check_type, \
                patch.object(business_inbox, 'business_record', return_value=doc) as biz_rec, \
                patch.object(business_inbox, 'require_business_access') as biz_access, \
                patch.object(business_inbox, '_linked_contacts', return_value=[]), \
                patch('relay_core.business_groups.title_field', return_value='customer_name'), \
                patch('relay_core.business_groups.configuration', return_value=['territory']), \
                patch('relay_core.business_types.profile', return_value=[]), \
                patch('relay_core.business_types.type_label', return_value='Customer'), \
                patch.object(record_panel, 'get_record_panel', return_value=panel_data) as dispatch:
            ctx = business_inbox.context('Customer', 'CUST-1')
            self.assertEqual(ctx['panel'], panel_data)
            res = business_inbox.record_panel('Customer', 'CUST-1')
            self.assertEqual(res, panel_data)
        self.assertEqual(check_type.call_count, 2)
        self.assertEqual(biz_rec.call_count, 1)
        self.assertEqual(biz_access.call_count, 1)
        self.assertEqual(dispatch.call_count, 2)

        with patch.object(business_inbox, 'check_type'), \
                patch.object(business_inbox, 'require_business_access', side_effect=frappe.PermissionError('denied')), \
                patch.object(record_panel, 'get_record_panel') as dispatch:
            with self.assertRaises(frappe.PermissionError):
                business_inbox.record_panel('Customer', 'CUST-1')
            dispatch.assert_not_called()


if __name__ == '__main__':
    unittest.main()
