"""Bulk campaign sheet parsing, Hub push batching, update contract and reply links."""
import csv
import hashlib
import hmac
import json
import os
import tempfile
import time
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch
import frappe
from frappe import _dict
from relay_core import bulk_campaigns, bulk_sheet, bulk_updates, campaign_drafts, inbound, locks
from relay_core.hub import HubError


def setUpModule():
    # One-number sites name no Hub channel; the channel choice has its own tests.
    patcher = patch('relay_core.bulk_campaigns.hub_arguments', side_effect=lambda channel, arguments: arguments)
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)

NAMED = {'name': 'winter_offer', 'language': 'en', 'parameter_format': 'NAMED', 'components': [
    {'type': 'HEADER', 'format': 'IMAGE'},
    {'type': 'BODY', 'text': 'Hi {{customer_name}}, {{discount}} off. Again {{customer_name}}'},
    {'type': 'BUTTONS', 'buttons': [{'type': 'URL', 'text': 'Shop', 'url': 'https://shop.example/{{1}}'},
                                    {'type': 'QUICK_REPLY', 'text': 'Stop'}]}]}
POSITIONAL = {'name': 'notice', 'language': 'en_US', 'components': [
    {'type': 'HEADER', 'format': 'TEXT', 'text': 'Hello {{1}}'}, {'type': 'BODY', 'text': '{{2}} and {{1}}'}]}


class SheetTests(unittest.TestCase):
    def test_template_fields_cover_media_named_positional_and_buttons(self):
        self.assertEqual([f['key'] for f in bulk_sheet.template_fields(NAMED)],
                         ['header_media', 'body:customer_name', 'body:discount', 'button:0'])
        self.assertEqual([f['key'] for f in bulk_sheet.template_fields(POSITIONAL)], ['header:1', 'body:1', 'body:2'])

    def test_components_follow_meta_shape(self):
        fields = bulk_sheet.template_fields(NAMED)
        values = {'header_media': 'https://cdn.example/a.jpg', 'body:customer_name': 'Asha',
                  'body:discount': '20%', 'button:0': 'winter'}
        self.assertEqual(bulk_sheet.build_components(fields, values), [
            {'type': 'header', 'parameters': [{'type': 'image', 'image': {'link': 'https://cdn.example/a.jpg'}}]},
            {'type': 'body', 'parameters': [{'type': 'text', 'text': 'Asha', 'parameter_name': 'customer_name'},
                                            {'type': 'text', 'text': '20%', 'parameter_name': 'discount'}]},
            {'type': 'button', 'sub_type': 'url', 'index': '0', 'parameters': [{'type': 'text', 'text': 'winter'}]}])

    def test_coupon_buttons_are_filled_and_unsupported_parts_refused(self):
        coupon = {'components': [{'type': 'BODY', 'text': 'Your code'},
                                 {'type': 'BUTTONS', 'buttons': [{'type': 'COPY_CODE', 'example': 'SAVE10'}]}]}
        fields = bulk_sheet.template_fields(coupon)
        self.assertEqual(fields, [{'key': 'button:0', 'label': 'Button coupon code', 'component': 'button',
                                   'index': 0, 'sub_type': 'copy_code'}])
        self.assertEqual(bulk_sheet.build_components(fields, {'button:0': 'SAVE10'}), [
            {'type': 'button', 'sub_type': 'copy_code', 'index': '0', 'parameters': [{'type': 'coupon_code', 'coupon_code': 'SAVE10'}]}])
        refused = {'OTP buttons': {'type': 'BUTTONS', 'buttons': [{'type': 'OTP', 'otp_type': 'COPY_CODE'}]},
                   'location header': {'type': 'HEADER', 'format': 'LOCATION'},
                   'carousel templates': {'type': 'CAROUSEL', 'cards': []}}
        for message, component in refused.items():
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                bulk_sheet.template_fields({'components': [component]})

    def test_create_refuses_unsupported_templates_with_the_reason(self):
        hub = Mock()
        hub.execute.return_value = {'data': [{'name': 'login_code', 'language': 'en', 'status': 'APPROVED',
                                              'components': [{'type': 'BUTTONS', 'buttons': [{'type': 'OTP'}]}]}]}
        def throw(message):
            raise frappe.ValidationError(message)
        fake = SimpleNamespace(db=Mock(exists=Mock(return_value=False)), utils=frappe.utils, throw=throw)
        with patch.object(bulk_campaigns, 'require_access'), patch.object(bulk_campaigns, 'campaign_channel', return_value='WA'), \
                patch.object(bulk_campaigns, 'frappe', fake), patch.object(campaign_drafts, 'frappe', fake), \
                patch.object(campaign_drafts, 'keep'), \
                patch.object(bulk_campaigns.whatsapp, 'checked_client', return_value=(hub, {})), \
                patch('relay_core.whatsapp_templates.overlay', side_effect=lambda page: page):
            with self.assertRaisesRegex(frappe.ValidationError, 'OTP buttons'):
                bulk_campaigns.create('Login codes', 'login_code', 'en')

    def test_sheet_numbers_use_the_shared_phone_helper(self):
        for value in ('98765 43210', '+91 98765-43210', '09876543210', '(+91) 98765 43210',
                      '91-9876543210', '9876543210', '919876543210.0', '919876543210.000',
                      9876543210, 919876543210.0):
            with self.subTest(value=value):
                self.assertEqual(bulk_sheet.sheet_phone(value, 'IN'), '919876543210')
        self.assertEqual(bulk_sheet.sheet_phone('+91 98765-43210', ''), '919876543210')
        self.assertEqual(bulk_sheet.sheet_phone('0091 9876543210', ''), '919876543210')
        self.assertEqual(bulk_sheet.sheet_phone('2025550123', 'US'), '12025550123')  # Fixed line or mobile.
        for bad in ('', '12345', 'call me', '9876543210'):
            self.assertIsNone(bulk_sheet.sheet_phone(bad, ''))

    def test_sheet_rejects_invalid_landline_and_inexact_excel_numbers(self):
        mapping = {'phone': 'Mobile', 'fields': {}, 'fixed': {}}
        for value in ('9199999787611', '1234567890', '914423456789', '+44 20 7946 0958', 'NaN', 'Infinity'):
            with self.subTest(value=value):
                self.assertIsNone(bulk_sheet.sheet_phone(value, 'IN'))
                self.assertEqual(bulk_sheet.prepare_row({'Mobile': value}, mapping, [], 'IN'),
                                 (None, None, 'Invalid phone number'))

    def test_sheet_rejects_excel_scientific_numbers_with_a_row_error(self):
        mapping = {'phone': 'Mobile', 'fields': {}, 'fixed': {}}
        for value in ('9.19877E+11', '9.19876543210E+11', '9.19876543210000e+11', '9.198765432101E+10',
                      '9.19876543210E+999999', '9.19876543210E-999999', '-9.19876543210E+11', ' 9.19877e11 '):
            with self.subTest(value=value):
                self.assertIsNone(bulk_sheet.sheet_phone(value, 'IN'))
                self.assertEqual(bulk_sheet.prepare_row({'Mobile': value}, mapping, [], 'IN'),
                                 (None, None, bulk_sheet.SCIENTIFIC_PHONE))
        self.assertEqual(bulk_campaigns.friendly_reason(bulk_sheet.SCIENTIFIC_PHONE), bulk_sheet.SCIENTIFIC_PHONE)

    def write(self, suffix, rows):
        handle, path = tempfile.mkstemp(suffix=suffix)
        os.close(handle)
        self.addCleanup(os.unlink, path)
        if suffix == '.csv':
            with open(path, 'w', newline='') as out:
                csv.writer(out).writerows(rows)
        else:
            from openpyxl import Workbook
            book = Workbook(write_only=True)
            sheet = book.create_sheet()
            for row in rows:
                sheet.append(row)
            book.save(path)
        return path

    def test_csv_and_xlsx_stream_with_row_numbers_and_skip_blank_rows(self):
        rows = [['Mobile', 'Customer Name', 'Image'], ['9876543210', 'Asha', 'https://cdn.example/a.jpg'],
                [None, None, None], [9876543211, 'Ravi', '']]
        for suffix in ('.csv', '.xlsx'):
            found = list(bulk_sheet.read_rows(self.write(suffix, rows)))
            self.assertEqual([number for number, _ in found], [2, 4])
            self.assertEqual(found[1][1]['Mobile'], '9876543211')
        with self.assertRaises(ValueError):
            list(bulk_sheet.read_rows(self.write('.csv', [['Mobile', 'Mobile'], ['1', '2']])))
        with self.assertRaises(ValueError):
            list(bulk_sheet.read_rows('/tmp/people.txt'))

    def test_mapping_suggestion_validation_and_row_problems(self):
        fields = bulk_sheet.template_fields(NAMED)
        header = ['Mobile', 'Customer_Name', 'Discount', 'Image', 'Code']
        suggested = bulk_sheet.suggest(header, fields)
        self.assertEqual(suggested['phone'], 'Mobile')
        self.assertEqual(suggested['fields']['body:customer_name'], 'Customer_Name')
        with self.assertRaises(ValueError):
            bulk_sheet.check_mapping(suggested, header, fields)  # button value is missing
        mapping = bulk_sheet.check_mapping(dict(suggested, fixed={'button:0': 'winter'}, extra=['Code']), header, fields)
        with self.assertRaises(ValueError):
            bulk_sheet.check_mapping(dict(mapping, fixed={'header_media': 'http://insecure.example/a.jpg'},
                                          fields={k: v for k, v in mapping['fields'].items() if k != 'header_media'}), header, fields)
        row = {'Mobile': '9876543210', 'Customer_Name': 'Asha', 'Discount': '20%', 'Image': 'https://cdn.example/a.jpg', 'Code': 'C1'}
        destination, values, problem = bulk_sheet.prepare_row(row, mapping, fields, 'IN')
        self.assertEqual((destination, problem), ('919876543210', None))
        self.assertEqual(values, {'values': {'header_media': 'https://cdn.example/a.jpg', 'body:customer_name': 'Asha',
                                             'body:discount': '20%', 'button:0': 'winter'}, 'extra': {'Code': 'C1'}})
        self.assertEqual(bulk_sheet.prepare_row(dict(row, Mobile='12'), mapping, fields, 'IN')[2], 'Invalid phone number')
        self.assertEqual(bulk_sheet.prepare_row(dict(row, Discount=''), mapping, fields, 'IN')[2], 'Missing Body value discount')
        self.assertIn('HTTPS', bulk_sheet.prepare_row(dict(row, Image='ftp://x/a.jpg'), mapping, fields, 'IN')[2])


class MappingTests(unittest.TestCase):
    def test_positional_values_take_the_columns_other_than_the_phone_column_in_order(self):
        header = ['Name', 'Mobile', 'Offer', 'City']
        mapping = bulk_sheet.suggest(header, bulk_sheet.template_fields(POSITIONAL))
        self.assertEqual(mapping['phone'], 'Mobile')
        self.assertEqual(mapping['fields'], {'header:1': 'Name', 'body:1': 'Offer', 'body:2': 'City'})

    def test_positional_values_skip_columns_named_for_other_values(self):
        template = dict(POSITIONAL, components=[{'type': 'HEADER', 'format': 'IMAGE'}, {'type': 'BODY', 'text': '{{1}} {{2}}'}])
        mapping = bulk_sheet.suggest(['Mobile', 'Image', 'Name', 'Offer'], bulk_sheet.template_fields(template))
        self.assertEqual(mapping['fields'], {'header_media': 'Image', 'body:1': 'Name', 'body:2': 'Offer'})

    def test_named_values_match_columns_with_the_same_name(self):
        mapping = bulk_sheet.suggest(['Discount', 'phone', 'customer_name', 'Picture'], bulk_sheet.template_fields(NAMED))
        self.assertEqual(mapping['phone'], 'phone')
        self.assertEqual(mapping['fields'], {'body:customer_name': 'customer_name', 'body:discount': 'Discount'})


class UpdateContractTests(unittest.TestCase):
    secret = 's' * 64
    row = {'id': 1, 'key': 'bulk-abc-2', 'state': 'submitted', 'message_id': 'wamid.one', 'status': 'delivered',
           'updated_at': '2026-10-25T10:00:00Z'}

    def check(self, rows, account='site-a', raw=None):
        raw = raw or json.dumps({'account': account, 'updates': rows}).encode()
        now = str(int(time.time()))
        signature = hmac.new(self.secret.encode(), now.encode() + b'.' + raw, hashlib.sha256).hexdigest()
        return inbound.validate_bulk_update_callback(raw, now, signature, self.secret, 'site-a')

    def test_accepts_full_batch_all_outbox_states_and_meta_errors(self):
        self.assertEqual(len(self.check([dict(self.row, id=i + 1) for i in range(500)])['updates']), 500)
        for state in inbound.BULK_STATES:
            self.check([dict(self.row, state=state, status='', message_id='')])
        failed = dict(self.row, status='failed', error={'code': 131049, 'title': 'Marketing cap', 'message': 'Not delivered'})
        self.assertEqual(self.check([failed])['updates'][0]['error']['code'], 131049)

    def test_rejects_malformed_rows(self):
        bad = [[], [dict(self.row, id=i + 1) for i in range(501)], [self.row, self.row], [dict(self.row, id=True)],
               [dict(self.row, key='bad key')], [dict(self.row, state='sent')], [dict(self.row, status='seen')],
               [dict(self.row, message_id='')], [dict(self.row, error={'code': -1})], [dict(self.row, extra=1)],
               [dict(self.row, error={'title': 'line\nbreak'})], [dict(self.row, error={'secret': 'x'})],
               [dict(self.row, updated_at='2026-10-25T10:00:00')], [{k: v for k, v in self.row.items() if k != 'status'}]]
        for rows in bad:
            with self.assertRaises(ValueError, msg=rows if len(rows) < 3 else len(rows)):
                self.check(rows)
        with self.assertRaises(ValueError):
            self.check([self.row], account='another-site')


# The site's clock in these tests; the database's own is never used.
CLOCK = SimpleNamespace(now_datetime=lambda: 'now', add_to_date=lambda date=None, **change: ('now', change))


class ApplyTests(unittest.TestCase):
    def test_status_mapping_rank_guard_and_reason(self):
        self.assertEqual(bulk_updates.target({'state': 'submitted', 'status': ''}), 'Sent')
        self.assertEqual(bulk_updates.target({'state': 'submitting', 'status': ''}), 'Queued')
        self.assertEqual(bulk_updates.target({'state': 'submitted', 'status': 'read'}), 'Read')
        self.assertEqual(bulk_updates.target({'state': 'rejected', 'status': ''}), 'Failed')
        self.assertNotIn('Delivered', bulk_updates.lower('Failed'))
        self.assertIn('Sent', bulk_updates.lower('Failed'))
        self.assertEqual(bulk_updates.lower('Queued'), ('Pending',))
        self.assertEqual(bulk_updates.reason({'code': 131026, 'title': 'Message undeliverable'}),
                         'Meta error 131026: Message undeliverable')

    def test_hub_uncertain_moves_a_queued_row_with_its_reason_and_lets_the_campaign_complete(self):
        """Uncertain ranked with Queued, so Hub's uncertain update left the row Queued and the campaign Running."""
        self.assertEqual(bulk_updates.lower('Uncertain'), ('Pending', 'Queued'))
        self.assertNotIn('Uncertain', bulk_updates.lower('Queued'))
        self.assertIn('Uncertain', bulk_updates.lower('Sent'))  # A later receipt still moves it on.
        db = Mock()
        fake = SimpleNamespace(db=db, get_all=Mock(return_value=['Poll']), utils=CLOCK)
        rows = [dict(UpdateContractTests.row, key='a', state='uncertain', status='', message_id='', error={'code': 131000}),
                dict(UpdateContractTests.row, id=2, key='b', state='uncertain', status='', message_id='')]
        with patch.object(bulk_updates, 'frappe', fake), patch.object(bulk_updates, 'changed') as changed, \
                patch.object(bulk_updates, 'connection_value', return_value='site-a'), patch('relay_core.bulk_timeline.apply'):
            bulk_updates.project_batch(_dict(name='event', account='site-a'), rows)
        statement, values = db.sql.call_args.args
        self.assertIn('r.reason=u.reason', statement)
        self.assertEqual(values, ('a', '', '1', 131000, 'Meta error 131000', 'b', '', '2', 0, bulk_updates.UNCONFIRMED,
                                  'Uncertain', 'now', ('Pending', 'Queued')))
        changed.assert_called_once_with('Poll')
        self.assertEqual(bulk_updates.tally([('Uncertain', 2, 0), ('Sent', 5, 0)])['queued'], 0)

    def test_tally_counts_reached_states_and_replies(self):
        counts = bulk_updates.tally([('Pending', 2, 0), ('Skipped', 3, 0), ('Sent', 4, 0), ('Read', 5, 2), ('Failed', 1, 0)])
        self.assertEqual(counts, {'total': 12, 'skipped': 3, 'queued': 2, 'sent': 9, 'delivered': 5, 'read': 5,
                                  'failed': 1, 'replied': 2})

    def test_project_batch_uses_sql_guards_updates_the_timeline_and_marks_each_campaign_once(self):
        db = Mock()
        fake = SimpleNamespace(db=db, get_all=Mock(return_value=['Winter launch']), utils=CLOCK)
        rows = [dict(UpdateContractTests.row, key='b'), dict(UpdateContractTests.row, id=2, key='a', state='rejected',
                status='', message_id='', error={'code': 132001, 'title': 'Template missing'})]
        with patch.object(bulk_updates, 'frappe', fake), patch.object(bulk_updates, 'changed') as changed, \
                patch.object(bulk_updates, 'connection_value', return_value='site-a'), \
                patch('relay_core.bulk_timeline.apply') as timeline:
            bulk_updates.project_batch(_dict(name='event', account='site-a'), rows)
            with self.assertRaises(ValueError):
                bulk_updates.project_batch(_dict(name='event', account='other'), rows)
        failed, delivered = [call.args for call in db.sql.call_args_list][:2]
        self.assertIn('r.error_code=u.code', failed[0])
        self.assertNotIn('error_code', delivered[0])
        self.assertEqual(failed[1], ('a', '', '2', 132001, 'Meta error 132001: Template missing', 'Failed', 'now',
                                     ('Pending', 'Queued', 'Uncertain', 'Cancelled', 'Sent')))
        self.assertEqual(delivered[1][:5], ('b', 'wamid.one', '1', 0, ''))
        self.assertEqual(delivered[1][-3:], ('Delivered', 'now', ('Pending', 'Queued', 'Uncertain', 'Cancelled', 'Sent', 'Failed')))
        self.assertEqual(timeline.call_args.args[0], [
            {'key': 'a', 'status': 'Failed', 'message_id': '', 'reason': 'Meta error 132001: Template missing'},
            {'key': 'b', 'status': 'Delivered', 'message_id': 'wamid.one', 'reason': ''}])
        changed.assert_called_once_with('Winter launch')

    def test_a_committed_change_enqueues_one_trailing_refresh_that_waits_out_the_throttle(self):
        cache, callbacks = FakeCache(), []
        db = SimpleNamespace(after_commit=SimpleNamespace(add=callbacks.append), commit=Mock())
        fake = SimpleNamespace(cache=cache, db=db, utils=frappe.utils, enqueue=Mock())
        with patch.object(bulk_updates, 'frappe', fake), patch.object(bulk_updates, 'recount', return_value={}) as recount, \
                patch.object(bulk_updates, 'publish') as publish, patch.object(bulk_updates.time, 'sleep') as sleep, \
                patch('relay_core.flows.campaign_runs.sync'), patch('relay_core.campaign_attention.store', return_value=4), \
                patch.object(bulk_updates.time, 'time', return_value=100.0):
            bulk_updates.changed('Winter launch')
            fake.enqueue.assert_not_called()  # Nothing before commit: a rollback leaves no mark.
            for callback in callbacks * 3:
                callback()
            self.assertEqual(fake.enqueue.call_count, 1)  # Later changes ride on the queued refresh.
            self.assertEqual(fake.enqueue.call_args.kwargs['queue'], 'long')  # Takes turns with send slices.
            bulk_updates.refresh('Winter launch')
            sleep.assert_not_called()
            self.assertFalse(cache.sismember(bulk_updates.DIRTY, 'Winter launch'))
            callbacks[0]()  # A change after the refresh took the mark gets its own refresh.
            self.assertEqual(fake.enqueue.call_count, 2)
            bulk_updates.refresh('Winter launch')
            sleep.assert_called_once_with(3.0)  # Inside PROGRESS_SECONDS: waits, then still publishes.
            bulk_updates.recover()
            self.assertEqual(fake.enqueue.call_count, 2)  # Nothing left marked.
        self.assertEqual((publish.call_count, recount.call_count), (2, 2))
        publish.assert_called_with('Winter launch', {'attention': 4})
        self.assertTrue(db.commit.called)  # The count after the wait reads a fresh snapshot.

    def test_a_full_queue_leaves_the_campaign_marked_for_recovery(self):
        fake = SimpleNamespace(cache=FakeCache(), enqueue=Mock(side_effect=bulk_updates.QueueOverloaded))
        with patch.object(bulk_updates, 'frappe', fake):
            bulk_updates.mark('Winter launch')  # Runs after a commit: an error here would end the run that answered.
            self.assertTrue(fake.cache.sismember(bulk_updates.DIRTY, 'Winter launch'))

    def test_a_refresh_that_meets_an_answer_still_publishes_and_runs_again(self):
        fake = SimpleNamespace(cache=FakeCache(), db=Mock(), utils=frappe.utils, enqueue=Mock(), QueryDeadlockError=frappe.QueryDeadlockError)
        with patch.object(bulk_updates, 'frappe', fake), patch.object(bulk_updates, 'recount', return_value={'status': 'Running'}), \
                patch.object(bulk_updates, 'publish') as publish, patch.object(bulk_updates.time, 'sleep'), \
                patch('relay_core.flows.campaign_runs.sync', side_effect=[frappe.QueryDeadlockError('1020'), None]), \
                patch('relay_core.campaign_attention.store', return_value=0):
            bulk_updates.refresh('Winter launch')
            fake.db.rollback.assert_called_once_with()
            self.assertEqual((publish.call_count, fake.enqueue.call_count), (1, 1))
            bulk_updates.refresh('Winter launch')
            self.assertEqual((publish.call_count, fake.enqueue.call_count), (2, 1))

    def test_recount_locks_the_campaign_row_in_a_new_transaction_before_it_counts(self):
        """A manager's save between the count and the write made recount fail with MariaDB error 1020."""
        order = []
        db = Mock(commit=Mock(side_effect=lambda: order.append('commit')),
                  get_value=Mock(side_effect=lambda *args, **kwargs: order.append(('status', kwargs)) or 'Paused'),
                  sql=Mock(side_effect=lambda *args: order.append('count') or [('Sent', 2, 0)]),
                  set_value=Mock(side_effect=lambda *args, **kwargs: order.append('write')))
        fake = SimpleNamespace(db=db)
        with patch.object(bulk_updates, 'frappe', fake), patch.object(bulk_campaigns, 'frappe', fake):
            result = bulk_updates.recount('Winter launch')
        self.assertEqual(order, ['commit', ('status', {'for_update': True}), 'count', 'write', 'commit'])
        self.assertEqual(result['status'], 'Paused')  # The locked status: a pause is never completed over.
        self.assertNotIn('status', db.set_value.call_args.args[2])

    def test_a_manager_action_saves_the_campaign_under_its_row_lock(self):
        doc = _dict(name='Winter launch', status='Running', arguments='{}', reply_window_hours=72)
        order = []
        with patch.object(bulk_campaigns, 'require_access'), patch.object(bulk_campaigns, 'read'), \
                patch.object(bulk_campaigns, 'enqueue'), patch.object(bulk_campaigns, 'phase'), \
                patch.object(bulk_campaigns, 'lock_campaign', side_effect=lambda name: order.append('lock')), \
                patch.object(bulk_campaigns, 'bulk', side_effect=lambda *args: order.append('read') or doc), \
                patch.object(bulk_campaigns, 'internal_save', side_effect=lambda doc: order.append('save')), \
                patch('frappe.cache', SimpleNamespace(lock=lambda *args, **kwargs: nullcontext(), make_key=str, delete_value=Mock())):
            bulk_campaigns.control('Winter launch', 'pause')
        self.assertEqual(order, ['lock', 'read', 'save'])
        self.assertEqual(doc.status, 'Paused')

    def test_reply_links_by_context_then_number_and_is_gated(self):
        db = Mock()
        db.sql.side_effect = [[_dict(name='row-1', campaign='Winter launch')], None]
        fake = SimpleNamespace(db=db, utils=SimpleNamespace(now_datetime=lambda: 'now'))
        row = {'id': 'wamid.reply', 'from': '919876543210', 'provider_context': {'reply_to_message_id': 'wamid.one'}}
        with patch.object(bulk_updates, 'frappe', fake), patch.object(bulk_updates, 'changed') as changed, \
                patch.object(bulk_updates, 'reply_window_open', return_value=True):
            self.assertEqual(bulk_updates.link_reply(row), 'row-1')
        self.assertEqual(db.sql.call_args_list[0].args[1], 'wamid.one')
        self.assertIn('replied_at IS NULL', db.sql.call_args_list[1].args[0])
        self.assertEqual(db.sql.call_args_list[1].args[1][0], 'now')  # The site's clock, not the database's.
        changed.assert_called_once_with('Winter launch')
        db.sql.reset_mock(side_effect=True)
        db.sql.side_effect = [[]]
        with patch.object(bulk_updates, 'frappe', fake), patch.object(bulk_updates, 'reply_window_open', return_value=True):
            self.assertIsNone(bulk_updates.link_reply(dict(row, provider_context={})))
        self.assertEqual(db.sql.call_args_list[0].args[1], ('919876543210', 'now'))
        fallback = db.sql.call_args_list[0].args[0]
        self.assertIn("r.attempted=1 AND r.status IN ('Pending', 'Queued', 'Uncertain', 'Sent', 'Delivered', 'Read')", fallback)
        self.assertNotIn('provider_id', fallback)  # A reply may arrive before Hub reports the provider ID.
        with patch.object(bulk_updates, 'reply_window_open', return_value=False):
            self.assertIsNone(bulk_updates.link_reply(row))


class StaleRowTests(unittest.TestCase):
    def reconcile(self, answers):
        rows = [_dict(request_key=f'k{i}', delivery_id=str(10 + i)) for i in range(len(answers))]
        db = Mock(sql=Mock(return_value=rows))
        hub = Mock(call_tool=Mock(side_effect=answers))
        with patch.object(bulk_updates, 'frappe', SimpleNamespace(db=db, utils=CLOCK)), \
                patch('relay_core.whatsapp.client', return_value=hub), \
                patch('relay_core.hub_channels.hub_arguments', side_effect=lambda channel, arguments: arguments), \
                patch.object(bulk_updates, 'apply_rows') as apply_rows:
            bulk_updates.reconcile_stale(_dict(name='Poll', channel='WA'))
        self.assertEqual(db.sql.call_args.args[1], ('Poll', ('now', {'hours': -bulk_updates.STALE_HOURS, 'as_datetime': True})))
        return hub, db, apply_rows

    def test_rows_hub_held_for_hours_are_read_by_key_never_sent_again_and_end_final(self):
        hub, db, apply_rows = self.reconcile([
            {'deliveries': [{'id': '10', 'key': 'k0', 'state': 'submitted', 'result': {'messages': [{'id': 'wamid.x'}]}}]},
            {'deliveries': [{'id': '11', 'key': 'k1', 'state': 'uncertain', 'provider_error': {'code': 131000, 'http_status': 500}}]},
            {'deliveries': [{'id': '12', 'key': 'k2', 'state': 'queued'}]},
            HubError('rejected', detail='delivery unavailable'),
            {'deliveries': [{'id': '14', 'key': 'k4', 'state': 'rejected', 'error': 'Message rejected before acceptance'}]}])
        self.assertEqual({call.args[0] for call in hub.call_tool.call_args_list}, {'whatsapp.deliveries'})
        self.assertEqual(hub.call_tool.call_args_list[0].args[1], {'request_key': 'k0'})
        updates = apply_rows.call_args.args[0]
        self.assertEqual([(row['key'], row['state'], row['message_id']) for row in updates],
                         [('k0', 'submitted', 'wamid.x'), ('k1', 'uncertain', ''), ('k2', 'uncertain', ''),
                          ('k3', 'uncertain', ''), ('k4', 'rejected', '')])
        self.assertEqual(updates[1]['error'], {'code': 131000})
        self.assertEqual(updates[2]['error'], {'message': bulk_updates.NO_OUTCOME})  # Hub still holds it.
        self.assertEqual(updates[3]['id'], '13')
        self.assertEqual(updates[4]['error'], {'message': 'Message rejected before acceptance'})
        self.assertEqual([bulk_updates.target(row) for row in updates], ['Sent', 'Uncertain', 'Uncertain', 'Uncertain', 'Failed'])
        db.commit.assert_called_once()

    def test_an_unreachable_hub_keeps_the_rest_queued_for_the_next_run(self):
        _, _, apply_rows = self.reconcile([{'deliveries': [{'id': '10', 'key': 'k0', 'state': 'cancelled'}]},
                                           HubError('Hub returned an invalid response or is unavailable'),
                                           {'deliveries': []}])
        self.assertEqual([row['key'] for row in apply_rows.call_args.args[0]], ['k0'])

    def test_no_stale_rows_makes_no_hub_call(self):
        with patch.object(bulk_updates, 'frappe', SimpleNamespace(db=Mock(sql=Mock(return_value=[])), utils=CLOCK)), \
                patch('relay_core.whatsapp.client') as client:
            bulk_updates.reconcile_stale(_dict(name='Poll', channel='WA'))
        client.assert_not_called()


class ProjectionRoutingTests(unittest.TestCase):
    def test_bulk_update_event_routes_to_batch_apply_and_fails_closed(self):
        from relay_core.automation import projection
        rows = [UpdateContractTests.row]
        event = _dict(name='event', account='site-a', projection_status='Pending', payload=json.dumps({'bulk_updates': rows}))
        fake = SimpleNamespace(db=Mock(), get_doc=Mock(return_value=event))
        with patch.object(projection, 'frappe', fake), patch('relay_core.bulk_updates.project_batch') as apply:
            projection.project('event')
        apply.assert_called_once_with(event, rows)
        with patch.object(projection, 'frappe', fake), patch.object(projection, 'set_status') as status, \
                patch('relay_core.bulk_updates.project_batch', side_effect=ValueError('other account')):
            projection.project('event')
        status.assert_called_once_with('event', 'Failed')


class FakeCache:
    def __init__(self):
        self.values, self.sets = {}, {}

    def get_value(self, key):
        return self.values.get(key)

    def set_value(self, key, value, expires_in_sec=None):
        self.values[key] = value

    def delete_value(self, key):
        self.values.pop(key, None)

    def sadd(self, key, *values):
        self.sets.setdefault(key, set()).update(values)

    def srem(self, key, *values):
        self.sets.get(key, set()).difference_update(values)

    def sismember(self, key, value):
        return value in self.sets.get(key, set())

    def make_key(self, key):
        return key

    def execute_command(self, command, key, value):
        assert command == 'SADD'
        added = value not in self.sets.get(key, set())
        self.sadd(key, value)
        return int(added)

    def smembers(self, key):
        return {value.encode() for value in self.sets.get(key, set())}

    def lock(self, *args, **kwargs):
        return MagicMock()


UTILS = SimpleNamespace(now=lambda: '2026-10-26 10:00:00', cint=frappe.utils.cint, flt=frappe.utils.flt, now_datetime=lambda: '2026-10-26 10:00:00')
FAILURE_MESSAGE = bulk_campaigns.whatsapp.failure_message


def manager_text(error):
    with patch.object(bulk_campaigns.whatsapp, 'can_manage', return_value=True):
        return FAILURE_MESSAGE(error)


class SenderTests(unittest.TestCase):
    def setUp(self):
        self.cache = FakeCache()
        self.db = Mock(count=Mock(return_value=60))
        self.db.get_value.return_value = 'Running'
        self.fake = SimpleNamespace(db=self.db, utils=UTILS, cache=self.cache, enqueue=Mock(), session=_dict(user='manager@example.invalid'))
        self.enterContext(patch.object(bulk_campaigns, 'frappe', self.fake))
        self.enterContext(patch.object(locks, 'frappe', self.fake))
        self.enterContext(patch.object(bulk_campaigns, 'endpoint_facts', return_value=({}, set())))
        self.timeline = self.enterContext(patch('relay_core.bulk_timeline.record'))
        self.reserve = self.enterContext(patch('relay_core.bulk_timeline.reserve', return_value=41))
        self.enterContext(patch('relay_core.bulk_updates.changed'))
        self.sleep = self.enterContext(patch.object(bulk_campaigns.time, 'sleep'))
        self.doc = _dict(name='Winter launch', template_name='notice', language='en_US', status='Running',
                         arguments=json.dumps({'template': POSITIONAL, 'fields': [{'key': 'body:1', 'component': 'body', 'name': None}]}))

    def rows(self, count, start=0):
        return [_dict(name=f'r{i}', request_key=f'bulk-k-{i}', destination='9198765432%02d' % (i % 100),
                      arguments=json.dumps({'values': {'body:1': 'Asha'}})) for i in range(start, start + count)]

    def hub(self, queued=60, states=None):
        hub = Mock()
        hub.call_tool.side_effect = lambda tool, args: {'queued': queued, 'messages_per_second': 100, 'deliveries': [
            {'id': str(i), 'key': m['key'], 'state': (states or {}).get(i, 'queued')} for i, m in enumerate(args['messages'])]}
        return hub

    def selects(self, batches):
        self.db.sql.side_effect = lambda query, *args, **kwargs: batches.pop(0) if query.lstrip().startswith('SELECT') else None

    def test_push_sends_fifty_per_call_with_stable_keys_and_records_the_timeline(self):
        self.selects([self.rows(50), self.rows(10, 50), []])
        hub = self.hub(states={1: 'rejected'})
        with patch.object(bulk_campaigns.whatsapp, 'client', return_value=hub):
            self.assertFalse(bulk_campaigns.push(self.doc, time.monotonic() + 30))
        calls = hub.call_tool.call_args_list
        self.assertEqual([len(c.args[1]['messages']) for c in calls], [50, 10])
        first = calls[0].args[1]['messages'][0]
        self.assertEqual(first['key'], 'bulk-k-0')
        self.assertEqual(first['message'], {'operation': 'templates.send', 'to': '919876543200', 'name': 'notice',
                         'language': 'en_US', 'components': [{'type': 'body', 'parameters': [{'type': 'text', 'text': 'Asha'}]}]})
        updates = [c for c in self.db.sql.call_args_list if c.args[0].lstrip().startswith('UPDATE')]
        attempted = [c.args[1][0] for c in updates if 'SET attempted=1' in c.args[0]]
        self.assertEqual([len(names) for names in attempted], [50, 10])
        self.assertEqual(len(updates) - len(attempted), 60)
        recorded = self.timeline.call_args_list[0].args[2]
        self.assertEqual(len(recorded), 49)  # The rejected row never reaches the timeline.
        self.assertNotIn('bulk-k-1', [row.request_key for row in recorded])

    def test_rows_are_attempted_and_committed_before_hub_sends_them(self):
        order = []
        self.selects([self.rows(2), []])
        self.db.commit.side_effect = lambda: order.append('commit')
        hub = self.hub()
        send = hub.call_tool.side_effect
        hub.call_tool.side_effect = lambda tool, args: order.append('hub') or send(tool, args)
        sql = self.db.sql.side_effect
        self.db.sql.side_effect = lambda query, *a, **k: (order.append('attempted') if 'attempted=1 WHERE' in query else None) or sql(query, *a, **k)
        with patch.object(bulk_campaigns.whatsapp, 'client', return_value=hub):
            bulk_campaigns.push(self.doc, time.monotonic() + 30)
        self.assertEqual(order[order.index('attempted'):order.index('hub') + 1], ['attempted', 'commit', 'hub'])

    def test_names_are_reserved_after_hub_admits_and_before_the_batch_locks_its_rows(self):
        order = []
        self.selects([self.rows(3), []])
        self.reserve.side_effect = lambda count: order.append(('reserve', count)) or 41
        sql = self.db.sql.side_effect
        self.db.sql.side_effect = lambda query, *a, **k: (order.append('admit') if 'SET status=%s' in query else None) or sql(query, *a, **k)
        self.timeline.side_effect = lambda *args: order.append(('record', args[3]))
        hub = self.hub()
        send = hub.call_tool.side_effect
        hub.call_tool.side_effect = lambda tool, args: order.append('hub') or send(tool, args)
        with patch.object(bulk_campaigns.whatsapp, 'client', return_value=hub):
            bulk_campaigns.push(self.doc, time.monotonic() + 30)
        self.assertEqual(order, ['hub', ('reserve', 3), 'admit', 'admit', 'admit', ('record', 41)])

    def test_a_preparation_failure_pauses_under_the_row_lock_and_keeps_a_managers_cancel(self):
        for locked, saved in (('Running', 'Paused'), ('Cancelling', None)):
            with self.subTest(locked=locked):
                self.selects([self.rows(2)])
                self.doc.update(status='Running', reload=Mock(side_effect=lambda: self.doc.update(status=locked)))
                self.db.get_value.reset_mock(return_value=True)
                self.db.get_value.return_value = 'Running'
                self.db.get_value.side_effect = lambda *args, **kwargs: locked if kwargs.get('for_update') else 'Running'
                with patch.object(bulk_campaigns.whatsapp, 'client', return_value=self.hub()), \
                        patch.object(bulk_campaigns, 'prepare_messages', side_effect=ValueError('Missing header attachment')), \
                        patch.object(bulk_campaigns, 'friendly_reason', return_value='Missing header attachment'), \
                        patch.object(bulk_campaigns, 'internal_save') as save, patch.object(self.fake, 'log_error', Mock(), create=True):
                    self.assertFalse(bulk_campaigns.push(self.doc, time.monotonic() + 30))
                self.assertEqual(save.call_args.args[0].status if save.called else None, saved)
                self.assertIn(('Relay Campaign', 'Winter launch', 'status'), [call.args for call in self.db.get_value.call_args_list
                                                                              if call.kwargs.get('for_update')])

    def test_a_later_accepted_batch_clears_the_retry_error(self):
        self.selects([self.rows(5), []])
        self.doc.last_error = 'Hub rejected this operation: account queue is full'
        with patch.object(bulk_campaigns.whatsapp, 'client', return_value=self.hub()):
            bulk_campaigns.push(self.doc, time.monotonic() + 30)
        self.db.set_value.assert_called_once_with('Relay Campaign', 'Winter launch', 'last_error', '', update_modified=False)

    def test_slice_ends_at_its_deadline_and_reports_rows_left(self):
        self.selects([self.rows(50)])
        with patch.object(bulk_campaigns.whatsapp, 'client', return_value=self.hub()), \
                patch.object(bulk_campaigns.time, 'monotonic', side_effect=[0, 100]):
            self.assertTrue(bulk_campaigns.push(self.doc, 30))

    def test_backpressure_waits_inside_the_slice_until_the_low_water_mark(self):
        self.selects([self.rows(50), self.rows(50, 50), []])
        clock = iter([1000.0, 1000.0, 1004.0, 1009.5, 1010.0, 1010.0, 1030.0])
        with patch.object(bulk_campaigns.whatsapp, 'client', return_value=self.hub(queued=1500)) as client, \
                patch.object(bulk_campaigns.time, 'time', side_effect=lambda: next(clock)):
            self.assertFalse(bulk_campaigns.push(self.doc, time.monotonic() + 30))
        self.assertEqual(client.return_value.call_tool.call_count, 2)  # No scheduler or Hub update needed.
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [1, 0.5])  # (1500 - 500) / 100 s, a second at a time.

    def test_hub_failure_shows_the_reason_backs_off_and_retries_the_same_rows_in_the_slice(self):
        self.selects([self.rows(1), self.rows(1), []])
        hub = Mock()
        error = HubError('Hub could not complete', detail='WhatsApp rejected this request (code 132001): Template missing')
        hub.call_tool.side_effect = [error, {'queued': 1, 'deliveries': [{'id': '7', 'key': 'bulk-k-0', 'state': 'queued'}]}]
        clock = iter([1000.0, 1000.0, 1006.0, 1006.0])
        with patch.object(bulk_campaigns.whatsapp, 'client', return_value=hub), \
                patch.object(bulk_campaigns.time, 'time', side_effect=lambda: next(clock, 1006.0)), \
                patch.object(bulk_campaigns.whatsapp, 'failure_message', side_effect=manager_text):
            self.assertFalse(bulk_campaigns.push(self.doc, time.monotonic() + 30))
        self.assertEqual(self.db.set_value.call_args_list[0].args[3],
                         'Hub rejected this operation: WhatsApp rejected this request (code 132001): Template missing')
        self.assertEqual(self.db.set_value.call_args_list[-1].args[3], '')  # The retry was accepted.
        self.assertEqual([len(c.args[1]['messages']) for c in hub.call_tool.call_args_list], [1, 1])
        self.assertNotIn(bulk_campaigns.RETRIES + 'Winter launch', self.cache.values)

    def test_retry_backs_off_to_a_minute(self):
        delays = []
        with patch.object(bulk_campaigns, 'wait', side_effect=lambda name, seconds: delays.append(seconds)):
            for _ in range(6):
                bulk_campaigns.retry_later(self.doc, 'Hub is unavailable')
        self.assertEqual(delays, [5, 10, 20, 40, 60, 60])
        self.assertEqual(self.doc.last_error, 'Hub is unavailable')

    def test_send_job_continues_under_the_other_job_id_and_cancels_after_a_cancel_mid_slice(self):
        self.fake.get_doc = Mock(return_value=self.doc)
        with patch.object(bulk_campaigns, 'push', return_value=True), patch.object(bulk_campaigns, 'cancel_remaining') as cancel:
            bulk_campaigns.send_job('Winter launch', step=3)
            cancel.assert_not_called()
        ids = [c.kwargs['job_id'] for c in self.fake.enqueue.call_args_list]
        self.assertEqual(ids, ['relay-bulk-send_job:Winter launch:0'])
        self.assertEqual(self.fake.enqueue.call_args.kwargs['step'], 4)
        self.fake.enqueue.reset_mock()
        self.db.get_value.return_value = 'Cancelling'  # The manager cancelled while this slice pushed.
        with patch.object(bulk_campaigns, 'push', return_value=False), \
                patch.object(bulk_campaigns, 'cancel_remaining', return_value=False) as cancel:
            bulk_campaigns.send_job('Winter launch')
        cancel.assert_called_once()
        self.fake.enqueue.assert_not_called()

    def test_a_running_slice_without_pending_rows_reconciles_stale_rows(self):
        self.fake.get_doc = Mock(return_value=self.doc)
        with patch.object(bulk_campaigns, 'push', return_value=False), \
                patch('relay_core.bulk_updates.reconcile_stale') as reconcile:
            bulk_campaigns.send_job('Winter launch')
            reconcile.assert_called_once_with(self.doc)
            reconcile.reset_mock()
            with patch.object(bulk_campaigns, 'push', return_value=True):
                bulk_campaigns.send_job('Winter launch')  # Rows still to push: no lookups yet.
            self.db.get_value.return_value = 'Paused'
            bulk_campaigns.send_job('Winter launch')
        reconcile.assert_not_called()

    def test_admission_mapping_returns_the_rows_hub_holds(self):
        held = bulk_campaigns.admit(self.rows(3), [{'key': 'bulk-k-0', 'id': '7', 'state': 'queued'},
                                    {'key': 'bulk-k-1', 'id': '', 'state': 'rejected', 'error': 'valid recipient required'}])
        params = [c.args[1] for c in self.db.sql.call_args_list]
        self.assertEqual([(p[0], p[1]) for p in params], [('Queued', '7'), ('Failed', ''), ('Uncertain', '')])
        self.assertEqual(params[1][2], 'valid recipient required')
        self.assertEqual(held, {'bulk-k-0', 'bulk-k-2'})

    def test_cancel_pages_through_every_queued_row_and_resumes_after_a_deadline(self):
        pages = [[_dict(name=f'q{i:04d}', delivery_id=str(i), request_key=f'k{i}') for i in range(start, start + size)]
                 for start, size in ((0, 1000), (1000, 500))] + [[]]
        self.fake.get_all = Mock(side_effect=lambda *args, **kwargs: pages.pop(0))
        hub = Mock()
        hub.call_tool.side_effect = lambda tool, args: {'cancelled': int(args['cancel_id']) % 2 == 0}
        with patch.object(bulk_campaigns.whatsapp, 'client', return_value=hub), patch.object(bulk_campaigns, 'in_chunks'), \
                patch('relay_core.bulk_timeline.cancelled') as cancelled:
            self.assertFalse(bulk_campaigns.cancel_remaining(self.doc, time.monotonic() + 30))
        self.assertEqual(hub.call_tool.call_count, 1500)
        self.assertEqual(cancelled.call_count, 750)
        afters = [c.kwargs['filters']['name'][1] for c in self.fake.get_all.call_args_list]
        self.assertEqual(afters, ['', 'q0999', 'q1499'])
        self.assertEqual(self.db.set_value.call_args.args[2]['status'], 'Cancelled')
        pages[:] = [[_dict(name='q2000', delivery_id='2000', request_key='k')]]
        self.fake.get_all = Mock(side_effect=lambda *args, **kwargs: pages.pop(0))
        with patch.object(bulk_campaigns.whatsapp, 'client', return_value=hub), patch.object(bulk_campaigns, 'in_chunks'):
            self.assertTrue(bulk_campaigns.cancel_remaining(self.doc, time.monotonic() - 1))

    def test_cancel_refused_by_hub_stays_cancelling_with_the_reason_and_claims_nothing(self):
        self.fake.get_all = Mock(return_value=[_dict(name='q0001', delivery_id='1', request_key='k1')])
        hub = Mock()
        hub.call_tool.side_effect = HubError('Hub operation was rejected', detail='deliveries:cancel scope required')
        with patch.object(bulk_campaigns.whatsapp, 'client', return_value=hub), patch.object(bulk_campaigns, 'in_chunks'), \
                patch.object(bulk_campaigns.whatsapp, 'failure_message', side_effect=manager_text), \
                patch('relay_core.bulk_timeline.cancelled') as cancelled:
            self.assertTrue(bulk_campaigns.cancel_remaining(self.doc, time.monotonic() + 0.05))
        cancelled.assert_not_called()
        self.assertFalse([c for c in self.db.sql.call_args_list if "SET status='Cancelled'" in c.args[0]])
        self.assertNotIn({'status': 'Cancelled'}, [c.args[2] for c in self.db.set_value.call_args_list if isinstance(c.args[2], dict)])
        self.assertTrue(self.doc.last_error.startswith(bulk_campaigns.CANCEL_REFUSED))
        self.assertIn('deliveries:cancel scope required', self.doc.last_error)
        self.assertNotIn(bulk_campaigns.CANCEL_AFTER + 'Winter launch', self.cache.values)  # The refused row is tried again.

    def test_cancel_moves_past_a_row_hub_already_sends(self):
        pages = [[_dict(name='q0001', delivery_id='1', request_key='k1')], []]
        self.fake.get_all = Mock(side_effect=lambda *args, **kwargs: pages.pop(0))
        hub = Mock()
        hub.call_tool.side_effect = HubError('Hub operation was rejected', detail=bulk_campaigns.NOT_QUEUED)
        with patch.object(bulk_campaigns.whatsapp, 'client', return_value=hub), patch.object(bulk_campaigns, 'in_chunks'):
            self.assertFalse(bulk_campaigns.cancel_remaining(self.doc, time.monotonic() + 30))
        self.assertFalse([c for c in self.db.sql.call_args_list if "SET status='Cancelled'" in c.args[0]])
        self.assertEqual(self.db.set_value.call_args.args[2]['status'], 'Cancelled')

    def test_campaign_apis_deny_without_manager_access(self):
        for call in (lambda: bulk_campaigns.create('Winter launch Oct 2026', 'notice', 'en_US'),
                     lambda: bulk_campaigns.read('Winter launch Oct 2026'),
                     lambda: bulk_campaigns.control('Winter launch Oct 2026', 'start')):
            with patch.object(bulk_campaigns, 'require_access', side_effect=frappe.PermissionError):
                with self.assertRaises(frappe.PermissionError):
                    call()


class ControlTests(unittest.TestCase):
    def test_start_checks_the_template_before_taking_the_lock_and_rechecks_status_inside(self):
        order = []
        cache = SimpleNamespace(lock=MagicMock(side_effect=lambda *a, **k: order.append('lock') or MagicMock()), make_key=str, delete_value=Mock())
        fake = SimpleNamespace(db=Mock(exists=Mock(return_value=True), count=Mock(return_value=1)), cache=cache, utils=UTILS, enqueue=Mock(),
                               session=_dict(user='manager@example.invalid'), throw=Mock(side_effect=frappe.ValidationError))
        doc = _dict(name='Winter launch', status='Draft', channel='WA', template_name='notice', language='en', last_error='',
                    reply_window_hours=72)
        hub = Mock()
        with patch.object(bulk_campaigns, 'frappe', fake), patch.object(locks, 'frappe', fake), patch.object(bulk_campaigns, 'require_access'), \
                patch.object(bulk_campaigns, 'bulk', return_value=doc) as bulk, patch.object(bulk_campaigns, 'whatsapp_channel'), \
                patch.object(bulk_campaigns.whatsapp, 'checked_client', side_effect=lambda: order.append('hub') or (hub, {})), \
                patch.object(bulk_campaigns, 'approved_template'), patch.object(bulk_campaigns, 'internal_save'), \
                patch.object(bulk_campaigns, 'read'), patch('relay_core.bulk_updates.open_reply_window'):
            bulk_campaigns.control('Winter launch', 'start')
            self.assertEqual(order, ['hub', 'lock'])
            self.assertEqual(bulk.call_count, 2)
            self.assertEqual(doc.status, 'Running')
            doc.update(status='Draft', last_error='Row 9 has an unreadable cell')
            with self.assertRaises(frappe.ValidationError):
                bulk_campaigns.control('Winter launch', 'start')
            self.assertIn('import', fake.throw.call_args.args[0])


    def test_resume_works_when_every_row_is_already_in_hub(self):
        fake = SimpleNamespace(db=Mock(exists=Mock(return_value=False), count=Mock(return_value=0)), cache=FakeCache(), utils=UTILS,
                               enqueue=Mock(), session=_dict(user='manager@example.invalid'), throw=Mock(side_effect=frappe.ValidationError))
        doc = _dict(name='Winter launch', status='Paused', channel='WA', template_name='notice', language='en', last_error='',
                    reply_window_hours=72, started_at='2026-10-26 09:00:00')
        with patch.object(bulk_campaigns, 'frappe', fake), patch.object(locks, 'frappe', fake), patch.object(bulk_campaigns, 'require_access'), \
                patch.object(bulk_campaigns, 'bulk', return_value=doc), patch.object(bulk_campaigns, 'whatsapp_channel'), \
                patch.object(bulk_campaigns.whatsapp, 'checked_client', return_value=(Mock(), {})), \
                patch.object(bulk_campaigns, 'approved_template'), patch.object(bulk_campaigns, 'internal_save'), \
                patch.object(bulk_campaigns, 'read'), patch('relay_core.bulk_updates.open_reply_window'):
            bulk_campaigns.wait('Winter launch', 60)
            bulk_campaigns.control('Winter launch', 'resume')
            fake.throw.assert_not_called()
            self.assertNotIn(bulk_campaigns.WAIT + 'Winter launch', fake.cache.values)  # Tries Hub now.
            self.assertEqual(doc.status, 'Running')  # The slice finds nothing pending; recount completes it.
            self.assertEqual(fake.enqueue.call_args.kwargs['job_id'], 'relay-bulk-send_job:Winter launch:control')
            doc.status = 'Draft'
            with self.assertRaises(frappe.ValidationError):
                bulk_campaigns.control('Winter launch', 'start')
            self.assertIn('at least one valid row', fake.throw.call_args.args[0])


class StartFailureTests(unittest.TestCase):
    def setUp(self):
        self.doc = _dict(name='Winter launch', status='Scheduled', channel='WA', operation='templates.send',
                         template_name='notice', language='en', arguments='{}', last_error='')
        self.log = self.enterContext(patch('frappe.log_error'))
        self.enterContext(patch('frappe.throw', side_effect=lambda message: (_ for _ in ()).throw(frappe.ValidationError(message))))
        self.enterContext(patch.object(bulk_campaigns, 'whatsapp_channel'))
        self.enterContext(patch.object(bulk_campaigns.whatsapp, 'checked_client', return_value=(Mock(), {})))
        self.enterContext(patch.object(bulk_campaigns.whatsapp, 'can_manage', return_value=True))

    def assert_logged(self, step, detail):
        title, message, doctype, name = self.log.call_args.args
        self.assertEqual((title, message, doctype, name),
                         (f'Campaign Winter launch could not start at the {step} step', detail, 'Relay Campaign', 'Winter launch'))
        self.assertTrue(self.log.call_args.kwargs['defer_insert'])

    def test_hub_rejection_is_logged_with_its_step_and_shown_with_its_reason(self):
        error = HubError('Hub operation was rejected', detail='Template notice is paused')
        with patch.object(bulk_campaigns, 'approved_template', side_effect=error), \
                self.assertRaisesRegex(frappe.ValidationError, '^Hub rejected this operation: Template notice is paused$'):
            bulk_campaigns.check_ready(self.doc)
        self.assert_logged('template', 'Template notice is paused')

    def test_unreachable_hub_keeps_the_connection_reason(self):
        with patch.object(bulk_campaigns.whatsapp, 'checked_client', side_effect=HubError('Hub returned an invalid response or is unavailable')), \
                self.assertRaisesRegex(frappe.ValidationError, 'is unavailable$'):
            bulk_campaigns.check_ready(self.doc)
        self.assert_logged('Hub', 'Hub returned an invalid response or is unavailable')

    def test_media_and_channel_failures_are_logged_before_the_readable_error(self):
        with patch.object(bulk_campaigns, 'approved_template'), \
                patch.object(bulk_campaigns, 'media_upload', side_effect=FileNotFoundError('/private/files/a.png')), \
                self.assertRaisesRegex(frappe.ValidationError, '^The header file could not be read. Upload it again$'):
            bulk_campaigns.check_ready(self.doc)
        self.assert_logged('media upload', '/private/files/a.png')
        with patch.object(bulk_campaigns, 'whatsapp_channel', side_effect=frappe.ValidationError('Configure an enabled WhatsApp channel')), \
                self.assertRaisesRegex(frappe.ValidationError, 'Configure an enabled WhatsApp channel'):
            bulk_campaigns.check_ready(self.doc)
        self.assert_logged('channel', 'Configure an enabled WhatsApp channel')


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(bulk_campaigns, 'sheet_contact', return_value=('existing', None)))

    def test_import_marks_duplicates_and_opt_outs_and_inserts_in_chunks(self):
        fields = bulk_sheet.template_fields(POSITIONAL)
        doc = _dict(name='Winter launch', status='Importing', channel='WhatsApp-001', country='IN', source_file='/private/files/a.csv',
                    column_map=json.dumps({'phone': 'Mobile', 'fields': {'header:1': 'Name', 'body:1': 'Name', 'body:2': 'Offer'}, 'fixed': {}}),
                    arguments=json.dumps({'fields': fields}))
        rows = [(2, {'Mobile': '9876543210', 'Name': 'Asha', 'Offer': 'Ten'}), (3, {'Mobile': '+919876543210', 'Name': 'Asha', 'Offer': 'Ten'}),
                (4, {'Mobile': '98765', 'Name': 'Ravi', 'Offer': 'Ten'}), (5, {'Mobile': '9876543211', 'Name': 'Mani', 'Offer': ''}),
                (6, {'Mobile': '9876543212', 'Name': 'Opted', 'Offer': 'Ten'})]
        db = Mock()
        fake = SimpleNamespace(db=db, get_doc=Mock(return_value=doc), session=_dict(user='manager@example.invalid'),
                               utils=SimpleNamespace(now=lambda: '2026-10-25 10:00:00'))
        with patch.object(bulk_campaigns, 'frappe', fake), patch.object(bulk_campaigns, 'in_chunks'), \
                patch.object(bulk_campaigns, 'source_path', return_value='/tmp/a.csv'), \
                patch.object(bulk_campaigns.bulk_sheet, 'read_rows', return_value=iter(rows)), \
                patch.object(bulk_campaigns, 'endpoint_facts', return_value=({'919876543210': 'Contact Asha'}, {'919876543212'})), \
                patch.object(bulk_campaigns, 'internal_save'), patch('relay_core.bulk_updates.changed') as changed:
            bulk_campaigns.import_job('Winter launch')
        values = db.bulk_insert.call_args.args[2]
        self.assertEqual([(v[10], v[14]) for v in values], [('Pending', ''), ('Skipped', 'Duplicate row'),
                         ('Skipped', 'Invalid phone number'), ('Skipped', 'Missing Body value 2'), ('Skipped', 'Opted out')])
        self.assertEqual(values[0][7], 'Contact Asha')
        self.assertEqual(values[0][0], bulk_campaigns.recipient_key('Winter launch', 2))
        self.assertEqual((doc.status, doc.last_error), ('Draft', ''))
        changed.assert_called_once_with('Winter launch')

    def test_failed_import_removes_partial_rows_after_rollback(self):
        doc = _dict(name='Winter launch', status='Importing', channel='WA', country='IN', source_file='/private/files/a.csv',
                    column_map=json.dumps({'phone': 'Mobile', 'fields': {}, 'fixed': {}}), arguments=json.dumps({'fields': []}))
        order = []
        db = Mock(rollback=Mock(side_effect=lambda: order.append('rollback')))
        fake = SimpleNamespace(db=db, get_doc=Mock(return_value=doc), log_error=Mock(), utils=UTILS, session=_dict(user='manager@example.invalid'))

        def rows(path):
            yield 2, {'Mobile': '9876543210'}
            raise ValueError('A campaign supports at most 100000 rows')
        with patch.object(bulk_campaigns, 'frappe', fake), \
                patch.object(bulk_campaigns, 'remove_unsent', side_effect=lambda name: order.append('remove')), \
                patch.object(bulk_campaigns, 'source_path', return_value='/tmp/a.csv'), \
                patch.object(bulk_campaigns.bulk_sheet, 'read_rows', side_effect=rows), \
                patch.object(bulk_campaigns, 'internal_save'), patch('relay_core.bulk_updates.changed'):
            bulk_campaigns.import_job('Winter launch')
        self.assertEqual(order, ['remove', 'rollback', 'remove'])
        self.assertEqual((doc.status, doc.last_error), ('Draft', 'A campaign supports at most 100000 rows'))

    def test_opt_out_outlives_the_contact_link(self):
        number = '919876543210'
        key = hashlib.sha256(('WA:' + number).encode()).hexdigest()

        def get_all(doctype, **kwargs):
            if doctype == 'Relay Contact Endpoint':
                self.assertNotIn('verified', kwargs['filters'])
                return [_dict(name='E-OLD', endpoint_key=key, relay_contact='RELAY-CON-A', verified=0)]
            if doctype == 'Relay Channel Preference':
                return ['E-OLD']
            raise AssertionError(doctype)
        with patch.object(bulk_campaigns, 'frappe', SimpleNamespace(get_all=Mock(side_effect=get_all))):
            contacts, opted_out = bulk_campaigns.endpoint_facts('WA', [number])
        self.assertEqual((contacts, opted_out), ({}, {number}))


class JsonRowTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(bulk_campaigns.service_window, 'open_numbers', side_effect=lambda channel, numbers: set(numbers)))
        self.enterContext(patch.object(bulk_campaigns, 'internal_save'))

    message = {'kind': 'photo', 'caption': 'Hi {{name}}'}

    def doc(self, **values):
        return _dict(dict(name='Promo', channel='WA', country='IN', source_file=None, column_map=None,
                          arguments=json.dumps({'message': self.message, 'fields': bulk_sheet.message_fields(self.message)})), **values)

    def create(self, rows, doc=None, start=0, mapping=None):
        doc = doc or self.doc()
        db = Mock()
        fake = SimpleNamespace(db=db, get_doc=Mock(return_value=doc), parse_json=frappe.parse_json, utils=UTILS,
                               session=_dict(user='manager@example.invalid'), throw=Mock(side_effect=frappe.ValidationError))
        fake.utils.now = lambda: '2026-10-26 10:00:00'
        with patch.object(bulk_campaigns, 'frappe', fake), patch.object(bulk_campaigns, 'require_access'), \
                patch.object(bulk_campaigns, 'create', return_value={'name': 'Promo'}) as create, \
                patch.object(bulk_campaigns, 'internal_save'), patch.object(bulk_campaigns, 'read', return_value='read'), \
                patch.object(bulk_campaigns, 'control', return_value='started') as control, \
                patch.object(bulk_campaigns, 'endpoint_facts', return_value=({}, set())), patch('relay_core.bulk_updates.changed'):
            result = bulk_campaigns.create_with_rows('Promo', rows, message=self.message, start=start, mapping=mapping)
        return result, doc, db, create, control, fake

    def test_json_rows_follow_the_sheet_path_with_per_row_links(self):
        rows = [{'phone': '+91 98765 43210', 'name': 'Asha', 'media_url': 'https://cdn.example/a.jpg'},
                {'phone': '9876543211', 'name': 'Ravi', 'media_url': 'http://cdn.example/b.jpg'},
                {'phone': '919876543210', 'name': 'Asha', 'media_url': 'https://cdn.example/a.jpg'},
                {'phone': '123', 'name': 'Nobody', 'media_url': 'https://cdn.example/d.jpg'}]
        result, doc, db, create, control, _ = self.create(rows)
        self.assertEqual(result, 'read')
        control.assert_not_called()
        self.assertEqual(json.loads(doc.column_map)['fields'], {'text:name': 'name', 'media_url': 'media_url'})
        values = db.bulk_insert.call_args.args[2]
        self.assertEqual([(v[13], v[10], v[14]) for v in values], [
            (1, 'Pending', ''), (2, 'Skipped', 'Photo link must be an HTTPS link'),
            (3, 'Skipped', 'Duplicate row'), (4, 'Skipped', 'Invalid phone number')])
        self.assertEqual(json.loads(values[0][12])['values'], {'text:name': 'Asha', 'media_url': 'https://cdn.example/a.jpg'})

    def test_start_sends_at_once_and_a_mapping_names_other_columns(self):
        rows = [{'Mobile': '9876543210', 'Customer': 'Asha', 'Link': 'https://cdn.example/a.jpg'}]
        result, doc, _, _, control, _ = self.create(rows, start=1, mapping={'phone': 'Mobile', 'fields': {
            'text:name': 'Customer', 'media_url': 'Link'}})
        self.assertEqual(result, 'started')
        control.assert_called_once_with('Promo', 'start')

    def test_template_rows_carry_their_own_header_media(self):
        doc = _dict(name='Offer', channel='WA', country='IN', source_file=None, column_map=None,
                    arguments=json.dumps({'template': NAMED, 'fields': bulk_sheet.template_fields(NAMED)}))
        rows = [{'phone': '9876543210', 'customer_name': 'Asha', 'discount': '20%', 'button:0': 'winter',
                 'header_media': 'https://cdn.example/asha.jpg'}]
        _, _, db, _, _, _ = self.create(rows, doc=doc)
        stored = json.loads(db.bulk_insert.call_args.args[2][0][12])['values']
        self.assertEqual(stored['header_media'], 'https://cdn.example/asha.jpg')
        self.assertEqual(bulk_sheet.build_components(bulk_sheet.template_fields(NAMED), stored)[0]['parameters'][0],
                         {'type': 'image', 'image': {'link': 'https://cdn.example/asha.jpg'}})

    def test_bad_input_is_refused_before_the_campaign_exists(self):
        for rows in ([], [{'phone': '9876543210'}] * (bulk_campaigns.CALL_ROWS + 1), [{'phone': {'nested': 1}}], 'not rows'):
            with self.subTest(rows=str(rows)[:30]), self.assertRaises(frappe.ValidationError):
                self.create(rows)
        with self.assertRaises(frappe.ValidationError):  # No phone column to match.
            self.create([{'name': 'Asha', 'media_url': 'https://cdn.example/a.jpg'}])

    def test_rows_are_numbered_in_the_order_given(self):
        self.assertEqual(list(bulk_sheet.given_rows([{'phone': 9876543210.0, ' name ': ' Asha '}], after=7)),
                         [(8, {'phone': '9876543210', 'name': 'Asha'})])
        with self.assertRaisesRegex(ValueError, 'Row 1'):
            list(bulk_sheet.given_rows([{'': 'x'}]))

    def test_append_continues_numbering_and_marks_numbers_the_campaign_holds(self):
        doc = self.doc(status='Draft', column_map=json.dumps({'phone': 'phone', 'fields': {'text:name': 'name', 'media_url': 'media_url'},
                                                              'fixed': {}}))
        db = Mock(sql=Mock(return_value=[(40, 40)]))
        fake = SimpleNamespace(db=db, parse_json=frappe.parse_json, cache=FakeCache(), session=_dict(user='manager@example.invalid'),
                               utils=SimpleNamespace(now=lambda: '2026-10-26 10:00:00'), throw=Mock(side_effect=frappe.ValidationError),
                               get_all=Mock(return_value=[_dict(destination='919876543210', arguments=json.dumps({'values': {'text:name': 'Asha', 'media_url': 'https://cdn.example/a.jpg'}}))]))
        rows = [{'phone': '9876543210', 'name': 'Asha', 'media_url': 'https://cdn.example/a.jpg'},
                {'phone': '9876543211', 'name': 'Ravi', 'media_url': 'https://cdn.example/b.jpg'}]
        with patch.object(bulk_campaigns, 'frappe', fake), patch.object(locks, 'frappe', fake), \
                patch.object(bulk_campaigns, 'bulk', return_value=doc) as bulk, patch.object(bulk_campaigns, 'read', return_value='read'), patch('relay_core.bulk_updates.changed'), \
                patch.object(bulk_campaigns, 'endpoint_facts', return_value=({}, set())):
            self.assertEqual(bulk_campaigns.append_rows('Promo', rows), 'read')
            bulk.assert_called_once_with('Promo', ('Draft',))
            values = db.bulk_insert.call_args.args[2]
            self.assertEqual([(v[13], v[10], v[14]) for v in values], [(41, 'Skipped', 'Duplicate row'), (42, 'Pending', '')])
            self.assertEqual(fake.get_all.call_args.kwargs['filters']['status'], ['!=', 'Skipped'])
            db.sql.return_value = [(41, bulk_sheet.MAX_ROWS - 1)]
            with self.assertRaises(frappe.ValidationError):
                bulk_campaigns.append_rows('Promo', rows)
            doc.source_file = '/private/files/sheet.csv'
            with self.assertRaises(frappe.ValidationError):  # A sheet campaign re-imports its file instead.
                bulk_campaigns.append_rows('Promo', rows)

    def test_json_campaign_apis_deny_without_manager_access(self):
        for call in (lambda: bulk_campaigns.create_with_rows('Promo', [{'phone': '9876543210'}], message=self.message),
                     lambda: bulk_campaigns.append_rows('Promo', [{'phone': '9876543210'}])):
            with patch.object(bulk_campaigns, 'require_access', side_effect=frappe.PermissionError):
                with self.assertRaises(frappe.PermissionError):
                    call()
        for method in (bulk_campaigns.create_with_rows, bulk_campaigns.append_rows):
            self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[method], ['POST'])


class ProjectionStatementTests(unittest.TestCase):
    def test_a_full_batch_is_one_update_per_status(self):
        db = Mock()
        rows = [dict(UpdateContractTests.row, id=i + 1, key=f'bulk-{i}', status=('read', 'delivered', 'failed')[i % 3],
                     **({'error': {'code': 131026}} if i % 3 == 2 else {})) for i in range(500)]
        fake = SimpleNamespace(db=db, get_all=Mock(return_value=['Promo']), utils=CLOCK)
        with patch.object(bulk_updates, 'frappe', fake), patch.object(bulk_updates, 'changed'), \
                patch.object(bulk_updates, 'connection_value', return_value='site-a'), patch('relay_core.bulk_timeline.apply'):
            bulk_updates.project_batch(_dict(name='event', account='site-a'), rows)
        updates = [call.args for call in db.sql.call_args_list]
        self.assertEqual([args[1][-3] for args in updates], ['Failed', 'Delivered', 'Read'])
        self.assertEqual(sum((len(args[1]) - 3) // 5 for args in updates), 500)
        self.assertTrue(all('WHERE r.status IN %s' in args[0] for args in updates))


class TimelineTests(unittest.TestCase):
    def test_admitted_rows_with_a_relay_contact_become_one_rendered_batch(self):
        from relay_core import bulk_timeline
        doc = _dict(name='Winter launch', channel='WA', template_name='notice', language='en_US')
        template = dict(POSITIONAL, components=[*POSITIONAL['components'], {'type': 'FOOTER', 'text': 'Reply STOP to opt out'},
                        {'type': 'BUTTONS', 'buttons': [{'type': 'QUICK_REPLY', 'text': 'Stop'}]}])
        components = [{'type': 'header', 'parameters': [{'type': 'text', 'text': 'Asha'}]},
                      {'type': 'body', 'parameters': [{'type': 'text', 'text': 'Asha'}, {'type': 'text', 'text': 'Ten'}]}]
        rows = [_dict(request_key=f'bulk-k-{i}', destination=f'91987654321{i}', message={'components': components}) for i in range(3)]
        db = Mock()
        fake = SimpleNamespace(db=db, session=_dict(user='manager@example.invalid'), _dict=_dict,
                               get_all=Mock(return_value=[]),
                               utils=SimpleNamespace(now_datetime=lambda: '2026-10-26 10:00:00'))
        order = []
        db.sql.side_effect = lambda query, values: order.append('lock contacts')
        fake.get_all.side_effect = lambda *args, **kwargs: order.append('read') or []
        with patch.object(bulk_timeline, 'frappe', fake), \
                patch('relay_core.whatsapp_receipts.lock_endpoints', return_value={'919876543210': 'RELAY-CON-A', '919876543212': 'RELAY-CON-B'}), \
                patch('relay_core.inbox.message_created') as activity, patch('relay_core.realtime.readers_changed') as published:
            bulk_timeline.record(doc, {'template': template}, rows, 41)
        self.assertEqual(order, ['lock contacts', 'read'])  # Snapshot isolation refuses a lock taken after a read.
        self.assertIn('FOR UPDATE', db.sql.call_args.args[0])
        self.assertEqual(sorted(db.sql.call_args.args[1][0]), ['RELAY-CON-A', 'RELAY-CON-B'])
        values = db.bulk_insert.call_args.args[2]
        self.assertTrue(db.bulk_insert.call_args.kwargs['ignore_duplicates'])
        self.assertEqual([(v[0], v[6], v[16]) for v in values], [('RELAY-MSG-0000000041', 'RELAY-CON-A', 'bulk-k-0'),
                                                                 ('RELAY-MSG-0000000042', 'RELAY-CON-B', 'bulk-k-2')])
        data = json.loads(values[0][12])
        self.assertEqual(values[0][10], 'Ten and Asha')
        self.assertEqual((data['campaign'], data['template']['header'], data['template']['footer'], data['template']['buttons']),
                         ('Winter launch', 'Hello Asha', 'Reply STOP to opt out', ['Stop']))
        self.assertEqual(activity.call_count, 2)
        published.assert_called_once_with({'kind': 'messages'}, 'Relay Message')

    def test_names_are_reserved_in_a_transaction_of_their_own(self):
        from relay_core import bulk_timeline
        order = []
        db = Mock()
        db.commit.side_effect = lambda: order.append('commit')
        db.sql.side_effect = lambda query, values: order.append(('add', values))
        with patch.object(bulk_timeline, 'frappe', SimpleNamespace(db=db)), \
                patch.object(bulk_timeline, 'getseries', side_effect=lambda key, digits: order.append('lock') or '0000000041'):
            self.assertEqual(bulk_timeline.reserve(50), 41)
        self.assertEqual(order, ['commit', 'lock', ('add', (49, 'RELAY-MSG-')), 'commit'])

    def test_bulk_updates_move_timeline_messages_forward_with_quote_keys(self):
        from relay_core import bulk_timeline
        from relay_core.message_updates import provider_key
        db = Mock()
        messages = [_dict(name='MSG-A', source_key='a', channel='WA', sender_endpoint='919876543210', relay_contact='CON-A'),
                    _dict(name='MSG-B', source_key='b', channel='WA', sender_endpoint='919876543211', relay_contact='CON-A')]
        fake = SimpleNamespace(db=db, get_all=Mock(return_value=messages))
        with patch.object(bulk_timeline, 'frappe', fake), patch('relay_core.realtime.contact_changed') as contact_changed, \
                patch('relay_core.realtime.readers_changed') as published:
            bulk_timeline.apply([{'key': 'a', 'status': 'Read', 'message_id': 'wamid.a', 'reason': ''},
                                 {'key': 'b', 'status': 'Cancelled', 'message_id': '', 'reason': ''},
                                 {'key': 'c', 'status': 'Queued', 'message_id': '', 'reason': ''}])
        failed, read = [call.args for call in db.sql.call_args_list]
        self.assertEqual(read[1], ('MSG-A', 'wamid.a', provider_key('WA', '919876543210', 'wamid.a'), '', 'Read',
                                   ('Pending', 'Sent', 'Failed', 'Delivered')))
        self.assertEqual(failed[1], ('MSG-B', '', '', 'Cancelled before sending', 'Failed', ('Pending', 'Sent')))
        self.assertIn('m.delivery_error=u.error', failed[0])
        self.assertIn("m.delivery_error=''", read[0])
        published.assert_called_once()
        # An open thread re-reads only the messages whose status moved.
        contact_changed.assert_called_once_with('CON-A', messages=['MSG-A', 'MSG-B'])


if __name__ == '__main__':
    unittest.main()
