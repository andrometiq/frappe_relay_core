"""Unit tests for composite business_inbox.open, realtime reader caching & coalescing,
relay_chats atomic upsert, multipart uploads, and handoff 24h closed-window guard."""
import base64
import datetime
import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import frappe
from frappe import _dict

from relay_core import attachments, business_inbox, hooks, messaging, realtime, relay_chats
from relay_core.ai import handoff
from site_file_limit import use_relay_file_limit
from test_contact_primary import fake_frappe


def setUpModule():
    use_relay_file_limit()


class ActiveThreadSelectionTests(unittest.TestCase):
    def test_explicit_thread_beats_unread_and_newest(self):
        t1 = {'key': 'R1|CH-WA|911', 'unread': 0, 'last_at': datetime.datetime(2026, 11, 1, 9, 0), 'last_message': 'M1'}
        t2 = {'key': 'R1|CH-WA|922', 'unread': 3, 'last_at': datetime.datetime(2026, 11, 1, 10, 0), 'last_message': 'M2'}
        t3 = {'key': 'R1|CH-MAIL|a@b', 'unread': 0, 'last_at': datetime.datetime(2026, 11, 1, 12, 0), 'last_message': 'M3'}
        self.assertEqual(business_inbox._select_active_thread([t1, t2, t3], 'R1|CH-WA|911'), t1)
        self.assertEqual(business_inbox._select_active_thread([t1, t2, t3], 'invalid-key'), t2)
        self.assertEqual(business_inbox._select_active_thread([t1, t3], None), t3)
        self.assertIsNone(business_inbox._select_active_thread([], None))

    def test_newest_unread_wins_when_multiple_threads_have_unread(self):
        older_unread = {'key': 'R1|CH-1|1', 'unread': 5, 'last_at': datetime.datetime(2026, 11, 1, 8, 0), 'last_message': 'M1'}
        newer_unread = {'key': 'R1|CH-2|2', 'unread': 1, 'last_at': datetime.datetime(2026, 11, 1, 11, 0), 'last_message': 'M9'}
        newest_read = {'key': 'R1|CH-3|3', 'unread': 0, 'last_at': datetime.datetime(2026, 11, 1, 15, 0), 'last_message': 'M10'}
        self.assertEqual(business_inbox._select_active_thread([older_unread, newer_unread, newest_read]), newer_unread)


class BusinessInboxOpenTests(unittest.TestCase):
    def test_open_validates_inputs(self):
        fake = fake_frappe()
        with patch.object(business_inbox, 'frappe', fake), patch.object(business_inbox, 'check_type'):
            with self.assertRaises(ValueError):
                business_inbox.open('Customer', '')
            with self.assertRaises(ValueError):
                business_inbox.open('Customer', 'C1', limit=0)
            with self.assertRaises(ValueError):
                business_inbox.open('Customer', 'C1', limit=101)
            with self.assertRaises(ValueError):
                business_inbox.open('Customer', 'C1', thread='bad\nthread')

    def test_open_with_no_linked_contacts_returns_complete_empty_shape(self):
        fake = fake_frappe()
        fake.session = _dict(user='Administrator')
        fake.conf = _dict(relay_hub_account='acct-1')
        fake.db.get_single_value = Mock(return_value='acct-1')
        fake.db.sql = None
        fake.get_list = Mock(return_value=[])
        fake.get_all = Mock(return_value=[])
        with patch.object(business_inbox, 'frappe', fake), \
                patch.object(business_inbox, 'check_type') as chk, \
                patch.object(business_inbox, 'business_record', return_value=_dict(name='C1', customer_name='Acme')) as rec, \
                patch('relay_core.business_groups.configuration', return_value=[]), \
                patch('relay_core.business_groups.title_field', return_value='customer_name'), \
                patch('relay_core.business_types.profile_fetch_fields', return_value=[]), \
                patch('relay_core.business_types.profile', return_value=[]), \
                patch('relay_core.business_types.type_label', return_value='Customer'), \
                patch('relay_core.record_panel.get_record_panel', return_value={'kpis': [], 'cards': [], 'actions': []}), \
                patch.object(business_inbox, '_linked_contacts', return_value=[]), \
                patch.object(business_inbox, '_open_pending', return_value={'items': [], 'next': None}):
            result = business_inbox.open('Customer', 'C1')

        chk.assert_called_once_with('Customer')
        rec.assert_called_once()
        self.assertEqual(
            set(result.keys()),
            {'context', 'contacts', 'threads', 'active_thread', 'messages', 'comments', 'pending', 'reply_window', 'readers'},
        )
        self.assertEqual(result['context']['name'], 'C1')
        self.assertEqual(result['contacts'], {'items': [], 'has_more': False})
        self.assertEqual(result['threads'], {'items': []})
        self.assertIsNone(result['active_thread'])
        self.assertEqual(result['messages'], {'items': [], 'has_more': False, 'ingestion_cursor': 'RELAY-MSG-0000000000', 'first': None, 'last': None})
        self.assertEqual(result['comments'], {'items': [], 'more': False, 'before': None})
        self.assertEqual(result['pending'], {'items': [], 'next': None})
        self.assertIsNone(result['reply_window'])
        self.assertEqual(result['readers'], {'readers': [], 'more': False})

    def test_open_reply_window_returns_none_for_non_whatsapp_thread(self):
        email_thread = {'provider': 'Email', 'channel': 'CH-MAIL', 'relay_contact': 'R1', 'endpoint': 'a@b.test'}
        self.assertIsNone(business_inbox._open_reply_window(email_thread, [], {}, 'acct-1', {}))
        self.assertIsNone(business_inbox._open_reply_window(None, [], {}, 'acct-1', {}))


class RealtimeCacheAndCoalesceTests(unittest.TestCase):
    def _fake_site(self):
        store = {}
        commit_cbs = []
        rollback_cbs = []

        class FakeCache:
            def get_value(self, key):
                return store.get(key)

            def set_value(self, key, value, expires_in_sec=None):
                store[key] = value

            def delete_keys(self, pattern):
                prefix = pattern.rstrip('*')
                for k in list(store):
                    if k.startswith(prefix):
                        del store[k]

        cache = FakeCache()
        local = SimpleNamespace(site='test.local')
        db = SimpleNamespace(
            after_commit=SimpleNamespace(add=commit_cbs.append),
            after_rollback=SimpleNamespace(add=rollback_cbs.append),
        )
        fake = SimpleNamespace(
            local=local,
            cache=cache,
            db=db,
            get_all=Mock(return_value=['agent@example.com']),
            publish_realtime=Mock(),
        )
        return fake, store, commit_cbs, rollback_cbs

    def test_eligible_users_cached_in_local_and_redis_and_invalidated_on_clear(self):
        fake, store, _, _ = self._fake_site()
        with patch.object(realtime, 'frappe', fake), \
                patch('frappe.permissions.get_doctype_roles', return_value=['Relay Communication User']):
            u1 = realtime.eligible_users('Relay Message')
            u2 = realtime.eligible_users('Relay Message')
            self.assertEqual(u1, ['Administrator', 'agent@example.com'])
            self.assertEqual(u2, u1)
            self.assertEqual(fake.get_all.call_count, 1)
            self.assertIn('relay:realtime_readers:Relay Message:read', store)

            # New request (cleared local) still hits Redis without querying tabHas Role
            fake.local._relay_realtime_readers.clear()
            u3 = realtime.eligible_users('Relay Message')
            self.assertEqual(u3, u1)
            self.assertEqual(fake.get_all.call_count, 1)

            # Invalidation clears both local and Redis so next call queries DB again
            realtime.clear_readers_cache()
            self.assertEqual(store, {})
            fake.get_all.return_value = ['agent@example.com', 'new@example.com']
            u4 = realtime.eligible_users('Relay Message')
            self.assertEqual(u4, ['Administrator', 'agent@example.com', 'new@example.com'])
            self.assertEqual(fake.get_all.call_count, 2)

    def test_duplicate_payload_free_invalidations_coalesce_within_transaction_and_reset_on_commit(self):
        fake, _, commit_cbs, _ = self._fake_site()
        with patch.object(realtime, 'frappe', fake), \
                patch('frappe.permissions.get_doctype_roles', return_value=['Relay Communication User']):
            realtime.readers_changed({'kind': 'tickets'}, 'Relay Ticket')
            realtime.readers_changed({'kind': 'tickets'}, 'Relay Ticket')
            realtime.readers_changed({'kind': 'tickets'}, 'Relay Ticket')
            # Only published once (2 users: Administrator + agent)
            self.assertEqual(fake.publish_realtime.call_count, 2)

            # Events with distinct change keys are NOT coalesced
            realtime.readers_changed({'kind': 'messages', 'change': 'c1'}, 'Relay Message')
            realtime.readers_changed({'kind': 'messages', 'change': 'c2'}, 'Relay Message')
            self.assertEqual(fake.publish_realtime.call_count, 6)

            # Simulate transaction commit -> coalescing resets for next transaction
            for cb in list(commit_cbs):
                cb()
            commit_cbs.clear()
            realtime.readers_changed({'kind': 'tickets'}, 'Relay Ticket')
            self.assertEqual(fake.publish_realtime.call_count, 8)

    def test_hooks_register_cache_invalidation_without_breaking_user_on_trash(self):
        self.assertEqual(hooks.doc_events['User']['on_trash'], 'relay_core.user_profiles.on_user_trash')
        self.assertEqual(hooks.doc_events['User']['on_update'], 'relay_core.realtime.clear_readers_cache')
        self.assertEqual(hooks.doc_events['User']['after_insert'], 'relay_core.realtime.clear_readers_cache')
        self.assertEqual(hooks.doc_events['Has Role']['on_update'], 'relay_core.realtime.clear_readers_cache')
        self.assertEqual(hooks.doc_events['Has Role']['on_trash'], 'relay_core.realtime.clear_readers_cache')


class MultipartUploadTests(unittest.TestCase):
    def _boundary(self, files=None, existing=None):
        def reject(message, *args):
            raise ValueError(message, *args)

        saved = SimpleNamespace(name='FILE-NEW')
        req = SimpleNamespace(files=files or {})
        boundary = SimpleNamespace(
            request=req,
            db=SimpleNamespace(get_value=Mock(return_value=existing)),
            throw=reject,
        )
        return boundary, saved

    def test_attachments_upload_streams_multipart_file_without_base64(self):
        raw = b'\x89PNG\r\n\x1a\nfake-image-bytes'
        uploaded_file = SimpleNamespace(filename='invoice.png', stream=io.BytesIO(raw))
        boundary, saved = self._boundary(files={'file': uploaded_file})
        source = SimpleNamespace(name='RELAY-MSG-0000000001')
        channel = SimpleNamespace(channel='WhatsApp', name='RELAY-CH-1')

        with patch.object(attachments, 'frappe', boundary), \
                patch.object(attachments.messaging, 'readable_source', return_value=(source, channel, {})), \
                patch.object(attachments, 'save_attachment', return_value=saved) as save_mock:
            res = attachments.upload(source.name)

        self.assertEqual(res, {'name': 'FILE-NEW', 'filename': 'invoice.png', 'size': len(raw)})
        save_mock.assert_called_once_with('invoice.png', raw, source.name)

    def test_attachments_upload_keeps_content_base64_fallback(self):
        raw = b'hello-pdf-bytes'
        boundary, saved = self._boundary(files={})
        source = SimpleNamespace(name='RELAY-MSG-0000000002')
        channel = SimpleNamespace(channel='Email', name='RELAY-CH-2')

        with patch.object(attachments, 'frappe', boundary), \
                patch.object(attachments.messaging, 'readable_source', return_value=(source, channel, {})), \
                patch.object(attachments, 'save_attachment', return_value=saved) as save_mock:
            res = attachments.upload(source.name, 'quote.pdf', base64.b64encode(raw).decode())

        self.assertEqual(res, {'name': 'FILE-NEW', 'filename': 'quote.pdf', 'size': len(raw)})
        save_mock.assert_called_once_with('quote.pdf', raw, source.name)

    def test_attachments_upload_rejects_empty_oversized_and_unsafe_multipart(self):
        source = SimpleNamespace(name='RELAY-MSG-0000000003')
        channel = SimpleNamespace(channel='WhatsApp', name='RELAY-CH-1')

        # Empty file
        boundary, _ = self._boundary(files={'file': SimpleNamespace(filename='empty.pdf', stream=io.BytesIO(b''))})
        with patch.object(attachments, 'frappe', boundary), \
                patch.object(attachments.messaging, 'readable_source', return_value=(source, channel, {})):
            with self.assertRaises(ValueError):
                attachments.upload(source.name)

        # Oversized file (reads at most limit + 1)
        boundary, _ = self._boundary(files={'file': SimpleNamespace(filename='huge.bin', stream=io.BytesIO(b'x' * 2048))})
        with patch.object(attachments, 'frappe', boundary), \
                patch.object(attachments.messaging, 'readable_source', return_value=(source, channel, {})), \
                patch.object(attachments.file_limits, 'get_max_bytes', return_value=1024):
            with self.assertRaises(ValueError):
                attachments.upload(source.name)

        # Unsafe filename with path traversal
        boundary, _ = self._boundary(files={'file': SimpleNamespace(filename='ok.pdf', stream=io.BytesIO(b'abc'))})
        with patch.object(attachments, 'frappe', boundary), \
                patch.object(attachments.messaging, 'readable_source', return_value=(source, channel, {})):
            with self.assertRaises(ValueError):
                attachments.upload(source.name, filename='../evil.pdf')

    def test_messaging_send_media_delegates_multipart_upload_and_send(self):
        with patch('relay_core.attachments.upload', return_value={'name': 'FILE-7', 'filename': 'pic.jpg', 'size': 12}) as up, \
                patch.object(messaging, 'send', return_value={'action': 'MA-1', 'status': 'Submitted'}) as snd:
            result = messaging.send_media('RELAY-MSG-0000000001', 'photo', 'req-key-1', caption='Look')
        up.assert_called_once_with('RELAY-MSG-0000000001', filename=None, content_base64=None)
        snd.assert_called_once_with(
            'RELAY-MSG-0000000001', 'photo', {'attachment': 'FILE-7', 'caption': 'Look'},
            'req-key-1', quote=1, channels=None, via=None,
        )
        self.assertEqual(result['status'], 'Submitted')

    def test_messaging_send_media_rejects_invalid_kind(self):
        fake = fake_frappe()
        with patch.object(messaging, 'frappe', fake):
            with self.assertRaises(ValueError):
                messaging.send_media('RELAY-MSG-0000000001', 'text', 'req-key-1')


class HandoffClosedWindowGuardTests(unittest.TestCase):
    def test_acknowledge_catches_closed_24h_validation_error_gracefully(self):
        run = _dict(
            name='RUN-1',
            status='Handoff',
            message='RELAY-MSG-0000000001',
            decision=json.dumps({'handoff_notice': 'Pending', 'notice_user': 'agent@example.com'}),
        )
        logger = Mock()
        fake = SimpleNamespace(
            ValidationError=frappe.ValidationError,
            PermissionError=frappe.PermissionError,
            get_doc=Mock(return_value=_dict(name='RELAY-MSG-0000000001')),
            clear_messages=Mock(),
            logger=Mock(return_value=logger),
            log_error=Mock(),
            db=SimpleNamespace(commit=Mock()),
        )

        class _AsUser:
            def __init__(self, user):
                self.user = user
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        saved = []
        with patch.object(handoff, 'frappe', fake), \
                patch('relay_core.automation.service.lock_run', return_value=run), \
                patch('relay_core.ai.tools.as_user', _AsUser), \
                patch.object(handoff, 'notice_scope'), \
                patch.object(handoff, 'acknowledgement', return_value='Passing to team'), \
                patch('relay_core.ai.service.send_reply', side_effect=frappe.ValidationError('The WhatsApp reply window is closed. Choose an approved template to continue.')), \
                patch.object(handoff, 'internal_save', side_effect=lambda doc: saved.append(json.loads(doc.decision))):
            handoff.acknowledge('RUN-1')

        # No crash, no Error Log spam, clean warning logged, status marked Blocked and committed!
        fake.log_error.assert_not_called()
        fake.clear_messages.assert_called_once()
        logger.warning.assert_called_once()
        self.assertEqual(saved[-1]['handoff_notice'], 'Blocked')
        fake.db.commit.assert_called_once()


class RelayChatPostgresSqlTests(unittest.TestCase):
    def test_postgres_branch_uses_on_conflict_do_update(self):
        fake = SimpleNamespace(
            conf=_dict(db_type='postgres'),
            session=_dict(user='Administrator'),
            utils=SimpleNamespace(get_datetime=frappe.utils.get_datetime, now_datetime=lambda: datetime.datetime(2026, 12, 1, 10, 0)),
            generate_hash=lambda length=12: 'abc123def456',
            db=SimpleNamespace(sql=Mock(), get_value=Mock(return_value='Acme')),
        )
        msg = _dict(name='RELAY-MSG-0000000005', relay_contact='R1', channel='CH-1', direction='Incoming',
                    sent_at=datetime.datetime(2026, 12, 1, 10, 0), creation=datetime.datetime(2026, 12, 1, 10, 0),
                    business_doctype='Customer', business_name='C1')
        with patch.object(relay_chats, 'frappe', fake), \
                patch('relay_core.business_groups.title_field', return_value='customer_name'), \
                patch('relay_core.inbox.directory_preview', return_value='Hi'):
            relay_chats.on_message(msg)
        sql = fake.db.sql.call_args.args[0]
        self.assertIn('ON CONFLICT (business_doctype, business_name) DO UPDATE SET', sql)
        self.assertIn('unread_count = COALESCE("tabRelay Chat".unread_count, 0) + 1', sql)


if __name__ == '__main__':
    unittest.main()
