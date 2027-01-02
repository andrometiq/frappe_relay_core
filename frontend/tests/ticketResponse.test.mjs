import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { closedWindow, fileAccept, fileChoice, isDone, responseBlocked, responseData, responseNotice } from '../src/services/ticketResponse.js'
import { templateParameterDescriptors } from '../src/services/templateParameters.js'

const open = { provider: 'WhatsApp', label: 'Shop', channel: 'CH-1', window: { open: true }, kinds: ['text', 'template'] }
const closed = { ...open, window: { open: false }, kinds: ['template'] }
const telegram = { provider: 'Telegram', label: 'Support bot', channel: 'CH-2', window: { open: true }, kinds: ['text'] }
const template = { id: 't1', name: 'order_update', language: 'en', components: [{ type: 'BODY', text: 'Order {{1}} ships {{2}}' }] }

test('a closed window speaks for the chat\'s own channel and offers a template only where it has them', () => {
  assert.equal(closedWindow(null), null)
  assert.equal(closedWindow(open), null)
  assert.equal(closedWindow(telegram), null)
  assert.deepEqual(closedWindow({ ...closed, window_hours: 24 }), { title: '24-hour reply window closed', template: true, text: 'Send an approved template to continue.' })
  const instagram = { provider: 'Instagram', window_hours: 24, kinds: [] }
  assert.deepEqual(closedWindow(instagram), { title: '24-hour reply window closed', template: false, text: 'You can reply when the customer writes again.' })
  assert.equal(closedWindow({ provider: 'Messenger', window_hours: 0, kinds: [] }).title, 'Messenger takes no reply now')
})

test('the send button says what is missing', () => {
  assert.equal(responseBlocked({ chat: null, kind: 'text', text: 'Hi' }), 'Loading the ticket chat')
  assert.equal(responseBlocked({ chat: closed, kind: 'text', text: 'Hi' }), 'Choose an approved template')
  assert.equal(responseBlocked({ chat: closed, kind: 'template', text: '' }), 'Choose a template first')
  assert.equal(responseBlocked({ chat: closed, kind: 'template', text: '', template }), '')
  assert.equal(responseBlocked({ chat: open, kind: 'text', text: '  ' }), 'Type an answer first')
  assert.equal(responseBlocked({ chat: telegram, kind: 'text', text: 'x'.repeat(4097) }), 'The answer is too long')
  assert.equal(responseBlocked({ chat: telegram, kind: 'text', text: 'It ships today' }), '')
})

const capabilities = { max_file_bytes: 1000, channels: { Chat: { media: { photo: ['image/jpeg'], audio: ['audio/mpeg'], document: ['application/pdf', 'image/jpeg'] }, max_media_bytes: { photo: 100 } },
  Mail: { media: { document: ['*/*'] }, email_threading: true }, Plain: { media: {} } } }

test('a file goes as the kind its channel takes, and a mail or a channel without files offers none', () => {
  assert.equal(fileAccept(capabilities, 'Mail'), null)
  assert.equal(fileAccept(capabilities, 'Plain'), null)
  assert.match(fileAccept(capabilities, 'Chat'), /\.jpg.*\.mp3.*\.pdf/)
  assert.deepEqual(fileChoice(capabilities, 'Chat', { name: 'a.JPG', size: 50 }), { kind: 'photo' })
  assert.deepEqual(fileChoice(capabilities, 'Chat', { name: 'a.jpg', size: 500 }), { kind: 'document' }, 'A photo over the photo limit goes as a document')
  assert.match(fileChoice(capabilities, 'Chat', { name: 'a.pdf', size: 5000 }).error, /at most/)
  assert.match(fileChoice(capabilities, 'Chat', { name: 'a.exe', size: 5 }).error, /does not take/)
})

test('a file needs no text, and an audio file takes none', () => {
  const blocked = values => responseBlocked({ chat: open, kind: 'text', text: '', ...values })
  assert.equal(blocked({ file: { kind: 'photo' } }), '')
  assert.equal(blocked({ file: { kind: 'photo' }, text: 'x'.repeat(1025) }), 'With a file, the text may have 1,024 characters')
  assert.match(blocked({ file: { kind: 'audio' }, text: 'Listen' }), /without text/)
})

test('the response data is the text, or the template with every value filled', () => {
  assert.deepEqual(responseData({ kind: 'text', text: 'It ships today' }), { text: 'It ships today' })
  const descriptors = templateParameterDescriptors(template)
  const data = responseData({ kind: 'template', template, descriptors, parameters: { 'BODY:0:1': '42', 'BODY:0:2': 'today' } })
  assert.deepEqual(data, { name: 'order_update', language: 'en', components: [{ type: 'body', parameters: [
    { type: 'text', text: '42' }, { type: 'text', text: 'today' }] }] })
  assert.throws(() => responseData({ kind: 'template', template, descriptors, parameters: { 'BODY:0:1': '42' } }), /Body value 2 is required/)
})

test('only a submitted or queued send closes the dialog; other outcomes explain themselves', () => {
  assert.equal(isDone({ status: 'Submitted' }), true)
  assert.equal(isDone({ status: 'Queued' }), true)
  assert.equal(isDone({ status: 'Uncertain' }), false)
  assert.equal(responseNotice({ status: 'Submitted' }), '')
  assert.match(responseNotice({ status: 'Rejected' }), /rejected/)
  assert.match(responseNotice({ status: 'Uncertain' }), /Check delivery/)
  assert.equal(responseNotice({ status: 'Failed', error: 'Number blocked' }), 'Number blocked')
})

test('the reply is written under the conversation by editors of a ticket with a chat, on the shared template picker, and names no channel itself', async () => {
  const read = path => readFile(new URL('../src/components/' + path, import.meta.url), 'utf8')
  const composer = await read('tickets/TicketComposer.vue')
  assert.match(composer, /const canReply = computed\(\(\) => Boolean\(props\.ticket\.can_edit && props\.ticket\.messages\?\.length\)\)/)
  assert.match(composer, /'ticket_responses\.send'/)
  assert.match(composer, /coreApi\('ticket_problems\.add_messages'/, 'A sent file is linked to its ticket')
  assert.match(composer, /<TemplateFields /)
  assert.match(composer, /useApprovedTemplates\(/)
  for (const name of ['TicketComposer', 'TicketPage', 'TicketEarlier', 'TicketMessage', 'TicketDetails', 'TicketRow']) assert.doesNotMatch(await read(`tickets/${name}.vue`), /WhatsApp/)
})
