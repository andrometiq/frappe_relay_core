"""Sheet contact enrollment and private template header resolution and retries."""
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import frappe
from frappe import _dict
from relay_core import bulk_campaigns as bulk, bulk_sheet, campaign_media, contact_lifecycle, locks
from site_file_limit import use_relay_file_limit

NUMBER = '919876543210'
FIELDS = bulk_sheet.template_fields({'components': [{'type': 'HEADER', 'format': 'IMAGE'}]})


def attachment(mode='static', *names):
    return {'mode': mode, 'files': [{'file_url': '/private/files/' + name, 'filename': name} for name in names]}


def setUpModule():
    use_relay_file_limit()


class SheetContactTests(unittest.TestCase):
    def setUp(self):
        self.fake = SimpleNamespace(QueryDeadlockError=frappe.QueryDeadlockError, db=Mock(get_value=Mock(return_value=None)), cache=SimpleNamespace(lock=MagicMock(), make_key=str))
        self.enterContext(patch.object(bulk, 'frappe', self.fake))
        self.enterContext(patch.object(locks, 'frappe', self.fake))
        self.sibling = self.enterContext(patch.object(contact_lifecycle, 'sibling_contact', return_value=None))
        self.create = self.enterContext(patch.object(contact_lifecycle, 'whatsapp_contact', return_value='RELAY-C1'))

    def test_length_possible_but_invalid_number_is_not_enrolled(self):
        for number in ('9199999787611', '911234567890', '914423456789'):
            self.assertEqual(bulk.sheet_contact('WA', number), ('invalid', 'Invalid phone number'))
        self.create.assert_not_called()
        self.fake.cache.lock.assert_not_called()

    def test_new_number_uses_shared_helper_and_commits_before_unlock(self):
        events = []
        lock = self.fake.cache.lock.return_value
        lock.__enter__.side_effect = lambda: events.append('lock')
        lock.__exit__.side_effect = lambda *args: events.append('unlock')
        self.fake.db.commit.side_effect = lambda: events.append('commit')
        self.create.side_effect = lambda *args, **kwargs: events.append('create') or 'RELAY-C1'
        self.assertEqual(bulk.sheet_contact('WA', NUMBER), ('created', None))
        self.create.assert_called_once_with('WA', NUMBER, '', locked=True)
        self.assertEqual(events, ['lock', 'commit', 'create', 'commit', 'unlock'])
        self.fake.db.get_value.assert_called_once_with('Relay Contact Endpoint',
            {'endpoint_key': contact_lifecycle.endpoint_key('WA', NUMBER)}, ['relay_contact', 'verified'], as_dict=True, for_update=True)

    def test_the_sheet_names_only_a_contact_it_makes(self):
        bulk.sheet_contact('WA', NUMBER, ' Asha <b>\u202eTraders\n ')
        self.create.assert_called_once_with('WA', NUMBER, 'Asha bTraders', locked=True)
        self.create.reset_mock()
        self.fake.db.get_value.return_value = _dict(relay_contact='RELAY-C1', verified=1)
        bulk.sheet_contact('WA', NUMBER, 'Another name')
        self.create.assert_not_called()

    def test_a_reminder_makes_the_chat_with_the_name_from_the_sheet(self):
        from relay_core.flows import template_sends
        with patch.object(template_sends, 'frappe', Mock(get_all=Mock(return_value=['919876500001']))), \
                patch.object(bulk, 'sheet_contact') as contact:
            template_sends.add_to_contacts('WA', {'919876500001': 'Known', '919876500002': 'Asha'})
        contact.assert_called_once_with('WA', '919876500002', 'Asha')

    def test_existing_number_and_opt_out_are_never_rewritten(self):
        self.fake.db.get_value.return_value = _dict(relay_contact='RELAY-C1', verified=1, marketing_opt_out=1)
        self.assertEqual(bulk.sheet_contact('WA', NUMBER), ('existing', None))
        self.create.assert_not_called()
        self.fake.db.set_value.assert_not_called()

    def test_revoked_binding_stays_revoked(self):
        self.fake.db.get_value.return_value = _dict(relay_contact='RELAY-C1', verified=0)
        self.assertEqual(bulk.sheet_contact('WA', NUMBER), ('existing', 'Endpoint verification revoked'))
        self.create.assert_not_called()

    def test_sibling_contact_gets_endpoint_without_another_person(self):
        self.sibling.return_value = 'RELAY-C1'
        self.assertEqual(bulk.sheet_contact('WA', NUMBER), ('created', None))
        self.create.assert_not_called()

    def test_ambiguous_binding_blocks_the_row(self):
        self.create.return_value = None
        self.assertEqual(bulk.sheet_contact('WA', NUMBER), ('existing', 'Contact binding needs review'))

    def test_failed_enrollment_rolls_back(self):
        self.create.side_effect = RuntimeError('failed')
        with self.assertRaisesRegex(RuntimeError, 'failed'):
            bulk.sheet_contact('WA', NUMBER)
        self.fake.db.rollback.assert_called_once()

    def test_a_name_the_contacts_refuse_leaves_the_number_as_the_name(self):
        self.create.side_effect = [frappe.NameError('There were some errors setting the name'), 'RELAY-C1']
        self.assertEqual(bulk.sheet_contact('WA', NUMBER, 'New Contact'), ('created', None))
        self.assertEqual([call.args[2] for call in self.create.call_args_list], ['New Contact', ''])
        self.fake.db.rollback.assert_called_once()

    def test_two_imports_that_meet_keep_the_name(self):
        self.create.side_effect = [frappe.QueryDeadlockError('1020'), frappe.QueryDeadlockError('1020'), 'RELAY-C1']
        with patch.object(bulk.time, 'sleep'):
            self.assertEqual(bulk.sheet_contact('WA', NUMBER, 'Asha'), ('created', None))
        self.assertEqual([call.args[2] for call in self.create.call_args_list], ['Asha'] * 3)

    def test_concurrent_imports_share_one_creation_path(self):
        lock, existing = threading.Lock(), []
        self.fake.cache.lock.side_effect = lambda *args, **kwargs: lock
        self.fake.db.get_value.side_effect = lambda *args, **kwargs: existing[0] if existing else None
        def create(*args, **kwargs):
            existing.append(_dict(relay_contact='RELAY-C1', verified=1))
            return 'RELAY-C1'
        self.create.side_effect = create
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: bulk.sheet_contact('WA', NUMBER), range(20)))
        self.assertEqual(results.count(('created', None)), 1)
        self.assertEqual(results.count(('existing', None)), 19)
        self.create.assert_called_once()

    def test_invalid_and_duplicate_rows_are_counted_without_duplicate_creation(self):
        doc = _dict(name='Sheet', source_file='/private/files/people.csv', channel='WA', country='IN',
                    arguments=json.dumps({'fields': []}), column_map=json.dumps({'phone': 'First', 'fields': {}, 'fixed': {}}))
        rows = [(2, {'First': NUMBER}), (3, {'First': '+91 98765 43210'}), (4, {'First': 'bad'})]
        with patch.object(bulk, 'insert_chunk') as insert:
            bulk.add_rows(doc, rows, set())
        values = insert.call_args.args[1]
        self.assertEqual([row[2]['contact_status'] for row in values], ['created', 'existing', 'invalid'])
        self.assertEqual([row[3] for row in values], [None, 'Duplicate row', 'Invalid phone number'])
        self.create.assert_called_once()

    def test_same_number_with_different_values_is_not_a_duplicate(self):
        doc = _dict(name='Sheet', source_file='/private/files/people.csv', channel='WA', country='IN',
                    arguments=json.dumps({'fields': [{'key': 'name', 'label': 'Name'}]}),
                    column_map=json.dumps({'phone': 'First', 'fields': {'name': 'Name'}, 'fixed': {}}))
        rows = [(2, {'First': NUMBER, 'Name': 'Asha'}), (3, {'First': NUMBER, 'Name': 'Ravi'}),
                (4, {'First': NUMBER, 'Name': 'Asha'})]
        with patch.object(bulk, 'insert_chunk') as insert:
            bulk.add_rows(doc, rows, set())
        self.assertEqual([row[3] for row in insert.call_args.args[1]], [None, None, 'Duplicate row'])

    def test_first_column_overrides_phone_name_guess_for_sheets_only(self):
        self.assertEqual(bulk_sheet.suggest(['Recipients', 'Phone'], [], first_phone=True)['phone'], 'Recipients')
        self.assertEqual(bulk_sheet.suggest(['Recipients', 'Phone'], [])['phone'], 'Phone')

    def test_held_rows_use_excel_normalisation_and_mobile_validation(self):
        doc = _dict(name='Sheet', country='IN', column_map=json.dumps({'phone': 'Mobile'}))
        rows = list(enumerate({'Mobile': value} for value in
                             ('919876543210.0', '9.19876543210E+11', '9199999787611', '914423456789')))
        self.fake.get_all = Mock(return_value=[_dict(destination=NUMBER, arguments=json.dumps({'values': {'name': 'Asha'}}))])
        self.assertEqual(bulk.held_rows(doc, rows), {bulk.row_key(NUMBER, {'values': {'name': 'Asha'}})})
        self.assertEqual(self.fake.get_all.call_args.kwargs['filters']['destination'], ['in', [NUMBER]])


class HeaderResolutionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.files = {}
        self.enterContext(patch.object(bulk, 'uploaded_file', side_effect=lambda url: self.files[url]))
        self.enterContext(patch('relay_core.template_media.frappe.throw', side_effect=ValueError))

    def file(self, name, raw=b'\x89PNG\r\n\x1a\n', private=1):
        path = self.root / name
        path.write_bytes(raw)
        file = _dict(file_name=name, file_url='/private/files/' + name, is_private=private, get_content=lambda encodings: path.read_bytes())
        self.files[file.file_url] = file
        return file

    def test_static_file_is_used_for_every_number(self):
        self.file('offer.png')
        result = campaign_media.resolve(attachment('static', 'offer.png'), 'image', {NUMBER, '919876543211'}, 'IN')
        self.assertEqual(list(result.values()), [(attachment('static', 'offer.png')['files'][0], None)] * 2)

    def test_dynamic_full_and_national_number_matches(self):
        for name in (NUMBER + '.png', '9876543210.jpg', '98765 43210.jpg', '+91 98765-43210.png',
                     '09876543210.jpg', '(+91) 98765 43210.png', '91-9876543210.png',
                     '919876543210.0.png'):
            self.file(name, b'\xff\xd8\xff' if name.endswith('.jpg') else b'\x89PNG\r\n\x1a\n')
            result = campaign_media.resolve(attachment('dynamic', name), 'image', {NUMBER}, 'IN')
            self.assertEqual(result[NUMBER], (attachment('dynamic', name)['files'][0], None))

    def test_missing_and_duplicate_matches_are_blocked(self):
        self.file(NUMBER + '.png')
        self.file('9876543210.jpg', b'\xff\xd8\xff')
        result = campaign_media.resolve(attachment('dynamic', NUMBER + '.png', '9876543210.jpg'), 'image', {NUMBER, '919876543211'}, 'IN')
        self.assertEqual(result[NUMBER][1], 'Duplicate header attachments')
        self.assertEqual(result['919876543211'][1], 'Missing header attachment')

    def test_sheet_and_json_rows_share_normalisation_with_header_files(self):
        name = '98765 43210.jpg'
        self.file(name, b'\xff\xd8\xff')
        mapping = {'phone': 'Mobile', 'fields': {}, 'fixed': {}, 'header_attachment': attachment('dynamic', name)}
        rows = list(enumerate(({'Mobile': value} for value in
                              ('919876543210.0', '9.19876543210E+11', '9199999787611', '914423456789')), 2))
        for source in (None, '/private/files/local-only-phones.csv'):
            doc = _dict(name='Sheet', source_file=source, channel='WA', country='IN',
                        arguments=json.dumps({'fields': FIELDS}), column_map=json.dumps(mapping))
            with self.subTest(source=source), patch.object(bulk, 'insert_chunk') as insert, \
                    patch.object(bulk, 'recipient_rows', return_value=iter(rows)), \
                    patch.object(bulk, 'sheet_contact', return_value=('created', None)) as enroll:
                bulk.add_rows(doc, iter(rows), set())
            found = insert.call_args.args[1]
            self.assertEqual([row[3] for row in found],
                             [None, bulk_sheet.SCIENTIFIC_PHONE, 'Invalid phone number', 'Invalid phone number'])
            self.assertEqual(found[0][1], NUMBER)
            self.assertEqual(found[0][2]['values']['header_media'], mapping['header_attachment']['files'][0])
            self.assertEqual(enroll.call_count, 1 if source else 0)

    def test_invalid_stems_are_ignored(self):
        for stem in ('9199999787611', '1234567890', '914423456789', 'offer', '9.198765432101E+10'):
            with self.subTest(stem=stem):
                name = stem + '.png'
                self.file(name)
                result = campaign_media.resolve(attachment('dynamic', name), 'image', {NUMBER}, 'IN')
                self.assertEqual(result[NUMBER], (None, 'Missing header attachment'))

    def test_national_names_use_the_campaign_region(self):
        self.file('07911 123456.png')
        value = attachment('dynamic', '07911 123456.png')
        number = '447911123456'
        self.assertIsNone(campaign_media.resolve(value, 'image', {number}, 'GB')[number][1])
        self.assertEqual(campaign_media.resolve(value, 'image', {number}, 'IN')[number][1], 'Missing header attachment')

    def test_wrong_type_and_empty_or_large_files_are_blocked(self):
        for name, raw, reason in [(NUMBER + '.pdf', b'%PDF-1.4', 'Wrong file type'),
                                  (NUMBER + '.png', b'', 'Header attachment is empty'),
                                  (NUMBER + '.png', b'\x89PNG\r\n\x1a\n' + b'x' * 9, 'Header attachment must be at most 16 bytes')]:
            self.file(name, raw)
            with patch('relay_core.file_limits.get_max_bytes', return_value=16):
                result = campaign_media.resolve(attachment('dynamic', name), 'image', {NUMBER}, 'IN')
            self.assertIn(reason, result[NUMBER][1])

    def test_header_file_at_the_limit_is_used(self):
        name = NUMBER + '.png'
        self.file(name, b'\x89PNG\r\n\x1a\n' + b'x' * 8)
        with patch('relay_core.file_limits.get_max_bytes', return_value=16):
            self.assertIsNone(campaign_media.resolve(attachment('dynamic', name), 'image', {NUMBER}, 'IN')[NUMBER][1])

    def test_video_and_document_use_registry_types(self):
        for kind, suffix in [('video', 'mp4'), ('document', 'pdf')]:
            name = NUMBER + '.' + suffix
            self.file(name, b'\x00\x00\x00\x18ftypmp42' if kind == 'video' else b'%PDF-1.4')
            self.assertIsNone(campaign_media.resolve(attachment('dynamic', name), kind, {NUMBER}, 'IN')[NUMBER][1])

    def test_renamed_file_content_is_rejected_before_send(self):
        self.file(NUMBER + '.png', b'%PDF-1.4')
        result = campaign_media.resolve(attachment('dynamic', NUMBER + '.png'), 'image', {NUMBER}, 'IN')
        self.assertEqual(result[NUMBER][1], 'Wrong file content for image header')

    def test_public_file_and_disguised_extension_are_rejected(self):
        self.file('offer.png', private=0)
        with self.assertRaisesRegex(ValueError, 'private'):
            campaign_media.checked_file(attachment('static', 'offer.png')['files'][0], 'image')
        self.files['/private/files/offer.png'].is_private = 1
        with self.assertRaisesRegex(ValueError, 'Wrong file type'):
            campaign_media.checked_file({'file_url': '/private/files/offer.png', 'filename': 'offer.pdf'}, 'image')

    def test_permission_denial_blocks_matching_rows(self):
        with patch.object(bulk, 'uploaded_file', side_effect=frappe.PermissionError):
            result = campaign_media.resolve(attachment('dynamic', NUMBER + '.png'), 'image', {NUMBER}, 'IN')
        self.assertEqual(result[NUMBER][1], 'Header attachment unavailable')

    def test_large_dynamic_preview_checks_each_file_only_once(self):
        numbers = {'919876' + str(n).zfill(6) for n in range(5000)}
        value = attachment('dynamic', *(number + '.png' for number in numbers))
        with patch.object(campaign_media, 'checked_file', return_value=(None, 'image/png')) as checked:
            result = campaign_media.resolve(value, 'image', numbers, 'IN')
        self.assertEqual(checked.call_count, 5000)
        self.assertEqual(len(result), 5000)
        self.assertTrue(all(problem is None for _, problem in result.values()))

    def test_mapping_rejects_zip_traversal_and_multiple_static_sources(self):
        for value in [attachment('dynamic', 'contacts.zip'), attachment('dynamic', '../escape.zip'),
                      attachment('dynamic', '..\\escape.png'), attachment('static', 'a.png', 'b.png')]:
            with self.assertRaises(ValueError):
                campaign_media.check_attachment(value, FIELDS)
        with self.assertRaises(ValueError):
            bulk_sheet.check_mapping({'phone': 'Mobile', 'fields': {}, 'fixed': {'header_media': 'https://example.com/a.jpg'},
                'header_attachment': attachment('static', 'a.png')}, ['Mobile'], FIELDS)

    def test_local_file_values_and_legacy_api_urls_build_the_right_components(self):
        mapping = bulk_sheet.check_mapping({'phone': 'Mobile', 'header_attachment': attachment('static', 'a.png')}, ['Mobile'], FIELDS)
        _, values, problem = bulk_sheet.prepare_row({'Mobile': NUMBER}, mapping, FIELDS, 'IN', attachment('static', 'a.png')['files'][0])
        self.assertIsNone(problem)
        self.assertEqual(bulk_sheet.build_components(FIELDS, values['values'], {'id': '555'})[0]['parameters'][0]['image'], {'id': '555'})
        legacy = bulk_sheet.check_mapping({'phone': 'Mobile', 'fixed': {'header_media': 'https://example.com/a.jpg'}}, ['Mobile'], FIELDS)
        _, values, problem = bulk_sheet.prepare_row({'Mobile': NUMBER}, legacy, FIELDS, 'IN')
        self.assertIsNone(problem)
        self.assertEqual(bulk_sheet.build_components(FIELDS, values['values'])[0]['parameters'][0]['image'], {'link': 'https://example.com/a.jpg'})

    def test_document_header_link_carries_its_file_name(self):
        fields = bulk_sheet.template_fields({'components': [{'type': 'HEADER', 'format': 'DOCUMENT'}]})
        link = 'https://example.com/files/Price%20List%20(1%20Dec).pdf'
        document = bulk_sheet.build_components(fields, {'header_media': link})[0]['parameters'][0]['document']
        self.assertEqual(document, {'link': link, 'filename': 'Price List (1 Dec).pdf'})
        uploaded = bulk_sheet.build_components(fields, {'header_media': link}, {'id': '555'})[0]['parameters'][0]['document']
        self.assertEqual(uploaded, {'id': '555'})
        self.assertEqual(bulk_sheet.link_filename('https://example.com/'), 'document.pdf')


class HeaderSendTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = self.root / 'offer.png'; path.write_bytes(b'\x89PNG\r\n\x1a\n')
        self.file = _dict(file_name='offer.png', get_content=lambda encodings: path.read_bytes())
        self.now = frappe.utils.get_datetime('2026-10-29 12:00:00')
        self.doc = _dict(name='Sheet', channel='WA', template_name='offer', language='en', arguments=json.dumps({'fields': FIELDS}),
            column_map=json.dumps({'header_attachment': attachment('static', 'offer.png')}))
        self.cached = {}
        self.fake = SimpleNamespace(db=Mock(), utils=SimpleNamespace(now_datetime=lambda: self.now,
            get_datetime=frappe.utils.get_datetime, add_to_date=frappe.utils.add_to_date),
            cache=SimpleNamespace(get_value=self.cached.get,
                                  set_value=lambda key, value, expires_in_sec: self.cached.__setitem__(key, value)))
        self.enterContext(patch.object(bulk, 'frappe', self.fake))
        self.enterContext(patch.object(campaign_media, 'checked_file', return_value=(self.file, 'image/png')))
        self.enterContext(patch.object(bulk.whatsapp, 'prepare', side_effect=lambda operation, args: {'operation': operation, **args}))
        self.enterContext(patch.object(bulk, 'hub_arguments', side_effect=lambda channel, args: args))
        self.hub = Mock(execute=Mock(return_value={'id': '555'}))

    def rows(self, count=2):
        return [_dict(name='R' + str(n), destination=NUMBER, arguments=json.dumps({'values': {'header_media': attachment('static', 'offer.png')['files'][0]}})) for n in range(count)]

    def test_static_provider_upload_once_and_all_rows_send_id(self):
        rows = bulk.prepare_messages(self.hub, self.doc, {'fields': FIELDS}, self.rows())
        self.hub.execute.assert_called_once()
        self.assertEqual([row.message['components'][0]['parameters'][0]['image'] for row in rows], [{'id': '555'}] * 2)
        bulk.prepare_messages(self.hub, self.doc, {'fields': FIELDS}, self.rows())
        self.hub.execute.assert_called_once()

    def test_dynamic_upload_is_persisted_and_reused_after_retry(self):
        self.doc.column_map = json.dumps({'header_attachment': attachment('dynamic', 'offer.png')})
        rows = self.rows(1)
        bulk.prepare_messages(self.hub, self.doc, {'fields': FIELDS}, rows)
        self.assertEqual(json.loads(rows[0].arguments)['header_upload']['id'], '555')
        self.fake.db.commit.assert_called_once()
        bulk.prepare_messages(self.hub, self.doc, {'fields': FIELDS}, rows)
        self.hub.execute.assert_called_once()
        self.now = frappe.utils.add_to_date(self.now, days=30)
        bulk.prepare_messages(self.hub, self.doc, {'fields': FIELDS}, rows)
        self.assertEqual(self.hub.execute.call_count, 2)

    def test_expired_send_slice_defers_media_without_uploading(self):
        with patch.object(bulk.time, 'monotonic', return_value=20):
            self.assertEqual(bulk.prepare_messages(self.hub, self.doc, {'fields': FIELDS}, self.rows(), deadline=10), [])
        self.hub.execute.assert_not_called()

    def test_missing_file_is_never_sent(self):
        rows = self.rows(1); rows[0].arguments = json.dumps({'values': {}})
        self.assertEqual(bulk.prepare_messages(self.hub, self.doc, {'fields': FIELDS}, rows), [])
        self.hub.execute.assert_not_called()
        self.assertEqual(self.fake.db.set_value.call_args.args[2]['status'], 'Skipped')

    def test_deduplicated_file_urls_keep_each_rows_document_name(self):
        first = {'file_url': '/private/files/shared.pdf', 'filename': NUMBER + '.pdf'}
        second = {**first, 'filename': '919876543211.pdf'}
        fields = bulk_sheet.template_fields({'components': [{'type': 'HEADER', 'format': 'DOCUMENT'}]})
        self.doc.arguments = json.dumps({'fields': fields})
        self.doc.column_map = json.dumps({'header_attachment': {'mode': 'dynamic', 'files': [first, second]}})
        rows = [_dict(name='R' + str(i), destination=NUMBER, arguments=json.dumps({'values': {'header_media': item}}))
                for i, item in enumerate([first, second])]
        result = bulk.prepare_messages(self.hub, self.doc, {'fields': fields}, rows)
        self.assertEqual([row.message['components'][0]['parameters'][0]['document']['filename'] for row in result],
                         [first['filename'], second['filename']])

    def test_provider_failure_never_produces_a_message(self):
        self.hub.execute.side_effect = bulk.whatsapp.HubError('unavailable')
        rows = self.rows(1)
        with self.assertRaises(bulk.whatsapp.HubError):
            bulk.prepare_messages(self.hub, self.doc, {'fields': FIELDS}, rows)
        self.assertIsNone(rows[0].message)

    def test_test_mode_blocks_header_upload_before_network(self):
        from relay_core import test_mode
        from relay_core.hub import HubClient
        hub = HubClient('https://hub.example/mcp', 'x' * 64)
        def throw(message, exception):
            raise exception(message)
        with patch.object(test_mode, 'is_enabled', return_value=True), patch.object(frappe, 'throw', throw), \
                patch.object(hub.opener, 'open') as opened:
            with self.assertRaises(test_mode.TestModeBlocked):
                bulk.upload_media_file(hub, 'WA', self.file, 'image/png', 'image')
        opened.assert_not_called()

    def test_invalid_provider_id_is_rejected(self):
        self.hub.execute.return_value = {'id': 'not-an-id'}
        with self.assertRaises(bulk.whatsapp.HubError):
            bulk.prepare_messages(self.hub, self.doc, {'fields': FIELDS}, self.rows(1))

    def named_rows(self, *values):
        self.doc.column_map = json.dumps({'header_attachment': attachment('named', 'offer.png')})
        return [_dict(name=f'N{index}', destination=NUMBER, arguments=json.dumps({'values': {'header_media': value}}))
                for index, value in enumerate(values)]

    def test_reused_file_uploads_once_across_batches_and_links_never_upload(self):
        item = attachment('named', 'offer.png')['files'][0]
        link = 'https://cdn.example.com/offer.png'
        rows = bulk.prepare_messages(self.hub, self.doc, {'fields': FIELDS}, self.named_rows(item, item, link))
        later = bulk.prepare_messages(self.hub, self.doc, {'fields': FIELDS}, self.named_rows(item))
        self.hub.execute.assert_called_once()
        self.assertEqual([row.message['components'][0]['parameters'][0]['image'] for row in [*rows, *later]],
                         [{'id': '555'}, {'id': '555'}, {'link': link}, {'id': '555'}])
        self.assertEqual({json.loads(row.arguments).get('header_upload', {}).get('id') for row in rows[:2]}, {'555'})

    def test_shared_upload_keeps_its_age(self):
        item = attachment('named', 'offer.png')['files'][0]
        bulk.prepare_messages(self.hub, self.doc, {'fields': FIELDS}, self.named_rows(item))
        uploaded_at = next(iter(self.cached.values()))['at']
        self.now = frappe.utils.add_to_date(self.now, days=5)
        rows = bulk.prepare_messages(self.hub, self.doc, {'fields': FIELDS}, self.named_rows(item))
        self.assertEqual(json.loads(rows[0].arguments)['header_upload']['at'], uploaded_at)
        self.hub.execute.assert_called_once()

    def test_file_outside_the_campaign_is_never_sent(self):
        foreign = {'file_url': '/private/files/other.png', 'filename': 'other.png'}
        self.assertEqual(bulk.prepare_messages(self.hub, self.doc, {'fields': FIELDS}, self.named_rows(foreign)), [])
        self.hub.execute.assert_not_called()


class HeaderColumnTests(unittest.TestCase):
    """Each row's header cell names a file in the ZIP or gives an HTTPS link."""
    COLUMN = bulk_sheet.header_column(FIELDS[0])

    def setUp(self):
        self.value = attachment('named', 'offer-1.png', 'offer-2.png')
        self.mapping = bulk_sheet.check_mapping({'phone': 'Mobile', 'fields': {'header_media': self.COLUMN},
                                                 'header_attachment': self.value}, ['Mobile', self.COLUMN], FIELDS)
        self.files = {item['filename'].casefold(): (item, None) for item in self.value['files']}

    def row(self, cell):
        return bulk_sheet.prepare_row({'Mobile': NUMBER, self.COLUMN: cell}, self.mapping, FIELDS, 'IN', zip_files=self.files)

    def test_rows_send_their_own_zip_file_a_reused_one_or_a_link(self):
        first, second = self.value['files']
        for cell, expected in (('offer-1.png', first), ('folder/OFFER-2.PNG', second), ('offer-1.png', first),
                               ('https://cdn.example.com/a/offer.jpg', 'https://cdn.example.com/a/offer.jpg'),
                               ('https://cdn.example.com/render?id=7', 'https://cdn.example.com/render?id=7')):
            _, values, problem = self.row(cell)
            self.assertIsNone(problem, cell)
            self.assertEqual(values['values']['header_media'], expected)

    def test_each_bad_cell_names_its_reason(self):
        self.files['bad.png'] = (None, 'Wrong file content for image header')
        for cell, reason in (('missing.png', 'Header file missing.png is not in the ZIP'),
                             ('bad.png', 'Wrong file content for image header'),
                             ('http://cdn.example.com/a.png', 'Header image attachment must be an HTTPS link'),
                             ('https://relay.localhost/a.png', 'Header image attachment must be a public link'),
                             ('https://10.0.0.5/a.png', 'Header image attachment must be a public link'),
                             ('https://cdn.example.com/a.mp4', 'Wrong file type for image header'),
                             ('', 'Missing Header image attachment')):
            self.assertEqual(self.row(cell)[2], reason, cell)
            self.assertEqual(bulk.friendly_reason(reason, FIELDS), reason)

    def test_named_files_need_a_header_column_and_report_unused_or_bad_files(self):
        with self.assertRaisesRegex(ValueError, 'column'):
            bulk_sheet.check_mapping({'phone': 'Mobile', 'header_attachment': self.value}, ['Mobile'], FIELDS)
        value = {**self.value, 'rejected': [{'filename': 'big.png', 'reason': 'Header attachment must be at most 5 MB'}]}
        self.assertIs(campaign_media.check_attachment(value, FIELDS), value)
        issues = []
        with patch.object(campaign_media, 'checked_file'):
            files = campaign_media.named_files(value, 'image', {'offer-1.png', 'big.png'}, issues)
        self.assertEqual(files['offer-1.png'], (value['files'][0], None))
        self.assertEqual(files['big.png'], (None, 'Header attachment must be at most 5 MB'))
        self.assertEqual(issues, [{'filename': 'offer-2.png', 'reason': 'No row names this file'},
                                  {'filename': 'big.png', 'reason': 'Header attachment must be at most 5 MB'}])

    def test_plain_sheet_rows_send_links_and_file_names_need_a_zip(self):
        mapping = bulk_sheet.check_mapping({'phone': 'Mobile', 'fields': {'header_media': self.COLUMN}}, ['Mobile', self.COLUMN], FIELDS)
        row = {'Mobile': NUMBER, self.COLUMN: 'offer.png'}
        self.assertEqual(bulk_sheet.prepare_row(row, mapping, FIELDS, 'IN')[2], 'Header file offer.png is not in the ZIP')
        row[self.COLUMN] = 'https://cdn.example.com/offer.png'
        self.assertIsNone(bulk_sheet.prepare_row(row, mapping, FIELDS, 'IN')[2])

    def test_suggestion_maps_the_template_column(self):
        mapping = bulk_sheet.suggest(['mobile number', self.COLUMN], FIELDS, first_phone=True)
        self.assertEqual(mapping['fields'], {'header_media': self.COLUMN})
