import unittest
from unittest.mock import Mock, patch

from relay_core import hooks, operations, scheduled_jobs


def scheduled_methods():
    events = hooks.scheduler_events
    return [*(method for methods in events['cron'].values() for method in methods), *events['daily']]


class ScheduledJobTests(unittest.TestCase):
    def test_every_scheduled_job_and_recovery_status_entry_is_gated(self):
        for method in [*scheduled_methods(), *operations.JOBS]:
            with self.subTest(method=method):
                self.assertTrue(method.startswith('relay_core.scheduled_jobs.'))
                self.assertTrue(callable(getattr(scheduled_jobs, method.rsplit('.', 1)[1])))

    def test_without_hub_each_job_reads_one_setting_and_returns(self):
        database = Mock()
        database.get_single_value.return_value = None
        with patch.object(scheduled_jobs.frappe, 'conf', {}), patch.object(scheduled_jobs.frappe, 'db', database), \
             patch.object(scheduled_jobs.frappe, 'get_attr') as get_attr:
            for method in scheduled_methods():
                getattr(scheduled_jobs, method.rsplit('.', 1)[1])()
        get_attr.assert_not_called()
        self.assertEqual(database.mock_calls, [(('get_single_value', ('Relay Settings', 'hub_url'), {}))]
                         * len(scheduled_methods()))

    def test_configured_hub_runs_the_job(self):
        for conf, saved_url in (({}, 'https://hub.example/mcp'), ({'relay_hub_url': 'https://hub.example/mcp'}, None)):
            with self.subTest(conf=conf):
                database = Mock()
                database.get_single_value.return_value = saved_url
                target = Mock()
                with patch.object(scheduled_jobs.frappe, 'conf', conf), patch.object(scheduled_jobs.frappe, 'db', database), \
                     patch.object(scheduled_jobs.frappe, 'get_attr', return_value=target) as get_attr:
                    scheduled_jobs.recover_messages()
                get_attr.assert_called_once_with('relay_core.messaging.recover')
                target.assert_called_once_with()

    def test_idle_recovery_job_sets_jittered_cooldown_and_short_circuits(self):
        store = {}

        class FakeCache:
            def __init__(self):
                self.ttls = {}

            def make_key(self, key):
                return 'site|' + key

            def get_value(self, key):
                return store.get(key)

            def set_value(self, key, value, expires_in_sec=None):
                store[key] = value
                self.ttls[key] = expires_in_sec

            def delete_value(self, key):
                store.pop(key, None)
                store.pop(self.make_key(key), None)

            def set(self, key, value, nx=False, ex=None):
                if nx and key in store:
                    return None
                store[key] = value
                return True

        cache = FakeCache()
        target = Mock(return_value=0)
        with patch.object(scheduled_jobs.frappe, 'conf', {'relay_hub_url': 'https://hub.example/mcp'}), \
             patch.object(scheduled_jobs.frappe, 'cache', cache), \
             patch.object(scheduled_jobs.frappe, 'get_attr', return_value=target) as get_attr:
            scheduled_jobs.recover_messages()
            scheduled_jobs.recover_messages()
        get_attr.assert_called_once_with('relay_core.messaging.recover')
        target.assert_called_once_with()
        idle_key = 'relay-sched-idle:relay_core.messaging.recover'
        self.assertIn(idle_key, store)
        self.assertTrue(scheduled_jobs.RECOVERY_COOLDOWN_SECONDS <= cache.ttls[idle_key]
                        < scheduled_jobs.RECOVERY_COOLDOWN_SECONDS + scheduled_jobs.RECOVERY_JITTER_SECONDS)

        # Active work skips cooldown so the next tick drains immediately.
        store.clear()
        busy = Mock(return_value={'recovered': 2})
        with patch.object(scheduled_jobs.frappe, 'conf', {'relay_hub_url': 'https://hub.example/mcp'}), \
             patch.object(scheduled_jobs.frappe, 'cache', cache), \
             patch.object(scheduled_jobs.frappe, 'get_attr', return_value=busy):
            scheduled_jobs.recover_messages()
            scheduled_jobs.recover_messages()
        self.assertEqual(busy.call_count, 2)
        self.assertNotIn(idle_key, store)

        # Overlapping run while lease is held short-circuits without running target.
        store.clear()
        store[cache.make_key('relay-sched-run:relay_core.messaging.recover')] = '1'
        with patch.object(scheduled_jobs.frappe, 'conf', {'relay_hub_url': 'https://hub.example/mcp'}), \
             patch.object(scheduled_jobs.frappe, 'cache', cache), \
             patch.object(scheduled_jobs.frappe, 'get_attr', return_value=busy) as get_attr:
            scheduled_jobs.recover_messages()
        get_attr.assert_not_called()

    def test_planned_reminders_and_campaigns_keep_their_minute(self):
        cache = Mock(**{'get_value.return_value': None, 'set.return_value': True})
        for waiting in (True, False):
            with self.subTest(waiting=waiting), \
                 patch.object(scheduled_jobs.frappe, 'conf', {'relay_hub_url': 'https://hub.example/mcp'}), \
                 patch.object(scheduled_jobs.frappe, 'cache', cache), \
                 patch.object(scheduled_jobs, 'has_open_work', return_value=waiting), \
                 patch.object(scheduled_jobs.frappe, 'get_attr', return_value=Mock(return_value=0)):
                cache.reset_mock()
                scheduled_jobs.recover_tickets()
                self.assertEqual(cache.set_value.called, not waiting, 'A rest would make the reminder late')


if __name__ == '__main__':
    unittest.main()
