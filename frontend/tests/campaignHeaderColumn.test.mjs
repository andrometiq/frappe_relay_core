import test from 'node:test';
import assert from 'node:assert/strict';
import { headerFilesNotice, missingMapping } from '../src/services/campaignProgress.js';

const fields = [{ key: 'header_media', label: 'Header image attachment', media: 'image' }];

test('a ZIP still needs the header column that names each row file', () => {
  const attachment = { mode: 'named', files: [{ filename: 'offer.png', file_url: '/private/files/offer.png' }] };
  assert.deepEqual(missingMapping(fields, { phone: 'Mobile', fields: {}, header_attachment: attachment }), ['Header image attachment']);
  assert.deepEqual(missingMapping(fields, { phone: 'Mobile', fields: { header_media: 'Header image' }, header_attachment: attachment }), []);
});

test('the notice counts the files that came with the sheet and the ones that cannot be used', () => {
  assert.equal(headerFilesNotice(null, 'image'), 'The sheet came without pictures, so each row needs an https link to one.');
  assert.equal(headerFilesNotice({ files: [{}], rejected: [] }, 'video'), '1 video came with the sheet.');
  assert.equal(headerFilesNotice({ files: [{}, {}, {}], rejected: [{}] }, 'document'), '3 PDFs came with the sheet. 1 PDF cannot be used.');
  assert.equal(headerFilesNotice({ files: [], rejected: [{}] }, 'document'), '1 PDF cannot be used.');
});
