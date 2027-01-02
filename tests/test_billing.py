"""WhatsApp billing: Meta pricing parsing, idempotent month rows, billed rates, totals and access."""
import json
import unittest
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

import frappe
from frappe import _dict
from relay_core import billing, hub_channels
from channel_fakes import FakeSite
from relay_core.hub import HubError
from relay_core.relay_core.doctype.relay_settings.relay_settings import RelaySettings


def thrown(message, exc=frappe.ValidationError, *args, **kwargs):
    raise exc(message)


def utc(*parts):
    return int(datetime(*parts, tzinfo=timezone.utc).timestamp())



# DocPerm rights this module relies on, per role.
RIGHTS = {'Relay Communication Manager': {('Relay WhatsApp Billing Month', 'read'), ('Relay Team', 'write')},
          'System Manager': {('Relay WhatsApp Billing Month', 'read'), ('Relay Team', 'write'), ('Relay Settings', 'write')}}

class Store:
    """Billing month rows keyed by name, standing in for the database."""
    def __init__(self):
        self.rows, self.inserts, self.updates = {}, 0, 0

    def exists(self, doctype, name):
        return name in self.rows

    def insert(self, values):
        self.inserts += 1
        self.rows[values['record_key']] = dict(values)

    def set_value(self, doctype, name, fields):
        self.updates += 1
        self.rows[name].update(fields)


LEGACY = _dict(name='CH-WA', channel='WhatsApp', account='acct-1', hub_channel='acct-1', label='Shop', address='+91 98400 00001',
               waba_id='111')
SUPPORT = _dict(LEGACY, name='CH-SUPPORT', hub_channel='wa-2', label='Support', address='+91 98400 00002')
EXPORT = _dict(LEGACY, name='CH-EXPORT', hub_channel='wa-3', label='Export', address='+91 98400 00003', waba_id='222')


class BillingTests(unittest.TestCase):
    def get_all(self, doctype, **kwargs):
        if doctype != 'Relay Channel':
            return []
        names = (kwargs.get('filters') or {}).get('name')
        return [row for row in self.channels if not names or row.name in names[1]]

    def setUp(self):
        self.zone = 'Asia/Kolkata'
        self.roles = ['Relay Communication Manager']
        self.store = Store()
        self.sql = Mock(return_value=[])
        self.frappe = Mock()
        self.frappe.throw.side_effect = thrown
        self.frappe.PermissionError, self.frappe.ValidationError = frappe.PermissionError, frappe.ValidationError
        self.frappe.DuplicateEntryError = frappe.DuplicateEntryError
        self.frappe.utils = SimpleNamespace(get_system_timezone=lambda: self.zone,
                                            getdate=lambda value=None: frappe.utils.getdate(value or '2026-01-03'),
                                            now_datetime=lambda: 'now')
        self.frappe.db = SimpleNamespace(exists=self.store.exists, set_value=self.store.set_value, sql=self.sql,
                                         commit=Mock(), rollback=Mock())
        self.frappe.flags = SimpleNamespace()
        self.channels = [LEGACY]
        self.frappe.get_all.side_effect = self.get_all
        patcher = patch.object(billing, 'frappe', self.frappe)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name, value in (('get_roles', lambda user=None: self.roles), ('throw', thrown),
                            ('has_permission', lambda doctype, ptype='read', *args, **kwargs:
                                any((doctype, ptype) in RIGHTS.get(role, ()) for role in self.roles)),
                            ('session', SimpleNamespace(user='manager@example.com'))):
            patcher = patch.object(frappe, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        insert = patch.object(billing, 'insert', side_effect=self.store.insert)
        insert.start()
        self.addCleanup(insert.stop)
        account = patch.object(billing, 'connection_value', return_value='acct-1')
        account.start()
        self.addCleanup(account.stop)

    def point(self, category='MARKETING', pricing_type='REGULAR', volume=10, cost=2.5, start=None, end=None):
        return {'start': start or utc(2026, 1, 31, 18, 30), 'end': end or utc(2026, 2, 28, 18, 30),
                'volume': volume, 'cost': cost, 'pricing_category': category, 'pricing_type': pricing_type, 'country': 'IN'}

    def hub(self, points):
        hub = Mock()
        hub.execute.return_value = {'data_points': points}
        return patch('relay_core.whatsapp.checked_client', return_value=(hub, {})), hub

    def test_margin_defaults_to_30_until_a_value_is_saved(self):
        self.assertEqual(billing.margin_percent(), 30.0)
        self.sql.return_value = [('0',)]
        self.assertEqual(billing.margin_percent(), 0.0)
        self.sql.return_value = [('12.5',)]
        self.assertEqual(billing.margin_percent(), 12.5)
        with open(billing.__file__.replace('billing.py', 'relay_core/doctype/relay_settings/relay_settings.json')) as file:
            fields = {field['fieldname']: field for field in json.load(file)['fields']}
        self.assertEqual(fields['whatsapp_margin_percent']['default'], '30')

    def test_only_system_manager_can_save_the_margin(self):
        settings = SimpleNamespace(hub_url='', hub_account='', transcription_provider='', whatsapp_margin_percent=40,
                                   get=lambda field: None, get_doc_before_save=lambda: None)
        with self.assertRaises(frappe.PermissionError):
            RelaySettings.validate(settings)
        self.roles = ['System Manager']
        RelaySettings.validate(settings)
        settings.whatsapp_margin_percent = 5000
        with self.assertRaisesRegex(frappe.ValidationError, 'between 0 and 1000'):
            RelaySettings.validate(settings)

    def test_allowed_ai_auth_types_must_be_provider_auth_types(self):
        self.roles = ['System Manager']
        auth_type = SimpleNamespace(options='API Key\nChatGPT Login\nSetup Token')
        values = {'allowed_ai_auth_types': 'ChatGPT Login\nAPI Key'}
        settings = SimpleNamespace(hub_url='', hub_account='', transcription_provider='', whatsapp_margin_percent=30,
                                   get=values.get, get_doc_before_save=lambda: None)
        with patch.object(frappe, 'get_meta', return_value=SimpleNamespace(get_field=lambda name: auth_type)):
            RelaySettings.validate(settings)
            values['allowed_ai_auth_types'] = 'ChatGPT Login\nFree credit'
            with self.assertRaisesRegex(frappe.ValidationError, 'auth types'):
                RelaySettings.validate(settings)
        with open(billing.__file__.replace('billing.py', 'relay_core/doctype/relay_settings/relay_settings.json')) as file:
            fields = {field['fieldname']: field for field in json.load(file)['fields']}
        self.assertEqual(fields['allowed_ai_auth_types']['default'], 'ChatGPT Login\nAPI Key')

    def test_only_system_managers_read_and_save_the_margin(self):
        settings = Mock(whatsapp_margin_percent=30)
        self.frappe.get_single.return_value = settings
        with self.assertRaises(frappe.PermissionError):
            billing.get_margin()
        with self.assertRaises(frappe.PermissionError):
            billing.save_margin('25')
        settings.save.assert_not_called()
        self.roles = ['System Manager']
        self.assertEqual(billing.get_margin(), {'margin_percent': 30.0})
        self.sql.return_value = [('25',)]
        self.assertEqual(billing.save_margin('25'), {'margin_percent': 25.0})
        self.assertEqual(settings.whatsapp_margin_percent, 25.0)
        settings.save.assert_called_once()
        with self.assertRaisesRegex(frappe.ValidationError, 'must be a number'):
            billing.save_margin('ten')
        self.roles = ['Relay Communication User']
        with self.assertRaises(frappe.PermissionError):
            billing.get_margin()

    def test_category_rates_accept_set_rates_and_keep_blank_ones_unset(self):
        self.assertEqual(billing.clean_rates(None), {})
        self.assertEqual(billing.clean_rates('{"MARKETING": "0.8631", "UTILITY": 0, "SERVICE": ""}'),
                         {'MARKETING': 0.8631, 'UTILITY': 0.0})
        self.assertEqual(billing.clean_rates({'AUTHENTICATION': 0.115, 'SERVICE': None}), {'AUTHENTICATION': 0.115})
        for rates, message in (({'MARKETING': -1}, 'between 0 and 100'), ({'MARKETING': 101}, 'between 0 and 100'),
                               ({'MARKETING': 'NaN'}, 'between 0 and 100'), ({'MARKETING': '0.12345'}, 'at most 4 decimals'),
                               ({'MARKETING': 'ten'}, 'must be a number'), ({'MARKETING': True}, 'must be a number'),
                               ({'PROMO': 1}, 'Unknown rate category: PROMO'), ('[1]', 'map a category'), ('{', 'must be JSON')):
            with self.subTest(rates=rates), self.assertRaisesRegex(frappe.ValidationError, message):
                billing.clean_rates(rates)

    def test_relay_settings_reject_bad_category_rates(self):
        self.roles = ['System Manager']
        values = {'whatsapp_category_rates': '{"MARKETING": 0.86}'}
        settings = SimpleNamespace(hub_url='', hub_account='', transcription_provider='', whatsapp_margin_percent=30,
                                   get=values.get, get_doc_before_save=lambda: None)
        RelaySettings.validate(settings)
        values['whatsapp_category_rates'] = '{"MARKETING": -0.5}'
        with self.assertRaisesRegex(frappe.ValidationError, 'between 0 and 100'):
            RelaySettings.validate(settings)

    def test_only_system_managers_read_and_save_category_rates(self):
        settings = Mock(whatsapp_category_rates=None)
        self.frappe.get_single.return_value = settings
        with self.assertRaises(frappe.PermissionError):
            billing.get_category_rates()
        with self.assertRaises(frappe.PermissionError):
            billing.save_category_rates({'MARKETING': 0.86})
        settings.save.assert_not_called()
        self.roles = ['System Manager']
        self.assertEqual(billing.get_category_rates(), {'categories': ['MARKETING', 'UTILITY', 'AUTHENTICATION', 'SERVICE'], 'rates': {}})
        self.sql.return_value = [('{"MARKETING": 0.86}',)]
        self.assertEqual(billing.save_category_rates('{"MARKETING": "0.86", "UTILITY": ""}')['rates'], {'MARKETING': 0.86})
        self.assertEqual(json.loads(settings.whatsapp_category_rates), {'MARKETING': 0.86})
        settings.save.assert_called_once()
        with self.assertRaisesRegex(frappe.ValidationError, 'at most 4 decimals'):
            billing.save_category_rates({'UTILITY': 0.11111})
        settings.save.assert_called_once()

    def test_non_managers_are_denied_billing(self):
        self.roles = ['Relay Communication User']
        with self.assertRaises(frappe.PermissionError):
            billing.get_billing('acct-1', 2026)
        with self.assertRaises(frappe.PermissionError):
            billing.refresh_billing('acct-1', 2026)
        self.roles = ['Relay Communication Manager']
        self.frappe.get_list.return_value = []
        with self.assertRaisesRegex(frappe.PermissionError, 'not accessible'):
            billing.get_billing('other-account', 2026)

    def test_upsert_is_idempotent_per_account_month_category_and_type(self):
        rows = billing.parse([self.point(), self.point('UTILITY', volume=3, cost=0.3)])
        for _ in range(2):
            for key, values in rows.items():
                billing.upsert('acct-1', key, values, 'now', LEGACY)
        self.assertEqual((len(self.store.rows), self.store.inserts, self.store.updates), (2, 2, 2))
        row = next(row for row in self.store.rows.values() if row.get('category') == 'MARKETING')
        self.assertEqual((row['period'], row['volume'], row['meta_cost']), (date(2026, 2, 1), 10, 2.5))
        self.assertEqual(json.loads(row['raw_data'])[0]['country'], 'IN')

    def test_a_concurrent_insert_turns_into_an_update(self):
        key, values = next(iter(billing.parse([self.point()]).items()))
        billing.insert.side_effect = frappe.DuplicateEntryError
        name = billing.record_key({'account': 'acct-1', 'period': key[0], 'category': key[1], 'pricing_type': key[2]})
        self.store.rows[name] = {}
        self.store.exists = lambda doctype, name: False
        self.frappe.db.exists = self.store.exists
        billing.upsert('acct-1', key, values, 'now', LEGACY)
        self.assertEqual(self.store.rows[name]['volume'], 10)

    def test_parse_sums_points_and_reads_missing_fields_defensively(self):
        rows = billing.parse([self.point(volume='4', cost='1.25'), self.point(volume=6, cost=None),
                              {'start': utc(2026, 3, 1), 'end': utc(2026, 4, 1)}, {'volume': 9}, 'bad'])
        self.assertEqual(rows[(date(2026, 2, 1), 'MARKETING', 'REGULAR')]['volume'], 10)
        self.assertEqual(rows[(date(2026, 2, 1), 'MARKETING', 'REGULAR')]['meta_cost'], 1.25)
        self.assertEqual(rows[(date(2026, 3, 1), 'UNKNOWN', 'UNKNOWN')]['volume'], 0)
        self.assertEqual(len(rows), 2)

    def test_billed_rate_adds_the_service_charge_to_the_meta_rate(self):
        self.assertEqual(billing.billed_rate(10, 2.5, 30), 0.325)
        self.assertEqual(billing.billed_rate(3, 1, 30), 0.4333)
        self.assertEqual(billing.billed_rate(0, 0, 30), 0.0)
        self.assertEqual(billing.billed_rate(5, 0, 30), 0.0)
        self.assertEqual(billing.bill_line('UTILITY', 1231, 141.565, 30),
                         {'category': 'UTILITY', 'messages': 1231, 'rate': 0.1495, 'amount': 184.03})

    def test_months_and_year_total_the_billed_lines(self):
        row = lambda month, category, pricing_type, volume, cost: _dict(
            period=date(2026, month, 1), category=category, pricing_type=pricing_type, volume=volume, meta_cost=cost)
        rows = [row(2, 'SERVICE', 'FREE_CUSTOMER_SERVICE', 20, 0), row(2, 'MARKETING', 'REGULAR', 10, 2.5),
                row(2, 'UTILITY', 'FREE_ENTRY_POINT', 3, 0), row(2, 'UTILITY', 'REGULAR', 4, 0.4),
                row(3, 'MARKETING', 'REGULAR', 30, 9.0)]
        months, total = billing.summarise(2026, rows, 30, {})
        self.assertEqual(len(months), 12)
        self.assertEqual(months[0], {'period': '2026-01-01', 'lines': [], 'messages': 0, 'amount': 0})
        self.assertEqual(months[1]['lines'], [
            {'category': 'MARKETING', 'messages': 10, 'rate': 0.325, 'amount': 3.25},
            {'category': 'UTILITY', 'messages': 4, 'rate': 0.13, 'amount': 0.52},
            {'category': 'SERVICE', 'messages': 23, 'rate': 0.0, 'amount': 0.0}])
        self.assertEqual((months[1]['messages'], months[1]['amount']), (37, 3.77))
        self.assertEqual((months[2]['messages'], months[2]['amount']), (30, 11.7))
        self.assertEqual((total['messages'], total['amount']), (67, 15.47))
        self.assertEqual(total['lines'][0], {'category': 'MARKETING', 'messages': 40, 'amount': 14.95, 'rate': 0.3737})
        self.assertEqual(total['lines'][-1]['category'], 'SERVICE')

    def test_only_points_without_a_cost_key_lack_a_meta_cost(self):
        self.assertFalse(billing.has_meta_cost('[{"volume": 4}, {"volume": 2}]'))
        self.assertTrue(billing.has_meta_cost('[{"volume": 4, "cost": 0}]'), 'A real 0 cost from Meta is a cost')
        self.assertTrue(billing.has_meta_cost('[{"volume": 4}, {"volume": 1, "cost": 0.1}]'))
        for raw in (None, '', '[]', '{}', 'not json'):
            self.assertTrue(billing.has_meta_cost(raw), raw)

    def test_partner_billed_messages_bill_at_the_set_rate_without_the_margin(self):
        row = lambda category, pricing_type, volume, cost=0, has_meta_cost=False: _dict(
            period=date(2026, 2, 1), category=category, pricing_type=pricing_type, volume=volume, meta_cost=cost,
            has_meta_cost=has_meta_cost)
        rows = [row('MARKETING', 'REGULAR', 100), row('UTILITY', 'REGULAR', 40), row('AUTHENTICATION', 'REGULAR', 5),
                row('SERVICE', 'FREE_CUSTOMER_SERVICE', 30), row('UTILITY', 'FREE_ENTRY_POINT', 2)]
        months, total = billing.summarise(2026, rows, 30, {'MARKETING': 0.8631, 'UTILITY': 0.115})
        self.assertEqual(months[1]['lines'], [
            {'category': 'MARKETING', 'messages': 100, 'rate': 0.8631, 'amount': 86.31, 'rate_source': 'set'},
            {'category': 'UTILITY', 'messages': 40, 'rate': 0.115, 'amount': 4.6, 'rate_source': 'set'},
            {'category': 'AUTHENTICATION', 'messages': 5, 'rate': 0.0, 'amount': 0.0, 'rate_source': 'not_set'},
            {'category': 'SERVICE', 'messages': 32, 'rate': 0.0, 'amount': 0.0}])
        self.assertEqual(months[1]['amount'], 90.91)
        self.assertEqual([(line['category'], line.get('rate_source')) for line in total['lines']],
                         [('MARKETING', 'set'), ('UTILITY', 'set'), ('AUTHENTICATION', 'not_set'), ('SERVICE', None)])
        service = billing.summarise(2026, rows, 30, {'SERVICE': 0.01})[0][1]['lines'][-1]
        self.assertEqual(service, {'category': 'SERVICE', 'messages': 32, 'rate': 0.01, 'amount': 0.32, 'rate_source': 'set'})

    def test_meta_cost_keeps_the_margin_and_ignores_set_rates(self):
        rows = [_dict(period=date(2026, 2, 1), category='MARKETING', pricing_type='REGULAR', volume=10, meta_cost=2.5,
                      has_meta_cost=True),
                _dict(period=date(2026, 2, 1), category='SERVICE', pricing_type='FREE_CUSTOMER_SERVICE', volume=3, meta_cost=0,
                      has_meta_cost=True)]
        lines = billing.summarise(2026, rows, 30, {'MARKETING': 5, 'SERVICE': 1})[0][1]['lines']
        self.assertEqual(lines, [{'category': 'MARKETING', 'messages': 10, 'rate': 0.325, 'amount': 3.25},
                                 {'category': 'SERVICE', 'messages': 3, 'rate': 0.0, 'amount': 0.0}])
        rows.append(_dict(rows[0], volume=4, meta_cost=0, has_meta_cost=False))
        mixed = billing.summarise(2026, rows, 30, {'MARKETING': 0.5})
        self.assertEqual(mixed[0][1]['lines'][0], {'category': 'MARKETING', 'messages': 14, 'rate': 0.375, 'amount': 5.25,
                                                   'rate_source': 'mixed'})
        self.assertEqual(billing.year_source({'meta', 'set'}), 'mixed')
        self.assertEqual(billing.year_source({'set', 'not_set'}), 'not_set')

    def test_months_follow_the_site_timezone(self):
        self.assertEqual(billing.period_of({'start': utc(2026, 1, 31, 18, 30), 'end': utc(2026, 2, 28, 18, 30)}), date(2026, 2, 1))
        self.assertEqual(billing.period_of({'start': utc(2026, 1, 31, 20, 0)}), date(2026, 2, 1))
        self.zone = 'America/New_York'
        self.assertEqual(billing.period_of({'start': utc(2026, 2, 1), 'end': utc(2026, 3, 1)}), date(2026, 2, 1))
        self.assertEqual(billing.period_of({'start': utc(2026, 2, 1, 2, 0)}), date(2026, 1, 1))
        self.zone = 'Asia/Kolkata'
        self.assertEqual(billing.year_bounds(2026, datetime(2027, 6, 1, tzinfo=timezone.utc)),
                         (utc(2025, 12, 31, 18, 30), utc(2026, 12, 31, 18, 30)))
        self.assertEqual(billing.year_bounds(2026, datetime(2026, 3, 1, tzinfo=timezone.utc))[1], utc(2026, 3, 1))

    def test_refresh_reads_monthly_pricing_through_the_hub(self):
        client, hub = self.hub([self.point(), self.point('SERVICE', 'FREE_CUSTOMER_SERVICE', 4, 0)])
        hub.execute.return_value['currency'] = 'INR'
        with client, patch.object(billing, 'year_bounds', return_value=(100, 200)), patch.object(billing, 'month_start', return_value=200):
            self.assertEqual(billing.refresh('acct-1', '2026'), {'rows': 2, 'data_points': 2})
        hub.execute.assert_called_once_with({'operation': 'billing.pricing', 'start': 100, 'end': 200, 'granularity': 'MONTHLY',
                                             'dimensions': ['PRICING_CATEGORY', 'PRICING_TYPE']})
        self.assertEqual(self.store.inserts, 2)
        self.assertEqual({row['currency'] for row in self.store.rows.values()}, {'INR'})

    def test_the_running_month_is_read_by_day(self):
        self.assertEqual([(r['start'], r['end'], r['granularity']) for r in billing.pricing_requests(100, 200, 150)],
                         [(100, 150, 'MONTHLY'), (150, 200, 'DAILY')])
        self.assertEqual([(r['start'], r['end'], r['granularity']) for r in billing.pricing_requests(100, 200, 100)],
                         [(100, 200, 'DAILY')], 'January is only the running month')
        self.assertEqual([r['granularity'] for r in billing.pricing_requests(100, 200, 200)], ['MONTHLY'], 'A past year')

    def test_a_point_currency_wins_and_an_older_hub_leaves_it_empty(self):
        self.assertEqual(billing.parse([dict(self.point(), currency='USD')], 'INR')[(date(2026, 2, 1), 'MARKETING', 'REGULAR')]['currency'], 'USD')
        client, hub = self.hub([self.point()])
        with client, patch.object(billing, 'year_bounds', return_value=(100, 200)):
            billing.refresh('acct-1', 2026)
        self.assertEqual({row['currency'] for row in self.store.rows.values()}, {''})

    def test_refresh_rejects_bad_input_and_responses(self):
        with self.assertRaisesRegex(frappe.ValidationError, 'configured Hub account'):
            billing.refresh('other-account', 2026)
        with self.assertRaisesRegex(frappe.ValidationError, 'between 2020'):
            billing.refresh('acct-1', 1999)
        client, hub = self.hub(None)
        hub.execute.return_value = {'unexpected': []}
        with client, self.assertRaises(HubError):
            billing.refresh('acct-1', 2026)
        self.assertEqual(self.store.inserts, 0)

    def test_daily_refresh_logs_hub_failures(self):
        self.frappe.db.exists = lambda doctype, filters: doctype == 'Relay Channel'
        with patch.object(billing, 'refresh', side_effect=HubError('down')) as refresh:
            billing.refresh_configured()
        self.assertEqual([call.args for call in refresh.call_args_list], [('acct-1', 2025), ('acct-1', 2026)])
        self.frappe.log_error.assert_called()
        self.frappe.db.rollback.assert_called()

    def billing_for(self, roles):
        self.roles = roles
        self.frappe.get_roles = lambda user=None: self.roles
        rows = getattr(self, 'month_rows', None) or [
            _dict(period=date(2026, 3, 1), category='UTILITY', pricing_type='REGULAR', volume=5, meta_cost=1.0, currency='INR',
                  fetched_at='2026-10-26 10:00:00', raw_data='[{"cost": 1}]', relay_channel='CH-WA', unsplit=0)]
        self.frappe.get_list.return_value = [row.name for row in self.channels]
        self.frappe.get_all.side_effect = lambda doctype, **kwargs: (
            rows if doctype == billing.DOCTYPE else self.get_all(doctype, **kwargs) if doctype == 'Relay Channel'
            else [_dict(template_name='order_ready', category='UTILITY')])
        with patch.object(billing, 'template_counts', return_value=[('order_ready', 3, 4)]):
            return billing.get_billing('acct-1', 2026)

    def test_get_billing_returns_the_bill_and_template_counts(self):
        result = self.billing_for(['Relay Communication Manager'])
        self.assertEqual(result['currency'], 'INR')
        self.assertEqual(result['months'][2]['lines'], [{'category': 'UTILITY', 'messages': 5, 'rate': 0.26, 'amount': 1.3}])
        self.assertEqual((result['total']['messages'], result['total']['amount']), (5, 1.3))
        self.assertEqual(result['templates'], [{'template': 'order_ready', 'category': 'UTILITY', 'period': '2026-03-01', 'messages': 4}])

    def test_get_billing_bills_a_partner_billed_waba_at_the_set_rates(self):
        partner_billed = lambda: [_dict(period=date(2026, 3, 1), category='MARKETING', pricing_type='REGULAR', volume=200,
                                        meta_cost=0, currency='', fetched_at='2026-10-26 10:00:00',
                                        raw_data='[{"volume": 200, "pricing_category": "MARKETING"}]', relay_channel='CH-WA', unsplit=0)]
        self.month_rows = partner_billed()
        self.assertEqual(self.billing_for(['Relay Communication Manager'])['months'][2]['lines'],
                         [{'category': 'MARKETING', 'messages': 200, 'rate': 0.0, 'amount': 0.0, 'rate_source': 'not_set'}])
        self.assertNotIn('raw_data', self.month_rows[0])
        self.month_rows = partner_billed()
        with patch.object(billing, 'category_rates', return_value={'MARKETING': 0.86}):
            result = self.billing_for(['Relay Communication Manager'])
        self.assertEqual(result['months'][2]['lines'],
                         [{'category': 'MARKETING', 'messages': 200, 'rate': 0.86, 'amount': 172.0, 'rate_source': 'set'}])
        self.assertEqual(result['numbers'][0]['total']['amount'], 172.0)
        self.assertEqual(result['currency'], 'INR', 'Set rates are in INR when Meta sends no currency')

    def test_the_bill_never_shows_meta_cost_or_the_service_charge_to_managers(self):
        def keys(value):
            if isinstance(value, dict):
                return set(value) | {key for item in value.values() for key in keys(item)}
            if isinstance(value, list):
                return {key for item in value for key in keys(item)}
            return set()
        leaked = {'internal', 'meta_cost', 'margin_percent', 'margin_amount', 'raw_data', 'pricing_type'}
        self.assertFalse(keys(self.billing_for(['Relay Communication Manager'])) & leaked)
        self.assertFalse(keys(self.billing_for(['Relay Communication Manager'])) & leaked)
        internal = self.billing_for(['System Manager'])['internal']
        self.assertEqual((internal['margin_percent'], internal['meta_cost'], internal['margin_amount']), (30.0, 1.0, 0.3))
        self.assertEqual(internal['months'][2], {'period': '2026-03-01', 'meta_cost': 1.0, 'margin_amount': 0.3})

    def test_a_shared_waba_is_read_once_and_split_per_number(self):
        self.channels = [LEGACY, SUPPORT, EXPORT]
        hub = Mock()
        hub.execute.side_effect = lambda request: {'currency': 'INR', 'data_points': {
            'acct-1': [dict(self.point(volume=10, cost=2.5), channel_key='acct-1'),
                   dict(self.point(volume=4, cost=1.0), phone_number='919840000002'),
                   dict(self.point(volume=7, cost=1.4), channel_key='wa-9'),
                   self.point(volume=2, cost=0.5)],
            'wa-3': [dict(self.point('UTILITY', volume=3, cost=0.3), channel_key='wa-3')]}[request.get('channel')]}
        site = FakeSite(Relay_Channel=self.channels)
        with patch('relay_core.whatsapp.checked_client', return_value=(hub, {})), \
                patch.object(billing, 'year_bounds', return_value=(100, 200)), patch.object(hub_channels, 'frappe', site.frappe):
            self.assertEqual(billing.refresh('acct-1', 2026), {'rows': 4, 'data_points': 5})
        requests = [call.args[0] for call in hub.execute.call_args_list]
        self.assertEqual([(request.get('channel'), request['dimensions']) for request in requests],
                         [('acct-1', ['PHONE', 'PRICING_CATEGORY', 'PRICING_TYPE']), ('wa-3', ['PHONE', 'PRICING_CATEGORY', 'PRICING_TYPE'])])
        owned = {(row['relay_channel'], row['unsplit']): row['volume'] for row in self.store.rows.values()}
        self.assertEqual(owned, {('CH-WA', 0): 10, ('CH-SUPPORT', 0): 4, (None, 1): 9, ('CH-EXPORT', 0): 3})
        legacy = billing.record_key({'account': 'acct-1', 'period': date(2026, 2, 1), 'category': 'MARKETING', 'pricing_type': 'REGULAR'})
        self.assertEqual(self.store.rows[legacy]['relay_channel'], 'CH-WA')
        self.assertEqual(self.store.rows[legacy]['phone_number'], '')

    def test_refresh_reads_only_whatsapp_numbers(self):
        self.frappe.get_all = Mock(return_value=[])
        with self.assertRaisesRegex(frappe.ValidationError, 'enabled WhatsApp channel'):
            billing.refresh('acct-1', 2026)
        self.assertEqual(self.frappe.get_all.call_args.kwargs['filters']['channel'], 'WhatsApp')

    def test_the_bill_has_one_section_per_number_and_unsplit_charges_only_for_system_managers(self):
        self.channels = [LEGACY, SUPPORT]
        row = lambda channel, volume, cost, unsplit=0: _dict(
            period=date(2026, 3, 1), category='MARKETING', pricing_type='REGULAR', volume=volume, meta_cost=cost,
            currency='INR', fetched_at='2026-10-26 10:00:00', relay_channel=channel, unsplit=unsplit)
        self.month_rows = [row('CH-WA', 10, 2.5), row('CH-SUPPORT', 4, 1.0), row(None, 9, 1.9, 1)]
        result = self.billing_for(['Relay Communication Manager'])
        self.assertEqual((result['total']['messages'], result['total']['amount']), (14, 4.55))
        self.assertEqual([(bill['channel'], bill['label'], bill['waba_id'], bill['total']['messages'], bill['total']['amount'])
                          for bill in result['numbers']], [('CH-WA', 'Shop', '111', 10, 3.25), ('CH-SUPPORT', 'Support', '111', 4, 1.3)])
        self.assertEqual({line['category'] for line in result['total']['lines']}, {'MARKETING'})
        self.assertNotIn('internal', result)
        internal = self.billing_for(['System Manager'])['internal']
        self.assertEqual((internal['meta_cost'], internal['unsplit']['meta_cost'], internal['unsplit']['total']['messages']), (3.5, 1.9, 9))

if __name__ == '__main__':
    unittest.main()
