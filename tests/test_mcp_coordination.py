import copy
import json
import threading
import time
import types
import unittest
from datetime import datetime
from unittest.mock import Mock, patch

import frappe
import relay_core.mcp_tools  # noqa: F401  Registers every tool.
from relay_core import locks
from relay_core.mcp_tools import chats, coordination, registry

CON, KEY = 'RELAY-CON-0000000001', 'agent-key-0001'


def setUpModule():
    """Every user in these tests holds a Relay writer role and is not a scoped agent."""
    for role in (patch('relay_core.permissions.can_write', return_value=True),
                 patch('relay_core.mcp_tools.scope.is_scoped_agent', return_value=False)):
        role.start()
        unittest.addModuleCleanup(role.stop)


class Row(dict):
    __getattr__ = dict.get


class FakeSite:
    """Stands in for the frappe module: transactional MariaDB claims/contacts, Redis locks/values, messages and Activity Log."""

    def __init__(self):
        self.local = threading.local()
        self.locks, self.logs = {}, []
        self.values = {'relay-mcp-client:agent-a@x.test': 'agent-a'}
        self.sent = {}
        self.messages = [Row(name='RELAY-MSG-0000000001', relay_contact=CON, direction='Incoming', content='Hi',
                             creation=datetime(2026, 10, 30, 10))]
        self.actions = []
        # Transactional tables: working copy vs committed snapshot.
        self.contacts = {CON: {'automation_paused': 0, 'automation_generation': 4}}
        self.committed_contacts = copy.deepcopy(self.contacts)
        self.claim_rows = {}
        self.committed_claim_rows = {}
        self.cache = types.SimpleNamespace(
            lock=self.lock,
            make_key=lambda key: key,
            get_value=self.values.get,
            set_value=self.set_value,
        )
        self.after_commit_callbacks = []
        self.db = types.SimpleNamespace(
            commit=Mock(side_effect=self._commit),
            rollback=Mock(side_effect=self._rollback),
            after_commit=types.SimpleNamespace(add=self.after_commit_callbacks.append),
            get_value=self.get_value,
            exists=self.exists,
            set_value=Mock(side_effect=self._db_set_value),
            delete=Mock(side_effect=self._db_delete),
        )
        self.log_error = Mock()
        self.PermissionError, self.DoesNotExistError = frappe.PermissionError, frappe.DoesNotExistError
        self.utils = types.SimpleNamespace(now_datetime=datetime.now)

    @property
    def contact(self):
        return self.contacts[CON]

    def clear_cache(self):
        """Simulate bench clear-cache / full Redis restart: wipe every volatile Redis entry."""
        self.values.clear()

    def _commit(self):
        self.committed_contacts = copy.deepcopy(self.contacts)
        self.committed_claim_rows = copy.deepcopy(self.claim_rows)
        callbacks, self.after_commit_callbacks[:] = list(self.after_commit_callbacks), []
        for fn in callbacks:
            fn()

    def _rollback(self):
        self.contacts = copy.deepcopy(self.committed_contacts)
        self.claim_rows = copy.deepcopy(self.committed_claim_rows)
        self.after_commit_callbacks.clear()

    def set_value(self, key, value, expires_in_sec=None):
        self.values[key] = value

    def lock(self, key, **kwargs):
        return self.locks.setdefault(key, threading.Lock())

    @property
    def session(self):
        return types.SimpleNamespace(user=self.local.user)

    def set_user(self, user):
        self.local.user = user

    def exists(self, doctype, name):
        if doctype == coordination.CLAIM_DOCTYPE:
            return name in self.claim_rows
        return False

    def _db_set_value(self, doctype, name, values, **kwargs):
        if doctype == coordination.CLAIM_DOCTYPE:
            if name not in self.claim_rows:
                raise KeyError(name)
            self.claim_rows[name].update(values)

    def _db_delete(self, doctype, filters=None, **kwargs):
        if doctype == coordination.CLAIM_DOCTYPE:
            name = (filters or {}).get('name') or (filters or {}).get('relay_contact')
            self.claim_rows.pop(name, None)

    def insert_claim(self, contact, *, user='agent-a@x.test', client='agent-a', until, paused_generation=None,
                     ai_paused=True, ai_note='', commit=True):
        row = Row(
            name=contact,
            relay_contact=contact,
            claimed_by_user=user,
            client_name=client,
            claimed_until=coordination._utc_datetime(until),
            until_epoch=float(until),
            paused_generation=int(paused_generation) if paused_generation else 0,
            ai_paused=1 if ai_paused else 0,
            ai_note=ai_note,
        )
        self.claim_rows[contact] = row
        if commit:
            self.committed_claim_rows[contact] = copy.deepcopy(row)
        return row

    def get_value(self, doctype, filters, fields=None, as_dict=False, for_update=False):
        if doctype == 'Relay Contact':
            row = self.contacts.get(filters)
            if not row:
                return None
            return tuple(row[field] for field in fields) if isinstance(fields, list) else row[fields]
        if doctype == coordination.CLAIM_DOCTYPE:
            row = self.claim_rows.get(filters)
            if not row:
                return None
            if isinstance(fields, list):
                return Row({field: row.get(field) for field in fields}) if as_dict else tuple(row.get(field) for field in fields)
            return row.get(fields)
        row = next(item for item in self.messages if item.name == filters)
        return Row(relay_contact=row.relay_contact, creation=row.creation) if as_dict else row.relay_contact

    def get_list(self, doctype, filters=None, fields=None, order_by='', limit_page_length=0, pluck=None):
        rows = [row for row in self.messages if row.name > (filters or {}).get('name', ['>', ''])[1]]
        if filters and filters.get('direction'):
            rows = [row for row in rows if row.direction == filters['direction']]
        rows = sorted(rows, key=lambda row: row.name, reverse='desc' in order_by)[:limit_page_length or None]
        return [row[pluck] for row in rows] if pluck else rows

    def get_all(self, doctype, filters=None, fields=None, pluck=None, **kwargs):
        if doctype == coordination.CLAIM_DOCTYPE:
            rows = [Row(row) for row in self.claim_rows.values()]
            if filters and 'until_epoch' in filters:
                op, cutoff = filters['until_epoch']
                if op == '<=':
                    rows = [row for row in rows if float(row['until_epoch']) <= cutoff]
            if pluck:
                return [row[pluck] for row in rows]
            return rows
        if doctype == 'Relay Message Action':
            return [row for row in self.actions if row.outbound_message in filters['outbound_message'][1]]
        names = filters.get('link_name', ['in', None])[1]
        return [Row(link_name=log['link_name'], content=log['content']) for log in self.logs if names is None or log['link_name'] in names]

    def get_doc(self, values):
        if values.get('doctype') == coordination.CLAIM_DOCTYPE:
            def insert(ignore_permissions=False):
                contact = values['relay_contact']
                row = Row(name=contact, **{key: val for key, val in values.items() if key != 'doctype'})
                self.claim_rows[contact] = row
                return row
            return types.SimpleNamespace(insert=insert)
        return types.SimpleNamespace(insert=lambda ignore_permissions: self.logs.append(values))

    def send(self, text, key=None):
        """What Core's send does: a new outgoing message and its action, owned by the session user; a known key repeats."""
        if key in self.sent:
            return self.sent[key]
        name = f'RELAY-MSG-{len(self.messages) + 1:010d}'
        time.sleep(0.05)  # A Hub call; the other agent waits on the chat lock meanwhile.
        self.messages.append(Row(name=name, relay_contact=CON, direction='Outgoing', content=text, creation=datetime.now()))
        action = f'RELAY-MA-{len(self.actions) + 1:010d}'
        self.actions.append(Row(name=action, outbound_message=name, owner=self.local.user))
        self.sent[key] = {'action': action, 'status': 'Submitted', 'message': name}
        return self.sent[key]


class CoordinationTests(unittest.TestCase):
    def setUp(self):
        self.site = FakeSite()
        self.site.set_user('agent-a@x.test')
        fake = self.site
        self.takeover = Mock(side_effect=self.pause)
        self.send = Mock(side_effect=lambda message, kind, data, request_key, **kwargs: self.site.send(data['text'], request_key))
        self.patches = [patch.object(coordination, 'frappe', fake), patch.object(locks, 'frappe', fake), patch.object(chats, 'frappe', fake),
                        patch('relay_core.permissions.readable_contact'), patch('relay_core.automation.service.takeover', self.takeover),
                        patch('relay_core.messaging.actions', return_value={'items': []}), patch('relay_core.messaging.send', self.send),
                        patch('relay_core.mcp_tools.send.email_source', return_value=None),
                        patch.object(chats, 'show_typing')]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()

    def pause(self, contact, paused):
        state = self.site.contacts.setdefault(contact, {'automation_paused': 0, 'automation_generation': 4})
        state.update(automation_paused=paused, automation_generation=state['automation_generation'] + 1)
        return {'paused': paused, 'generation': state['automation_generation']}

    def reply(self, user, text, after='RELAY-MSG-0000000001', results=None):
        self.site.set_user(user)
        result = registry.call('chat_send_text', {'message': 'RELAY-MSG-0000000001', 'text': text, 'request_key': KEY + user[:7],
                                                  'after_message': after})
        if results is not None:
            results[user] = result
        return result

    def test_two_agents_racing_on_one_chat_send_one_reply(self):
        results = {}
        threads = [threading.Thread(target=self.reply, args=(user, 'Reply from ' + user, 'RELAY-MSG-0000000001', results))
                   for user in ('agent-a@x.test', 'agent-b@x.test')]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(self.send.call_count, 1)
        errors = [result for result in results.values() if result['isError']]
        self.assertEqual(len(errors), 1)
        self.assertTrue(errors[0]['content'][0]['text'].startswith('Chat changed: Outgoing RELAY-MSG-0000000002'))
        winner = next(result for result in results.values() if not result['isError'])['structuredContent']
        self.assertEqual(winner['via'], 'mcp')

    def test_repeating_your_own_request_key_returns_the_first_send(self):
        first = self.reply('agent-a@x.test', 'Once')
        again = self.reply('agent-a@x.test', 'Once')
        self.assertFalse(again['isError'], again)
        self.assertEqual(self.send.call_count, 2)  # Core gets the repeat and answers it from the first action.
        self.assertEqual(again['structuredContent']['message'], first['structuredContent']['message'])
        self.assertEqual(len(self.site.messages), 2)
        self.assertTrue(self.reply('agent-b@x.test', 'Other')['isError'])

    def test_claim_blocks_other_agents_and_pauses_then_resumes_automation(self):
        claim = registry.call('chat_claim', {'contact': CON, 'minutes': 10})['structuredContent']
        self.assertEqual((claim['claimed_by'], claim['ai_paused']), ('agent-a@x.test (agent-a)', True))
        self.takeover.assert_called_once_with(CON, 1)
        self.assertEqual(self.site.contact['automation_paused'], 1)
        self.assertIn(CON, self.site.committed_claim_rows)

        refused = self.reply('agent-b@x.test', 'Me too')
        self.assertTrue(refused['isError'])
        self.assertIn('Chat claimed by agent-a@x.test (agent-a) until', refused['content'][0]['text'])
        self.assertIn('Chat claimed by', registry.call('chat_claim', {'contact': CON, 'minutes': 5})['content'][0]['text'])
        self.send.assert_not_called()

        self.assertFalse(self.reply('agent-a@x.test', 'Holder answers')['isError'])
        self.assertIn('Only agent-a@x.test', (self.site.set_user('agent-b@x.test') or
                                              registry.call('chat_release', {'contact': CON}))['content'][0]['text'])
        self.site.set_user('agent-a@x.test')
        self.assertTrue(registry.call('chat_release', {'contact': CON})['structuredContent']['released'])
        self.takeover.assert_called_with(CON, 0)
        self.assertEqual(self.site.contact['automation_paused'], 0)
        self.assertNotIn(CON, self.site.committed_claim_rows)

    def test_extending_claim_updates_expiry_without_re_pausing(self):
        first = registry.call('chat_claim', {'contact': CON, 'minutes': 2})['structuredContent']
        first_epoch = self.site.committed_claim_rows[CON]['until_epoch']
        extended = registry.call('chat_claim', {'contact': CON, 'minutes': 15})['structuredContent']
        self.takeover.assert_called_once_with(CON, 1)
        self.assertGreater(self.site.committed_claim_rows[CON]['until_epoch'], first_epoch)
        self.assertEqual(extended['claimed_by'], first['claimed_by'])

    def test_claim_survives_full_cache_flush_and_reaper_resumes_automation_after_expiry(self):
        """Regression test: bench clear-cache / Redis restart can NEVER orphan automation_paused = 1."""
        registry.call('chat_claim', {'contact': CON, 'minutes': 5})
        self.assertEqual(self.site.committed_contacts[CON]['automation_paused'], 1)
        self.assertIn(CON, self.site.committed_claim_rows)

        # Wipe every key in Redis (simulates bench clear-cache or Redis restart).
        self.site.clear_cache()

        # Claim is still durable in MariaDB and still blocks other agents while active.
        active = coordination.active_claim(CON)
        self.assertIsNotNone(active)
        self.assertEqual(active['user'], 'agent-a@x.test')
        self.assertEqual(coordination.reap_expired_claims(), 0)
        self.assertEqual(self.site.committed_contacts[CON]['automation_paused'], 1)

        # Once expired, the scheduler reaper finds it in MariaDB and cleanly resumes automation_paused = 0.
        self.site.claim_rows[CON]['until_epoch'] = time.time() - 5
        self.site.committed_claim_rows[CON]['until_epoch'] = self.site.claim_rows[CON]['until_epoch']
        reaped = coordination.reap_expired_claims()

        self.assertEqual(reaped, 1)
        self.assertEqual(self.site.committed_contacts[CON]['automation_paused'], 0)
        self.assertNotIn(CON, self.site.committed_claim_rows)
        self.takeover.assert_called_with(CON, 0)

    def test_claim_chat_rolls_back_pause_if_claim_insert_fails(self):
        """Atomicity: automation_paused = 1 must never commit without its durable Relay Chat Claim row."""
        orig_get_doc = self.site.get_doc

        def failing_get_doc(values):
            if values.get('doctype') == coordination.CLAIM_DOCTYPE:
                return types.SimpleNamespace(insert=Mock(side_effect=RuntimeError('db write error')))
            return orig_get_doc(values)

        self.site.get_doc = failing_get_doc
        with self.assertRaisesRegex(RuntimeError, 'db write error'):
            coordination.claim_chat(CON, 5)
        self.assertEqual(self.site.contact['automation_paused'], 0)
        self.assertEqual(self.site.committed_contacts[CON]['automation_paused'], 0)
        self.assertNotIn(CON, self.site.claim_rows)
        self.assertNotIn(CON, self.site.committed_claim_rows)

    def test_expired_claim_resumes_automation_but_not_a_later_staff_pause(self):
        registry.call('chat_claim', {'contact': CON, 'minutes': 1})
        self.site.claim_rows[CON]['until_epoch'] = time.time() - 1
        self.site.committed_claim_rows[CON]['until_epoch'] = self.site.claim_rows[CON]['until_epoch']
        self.assertEqual(coordination.claims(), {})
        self.assertEqual(self.site.contact['automation_paused'], 0)

        registry.call('chat_claim', {'contact': CON, 'minutes': 1})
        self.pause(CON, 1)  # Staff paused automation again by hand during the claim.
        self.site._commit()
        self.site.claim_rows[CON]['until_epoch'] = time.time() - 1
        self.site.committed_claim_rows[CON]['until_epoch'] = self.site.claim_rows[CON]['until_epoch']
        coordination.claims()
        self.assertEqual(self.site.contact['automation_paused'], 1)
        self.assertNotIn(CON, self.site.committed_claim_rows)

    def test_end_claim_resumes_and_deletes_claim_in_one_atomic_transaction(self):
        registry.call('chat_claim', {'contact': CON, 'minutes': 1})
        claim = coordination.read_claim(CON)
        order = []
        orig_pause = self.pause
        orig_commit = self.site._commit
        orig_delete = self.site._db_delete

        def track_takeover(contact, paused):
            order.append(('takeover', contact, paused))
            return orig_pause(contact, paused)

        def track_delete(doctype, filters=None, **kwargs):
            order.append(('delete', doctype, (filters or {}).get('name')))
            return orig_delete(doctype, filters, **kwargs)

        def track_commit():
            order.append(('commit',))
            return orig_commit()

        self.takeover.side_effect = track_takeover
        self.site.db.delete.side_effect = track_delete
        self.site.db.commit.side_effect = track_commit

        coordination.end_claim(CON, claim)

        self.assertEqual(order, [('takeover', CON, 0), ('delete', coordination.CLAIM_DOCTYPE, CON), ('commit',)])
        self.assertEqual(self.site.committed_contacts[CON]['automation_paused'], 0)
        self.assertNotIn(CON, self.site.committed_claim_rows)

    def test_end_claim_keeps_claim_row_when_takeover_fails_transiently(self):
        registry.call('chat_claim', {'contact': CON, 'minutes': 1})
        claim = coordination.read_claim(CON)
        self.takeover.side_effect = RuntimeError('lock wait timeout')
        with self.assertRaises(RuntimeError):
            coordination.end_claim(CON, claim)
        self.assertIn(CON, self.site.claim_rows)
        self.assertEqual(self.site.contact['automation_paused'], 1)

    def test_end_claim_without_commit_participates_in_enclosing_transaction_and_rolls_back_atomically(self):
        registry.call('chat_claim', {'contact': CON, 'minutes': 1})
        claim = coordination.read_claim(CON)

        coordination.end_claim(CON, claim, commit=False)
        # In the uncommitted working transaction both changes are staged; committed snapshot still holds both.
        self.assertEqual(self.site.contact['automation_paused'], 0)
        self.assertNotIn(CON, self.site.claim_rows)
        self.assertEqual(self.site.committed_contacts[CON]['automation_paused'], 1)
        self.assertIn(CON, self.site.committed_claim_rows)

        # Rolling back the enclosing transaction restores BOTH automation_paused=1 and the claim row atomically.
        self.site.db.rollback()
        self.assertEqual(self.site.contact['automation_paused'], 1)
        self.assertIn(CON, self.site.claim_rows)

        # Committing the enclosing transaction persists BOTH automation_paused=0 and claim deletion atomically.
        coordination.end_claim(CON, claim, commit=False)
        self.site.db.commit()
        self.assertEqual(self.site.committed_contacts[CON]['automation_paused'], 0)
        self.assertNotIn(CON, self.site.committed_claim_rows)

    def test_reap_expired_claims_releases_expired_keeps_active_and_never_touches_manual_takeover(self):
        other = 'RELAY-CON-0000000002'
        manual = 'RELAY-CON-0000000003'
        self.site.contacts = {
            CON: {'automation_paused': 1, 'automation_generation': 5},
            other: {'automation_paused': 1, 'automation_generation': 8},
            manual: {'automation_paused': 1, 'automation_generation': 2},
        }
        self.site.committed_contacts = copy.deepcopy(self.site.contacts)

        self.site.insert_claim(CON, paused_generation=5, until=time.time() - 10)
        self.site.insert_claim(other, paused_generation=8, until=time.time() + 300)
        # `manual` has automation_paused=1 with NO Relay Chat Claim row (human staff takeover).

        reaped = coordination.reap_expired_claims()

        self.assertEqual(reaped, 1)
        self.assertNotIn(CON, self.site.committed_claim_rows)
        self.assertIn(other, self.site.committed_claim_rows)
        self.assertEqual(self.site.committed_contacts[CON]['automation_paused'], 0)
        self.assertEqual(self.site.committed_contacts[other]['automation_paused'], 1)
        self.assertEqual(self.site.committed_contacts[manual]['automation_paused'], 1)
        self.takeover.assert_called_once_with(CON, 0)

    def test_reap_expired_claims_skips_locked_and_isolates_failures(self):
        other = 'RELAY-CON-0000000002'
        self.site.contacts[other] = {'automation_paused': 1, 'automation_generation': 4}
        self.site.committed_contacts = copy.deepcopy(self.site.contacts)
        self.site.insert_claim(CON, paused_generation=4, until=time.time() - 5)
        self.site.insert_claim(other, paused_generation=4, until=time.time() - 5)
        # Lock CON so reaper skips it without blocking, and fail takeover on `other` to verify error isolation.
        held = self.site.lock('relay-lock:relay-mcp-chat:' + CON)
        held.acquire()
        self.takeover.side_effect = RuntimeError('db busy')
        try:
            reaped = coordination.reap_expired_claims()
        finally:
            held.release()
        self.assertEqual(reaped, 0)
        self.assertIn(CON, self.site.committed_claim_rows)
        self.assertIn(other, self.site.committed_claim_rows)
        self.site.db.rollback.assert_called_once()
        self.site.log_error.assert_called_once()

    def test_expired_claim_during_hand_over_resumes_automation_instead_of_locking_out(self):
        from relay_core.ai import hand_over
        registry.call('chat_claim', {'contact': CON, 'minutes': 1})
        self.site.claim_rows[CON]['until_epoch'] = time.time() - 10
        self.site.committed_claim_rows[CON]['until_epoch'] = self.site.claim_rows[CON]['until_epoch']
        with patch.object(hand_over, 'frappe', self.site):
            self.assertFalse(hand_over.is_taken_over(CON))
            self.assertEqual(self.site.contact['automation_paused'], 0)
            # Pending until the enclosing hand-over transaction commits.
            self.assertIn(CON, self.site.committed_claim_rows)
            self.site.db.commit()
            self.assertEqual(self.site.committed_contacts[CON]['automation_paused'], 0)
            self.assertNotIn(CON, self.site.committed_claim_rows)
            # Human staff takeover (paused with no claim) still blocks hand-over.
            self.pause(CON, 1)
            self.site._commit()
            self.assertTrue(hand_over.is_taken_over(CON))

    def test_an_already_paused_chat_stays_paused_after_release(self):
        self.site.contact['automation_paused'] = 1
        self.site._commit()
        registry.call('chat_claim', {'contact': CON, 'minutes': 3})
        registry.call('chat_release', {'contact': CON})
        self.takeover.assert_not_called()
        self.assertEqual(self.site.committed_contacts[CON]['automation_paused'], 1)

    def test_a_send_of_a_flow_or_the_relay_ai_is_automation_whoever_it_runs_as(self):
        for payload, via in (({'flow_run': {'name': 'RELAY-FR-1'}}, 'automation'), ({'automation_run': 'RUN-1'}, 'automation'),
                             ({'automation_run': None, 'flow_run': None}, 'staff')):
            send = Row(name='RELAY-MA-1', owner='runner@x.test', payload=json.dumps(payload))
            self.assertEqual(coordination.describe(send, {})['via'], via, payload)

    def test_cursor_returns_replies_of_other_actors(self):
        cursor = registry.call('changes_since', {})['structuredContent']['cursor']
        self.assertEqual(cursor, 'RELAY-MSG-0000000001')
        self.reply('agent-a@x.test', 'From agent A')
        self.site.set_user('staff@x.test')
        self.site.send('From staff')
        self.site.messages.append(Row(name='RELAY-MSG-0000000004', relay_contact=CON, direction='Incoming', content='Thanks'))
        self.site.set_user('agent-b@x.test')
        page = registry.call('changes_since', {'cursor': cursor})['structuredContent']
        actors = [(event['type'], event.get('sent_by'), event.get('via')) for event in page['events']]
        self.assertEqual(actors, [('reply', 'agent-a@x.test', 'mcp'), ('reply', 'staff@x.test', 'staff'), ('inbound', None, None)])
        self.assertEqual(page['cursor'], 'RELAY-MSG-0000000004')

    def test_sends_are_audited_with_actor_client_and_response_time(self):
        self.reply('agent-a@x.test', 'Logged')
        log = self.site.logs[0]
        details = json.loads(log['content'])
        self.assertEqual((log['subject'], log['user'], log['reference_name'], log['link_name']),
                         ('MCP chat_send_text', 'agent-a@x.test', CON, 'RELAY-MA-0000000001'))
        self.assertEqual((details['client'], details['message']), ('agent-a', 'RELAY-MSG-0000000002'))
        self.assertGreater(details['response_seconds'], 0)

    def test_a_repeated_request_key_creates_once_and_returns_the_first_result(self):
        save = Mock(side_effect=lambda values, name: {'name': f'RELAY-KB-{save.call_count:010d}'})
        values = {'title': 'Returns', 'instructions': 'Accept returns within 7 days.'}
        with patch('relay_core.ai_features.is_enabled', return_value=True), patch('relay_core.ai.knowledge.save', save):
            first = registry.call('knowledge_save', {'values': values, 'request_key': KEY})
            again = registry.call('knowledge_save', {'values': values, 'request_key': KEY})
            other = registry.call('knowledge_save', {'values': dict(values, title='Other'), 'request_key': KEY})
            self.site.set_user('agent-b@x.test')
            own = registry.call('knowledge_save', {'values': values, 'request_key': KEY})
        self.assertEqual(again['structuredContent'], first['structuredContent'])
        self.assertIn('different content', other['content'][0]['text'])
        self.assertEqual(own['structuredContent']['name'], 'RELAY-KB-0000000002')
        self.assertEqual(save.call_count, 2)
        self.assertEqual([log['subject'] for log in self.site.logs], ['MCP knowledge_save'] * 2)


if __name__ == '__main__':
    unittest.main()
