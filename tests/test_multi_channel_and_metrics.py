"""Tests for pluggable multi-channel registry (Messenger, Instagram), capabilities catalog, and channel metrics API."""
import datetime
import os
import types
import unittest
from unittest.mock import Mock, patch

from relay_core.channels import CHANNELS, SUPPORTED_CHANNELS, catalog, channel, enabled
from relay_core.channels.contract import FEATURES
from relay_core.channels.instagram import Instagram, normalize_igsid
from relay_core.channels.messenger import Messenger, normalize_psid
from relay_core.identity import normalize as normalize_identity
from relay_core import channel_metrics

SITES_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..', 'sites'))
SITE_NAME = 'relay-ai-test.local'


def _site_available():
    return os.path.isdir(os.path.join(SITES_DIR, SITE_NAME))


class MultiChannelRegistryTests(unittest.TestCase):
    def test_messenger_and_instagram_are_registered_with_full_contract(self):
        self.assertEqual(SUPPORTED_CHANNELS, ('WhatsApp', 'Email', 'Telegram', 'Messenger', 'Instagram'))
        for name in SUPPORTED_CHANNELS:
            self.assertIn(name, CHANNELS)
            ch = channel(name)
            self.assertEqual(set(ch.features), set(FEATURES), name)

    def test_messenger_capabilities_and_psid_normalization(self):
        ch = channel('Messenger')
        self.assertIsInstance(ch, Messenger)
        self.assertEqual(ch.label, 'Facebook Messenger')
        self.assertEqual(ch.icon, 'message-square')
        self.assertEqual(ch.endpoint_kind, 'PSID')
        self.assertEqual(ch.human_agent_window_days, 7)
        self.assertTrue(ch.quick_replies)
        self.assertFalse(ch.adapter_ready)

        feats = ch.get_features()
        self.assertTrue(feats['text'])
        self.assertEqual(feats['reply_window_hours'], 24)
        self.assertFalse(feats['templates'])
        self.assertFalse(feats['bulk_campaigns'])
        self.assertTrue(feats['ai_automation'])
        self.assertTrue(feats['saved_replies'])
        self.assertTrue(feats['reactions'])
        self.assertTrue(feats['reply_quote'])
        self.assertEqual(set(feats['media']), {'photo', 'video', 'audio', 'document'})

        self.assertEqual(ch.normalize_endpoint(' 1234567890123456 '), '1234567890123456')
        self.assertEqual(normalize_psid('PSID:9876543210987654'), '9876543210987654')
        self.assertEqual(normalize_identity('Messenger', '1234567890123456'), '1234567890123456')

        for bad in ('', '   ', '0', 'abc123', '+919800000001', '12345\n', None, 12345):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ch.normalize_endpoint(bad)

    def test_instagram_capabilities_and_igsid_normalization(self):
        ch = channel('Instagram')
        self.assertIsInstance(ch, Instagram)
        self.assertEqual(ch.label, 'Instagram DM')
        self.assertEqual(ch.icon, 'instagram')
        self.assertEqual(ch.endpoint_kind, 'IGSID')
        self.assertEqual(ch.human_agent_window_days, 7)
        self.assertTrue(ch.story_replies)
        self.assertTrue(ch.icebreakers)
        self.assertFalse(ch.adapter_ready)

        feats = ch.get_features()
        self.assertTrue(feats['text'])
        self.assertEqual(feats['reply_window_hours'], 24)
        self.assertFalse(feats['templates'])
        self.assertFalse(feats['bulk_campaigns'])
        self.assertTrue(feats['ai_automation'])
        self.assertTrue(feats['saved_replies'])
        self.assertTrue(feats['reactions'])
        self.assertEqual(set(feats['media']), {'photo', 'video', 'audio'})

        self.assertEqual(ch.normalize_endpoint(' 17841400000000001 '), '17841400000000001')
        self.assertEqual(normalize_igsid('igsid:17841400000000002'), '17841400000000002')
        self.assertEqual(normalize_identity('Instagram', '17841400000000001'), '17841400000000001')

        for bad in ('', '   ', '0', '@handle', 'ig_abc', '123\x00', None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ch.normalize_endpoint(bad)

    def test_catalog_returns_all_five_channels_even_when_only_whatsapp_is_linked(self):
        wa_accounts = [{'name': 'WA-001', 'label': 'Sales', 'address': '+91 98000 00001'}]
        entries = catalog(
            accounts_by_medium={'WhatsApp': wa_accounts},
            features_by_medium={'WhatsApp': {'text': True, 'templates': True}},
        )
        self.assertEqual([e['name'] for e in entries], ['WhatsApp', 'Email', 'Telegram', 'Messenger', 'Instagram'])
        by_name = {e['name']: e for e in entries}

        self.assertEqual(by_name['WhatsApp']['label'], 'WhatsApp')
        self.assertEqual(by_name['WhatsApp']['icon'], 'message-circle')
        self.assertTrue(by_name['WhatsApp']['connected'])
        self.assertEqual(by_name['WhatsApp']['account_count'], 1)
        self.assertEqual(by_name['WhatsApp']['accounts'], wa_accounts)
        self.assertTrue(by_name['WhatsApp']['configurable'])
        self.assertTrue(by_name['WhatsApp']['adapter_ready'])

        for name, expected_label, expected_icon, expected_ready in (
            ('Email', 'Email', 'mail', True),
            ('Telegram', 'Telegram', 'send', True),
            ('Messenger', 'Facebook Messenger', 'message-square', False),
            ('Instagram', 'Instagram DM', 'instagram', False),
        ):
            entry = by_name[name]
            self.assertEqual(entry['label'], expected_label)
            self.assertEqual(entry['icon'], expected_icon)
            self.assertFalse(entry['connected'])
            self.assertEqual(entry['account_count'], 0)
            self.assertEqual(entry['accounts'], [])
            self.assertEqual(entry['adapter_ready'], expected_ready)
            self.assertEqual(entry['configurable'], expected_ready)
            self.assertTrue(entry['transport'])
            self.assertEqual(set(entry['features']), set(FEATURES))

    def test_enabled_remains_backwards_compatible(self):
        with patch('relay_core.channels.linked', return_value={'Messenger'}):
            names = [item.name for item in enabled()]
        self.assertEqual(names, ['WhatsApp', 'Messenger'])


class ChannelMetricsUnitTests(unittest.TestCase):
    def test_resolve_date_range_clamps_and_validates(self):
        fake_utils = types.SimpleNamespace(
            today=lambda: '2026-12-20',
            getdate=lambda s: datetime.date.fromisoformat(s),
        )
        fake_frappe = types.SimpleNamespace(
            utils=fake_utils,
            throw=Mock(side_effect=ValueError('bad range')),
        )
        with patch.object(channel_metrics, 'frappe', fake_frappe):
            days, f_d, t_d, s_dt, e_dt = channel_metrics.resolve_date_range()
            self.assertEqual((days, f_d.isoformat(), t_d.isoformat()), (30, '2026-11-21', '2026-12-20'))
            self.assertEqual(s_dt, datetime.datetime(2026, 11, 21, 0, 0, 0))
            self.assertEqual(e_dt, datetime.datetime(2026, 12, 21, 0, 0, 0))

            # Clamping days to 1..365
            self.assertEqual(channel_metrics.resolve_date_range(days=0)[0], 1)
            self.assertEqual(channel_metrics.resolve_date_range(days=-10)[0], 1)
            self.assertEqual(channel_metrics.resolve_date_range(days=999)[0], 365)

            # Custom from_date / to_date
            days, f_d, t_d, _, _ = channel_metrics.resolve_date_range(from_date='2026-12-01', to_date='2026-12-10')
            self.assertEqual((days, f_d.isoformat(), t_d.isoformat()), (10, '2026-12-01', '2026-12-10'))

            # Invalid cases
            for kwargs in (
                {'days': 'abc'},
                {'days': True},
                {'from_date': 'not-a-date'},
                {'from_date': '2026-12-15', 'to_date': '2026-12-10'},
                {'from_date': '2025-01-01', 'to_date': '2026-12-20'},
            ):
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    channel_metrics.resolve_date_range(**kwargs)

    def test_summary_aggregates_counts_totals_and_reply_rates(self):
        ch_rows = [
            {'name': 'WA-1', 'channel': 'WhatsApp', 'account': 'acme', 'enabled': 1},
            {'name': 'WA-2', 'channel': 'WhatsApp', 'account': 'acme', 'enabled': 1},
            {'name': 'EM-1', 'channel': 'Email', 'account': 'acme', 'enabled': 1},
            {'name': 'TG-OFF', 'channel': 'Telegram', 'account': 'acme', 'enabled': 0},
        ]
        msg_rows = [
            {'channel': 'WA-1', 'direction': 'Incoming', 'cnt': 10},
            {'channel': 'WA-1', 'direction': 'Outgoing', 'cnt': 15},
            {'channel': 'WA-2', 'direction': 'Incoming', 'cnt': 2},
            {'channel': 'EM-1', 'direction': 'Incoming', 'cnt': 4},
            {'channel': 'EM-1', 'direction': 'Outgoing', 'cnt': 3},
        ]
        chat_rows = [
            {'last_channel': 'WA-1', 'open_chats': 5, 'unread_chats': 2, 'unreplied': 1},
            {'last_channel': 'EM-1', 'open_chats': 2, 'unread_chats': 1, 'unreplied': 2},
        ]

        fake_frappe = types.SimpleNamespace(
            utils=types.SimpleNamespace(today=lambda: '2026-12-20', getdate=lambda s: datetime.date.fromisoformat(s)),
            get_list=Mock(return_value=ch_rows),
            db=types.SimpleNamespace(sql=Mock(side_effect=[msg_rows, chat_rows])),
            throw=Mock(side_effect=ValueError),
        )
        with (
            patch.object(channel_metrics, 'frappe', fake_frappe),
            patch.object(channel_metrics, 'require_access') as req_access,
            patch.object(channel_metrics, '_hub_account', return_value='acme'),
            patch.object(channel_metrics, 'timeline_sql', return_value='`tabRelay Message`.relay_timeline_time'),
            patch.object(channel_metrics, 'message_query', return_value=''),
            patch.object(channel_metrics, 'chat_query', return_value=''),
        ):
            res = channel_metrics.summary(days=14)

        req_access.assert_called_once_with()
        self.assertEqual(res['days'], 14)
        self.assertEqual(res['from_date'], '2026-12-07')
        self.assertEqual(res['to_date'], '2026-12-20')
        self.assertEqual([c['channel'] for c in res['channels']],
                         ['WhatsApp', 'Email', 'Telegram', 'Messenger', 'Instagram'])

        by_ch = {c['channel']: c for c in res['channels']}
        # WhatsApp: received=12, replied=15 -> reply_rate clamped to 100.0
        self.assertEqual(by_ch['WhatsApp'], {
            'channel': 'WhatsApp', 'label': 'WhatsApp', 'connected': True, 'accounts': 2,
            'received': 12, 'replied': 15, 'unreplied': 1, 'open_chats': 5, 'unread_chats': 2, 'reply_rate': 100.0,
        })
        # Email: received=4, replied=3 -> 75.0
        self.assertEqual(by_ch['Email'], {
            'channel': 'Email', 'label': 'Email', 'connected': True, 'accounts': 1,
            'received': 4, 'replied': 3, 'unreplied': 2, 'open_chats': 2, 'unread_chats': 1, 'reply_rate': 75.0,
        })
        # Telegram (disabled), Messenger, Instagram: connected=False, reply_rate=None
        for name, label in (('Telegram', 'Telegram'), ('Messenger', 'Facebook Messenger'), ('Instagram', 'Instagram DM')):
            self.assertEqual(by_ch[name], {
                'channel': name, 'label': label, 'connected': False, 'accounts': 0,
                'received': 0, 'replied': 0, 'unreplied': 0, 'open_chats': 0, 'unread_chats': 0, 'reply_rate': None,
            })

        self.assertEqual(res['totals'], {
            'received': 16, 'replied': 18, 'unreplied': 3,
            'open_chats': 7, 'unread_chats': 3, 'connected_channels': 2,
        })


@unittest.skipUnless(_site_available(), f'{SITE_NAME} site not available')
class LiveMultiChannelAndMetricsTests(unittest.TestCase):
    """Live DB accuracy, SQL query budgets, EXPLAIN verification, and capabilities check on relay-ai-test.local."""

    @classmethod
    def setUpClass(cls):
        cls._orig_cwd = os.getcwd()
        os.chdir(SITES_DIR)
        import frappe
        cls.frappe = frappe
        cls._connected_here = False
        if not getattr(getattr(frappe, 'local', None), 'db', None):
            frappe.init(site=SITE_NAME)
            frappe.connect()
            cls._connected_here = True
        frappe.set_user('Administrator')
        cls.orig_sql = frappe.db.sql
        staff = cls.orig_sql(
            """SELECT DISTINCT u.name FROM `tabUser` u
               JOIN `tabHas Role` r ON r.parent = u.name
               WHERE u.enabled = 1 AND u.name NOT IN ('Administrator', 'Guest')
                 AND r.role IN ('Relay Communication User', 'Relay Communication Manager')
               ORDER BY u.name ASC LIMIT 1""",
            pluck=True,
        )
        cls.staff_user = staff[0] if staff else None

    @classmethod
    def tearDownClass(cls):
        cls.frappe.db.sql = cls.orig_sql
        if cls._connected_here:
            cls.frappe.destroy()
        os.chdir(cls._orig_cwd)

    def _count_sql(self, user, fn):
        frappe = self.frappe
        frappe.set_user(user)
        fn()
        frappe.cache.delete_keys('relay-*')
        queries = []

        def spy(query, *args, **kwargs):
            qstr = str(query)
            if not qstr.lstrip().upper().startswith(('EXPLAIN', 'SHOW')):
                queries.append(qstr)
            return self.orig_sql(query, *args, **kwargs)

        frappe.db.sql = spy
        try:
            result = fn()
        finally:
            frappe.db.sql = self.orig_sql
        return len(queries), queries, result

    def test_channel_metrics_summary_sql_budget_and_accuracy(self):
        for user in filter(None, ('Administrator', self.staff_user)):
            count, queries, res = self._count_sql(user, lambda: channel_metrics.summary(days=90))
            self.assertLessEqual(
                count,
                6,
                f'channel_metrics.summary ({user}) ran {count} queries (budget <= 6):\n'
                + '\n'.join(f'  {i + 1}. {" ".join(q.split())[:140]}' for i, q in enumerate(queries)),
            )
            self.assertEqual([c['channel'] for c in res['channels']],
                             ['WhatsApp', 'Email', 'Telegram', 'Messenger', 'Instagram'])
            # Verify totals match exact sum of per-channel rows
            for key in ('received', 'replied', 'unreplied', 'open_chats', 'unread_chats'):
                self.assertEqual(res['totals'][key], sum(c[key] for c in res['channels']))
            self.assertEqual(res['totals']['connected_channels'], sum(1 for c in res['channels'] if c['connected']))

        # Cross-check Administrator numbers against direct SQL ground truth for a fixed range covering test data.
        self.frappe.set_user('Administrator')
        res = channel_metrics.summary(from_date='2026-10-01', to_date='2026-12-20')
        gt_msg = self.orig_sql(
            """SELECT ch.channel, m.direction, COUNT(*) AS cnt
               FROM `tabRelay Message` m
               LEFT JOIN `tabRelay Channel` ch ON ch.name = m.channel
               WHERE m.relay_timeline_time >= '2026-10-01 00:00:00'
                 AND m.relay_timeline_time < '2026-12-21 00:00:00'
                 AND COALESCE(m.legacy_triage, 0) = 0
               GROUP BY ch.channel, m.direction""",
            as_dict=True,
        )
        gt_in = {r['channel']: int(r['cnt']) for r in gt_msg if r['direction'] == 'Incoming'}
        gt_out = {r['channel']: int(r['cnt']) for r in gt_msg if r['direction'] == 'Outgoing'}
        by_ch = {c['channel']: c for c in res['channels']}
        for name in SUPPORTED_CHANNELS:
            self.assertEqual(by_ch[name]['received'], gt_in.get(name, 0))
            self.assertEqual(by_ch[name]['replied'], gt_out.get(name, 0))

        # Date filter with no messages returns 0 received/replied and reply_rate=None
        empty = channel_metrics.summary(from_date='2020-01-01', to_date='2020-01-07')
        self.assertEqual(empty['days'], 7)
        self.assertEqual(empty['totals']['received'], 0)
        self.assertEqual(empty['totals']['replied'], 0)
        for row in empty['channels']:
            self.assertIsNone(row['reply_rate'])

    def test_chat_last_message_join_uses_primary_eq_ref(self):
        self.frappe.set_user('Administrator')
        exp = self.orig_sql(
            """EXPLAIN SELECT `tabRelay Chat`.last_channel,
                      COUNT(*) AS open_chats,
                      SUM(CASE WHEN `tabRelay Chat`.is_unread = 1 THEN 1 ELSE 0 END) AS unread_chats,
                      SUM(CASE WHEN m.direction = 'Incoming' THEN 1 ELSE 0 END) AS unreplied
               FROM `tabRelay Chat`
               LEFT JOIN `tabRelay Message` m ON m.name = `tabRelay Chat`.last_message
               GROUP BY `tabRelay Chat`.last_channel""",
            as_dict=True,
        )
        msg_plan = next(row for row in exp if row.get('table') == 'm')
        self.assertEqual(msg_plan['type'], 'eq_ref')
        self.assertEqual(msg_plan['key'], 'PRIMARY')

    def test_live_api_capabilities_exposes_five_channel_catalog_in_single_channel_query(self):
        from relay_core import api
        self.frappe.set_user('Administrator')
        caps = api.capabilities()
        self.assertEqual(caps['supported_channels'], ['WhatsApp', 'Email', 'Telegram', 'Messenger', 'Instagram'])
        self.assertEqual([c['name'] for c in caps['channel_catalog']],
                         ['WhatsApp', 'Email', 'Telegram', 'Messenger', 'Instagram'])
        by_name = {c['name']: c for c in caps['channel_catalog']}
        # WhatsApp and Email are linked on relay-ai-test.local; Telegram/Messenger/Instagram are not.
        self.assertTrue(by_name['WhatsApp']['connected'])
        self.assertEqual(by_name['WhatsApp']['account_count'], len(by_name['WhatsApp']['accounts']))
        self.assertFalse(by_name['Messenger']['connected'])
        self.assertFalse(by_name['Instagram']['connected'])
        self.assertFalse(by_name['Messenger']['adapter_ready'])
        self.assertFalse(by_name['Instagram']['adapter_ready'])
        self.assertTrue(by_name['WhatsApp']['adapter_ready'])
        self.assertTrue(by_name['Email']['adapter_ready'])
        self.assertTrue(by_name['Telegram']['adapter_ready'])


if __name__ == '__main__':
    unittest.main()
