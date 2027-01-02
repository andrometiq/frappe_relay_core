import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { isDone, responseBlocked, responseData, responseKinds, responseNotice, windowNote } from '../src/services/ticketResponse.js'
import { templateParameterDescriptors } from '../src/services/templateParameters.js'

const open = { provider: 'WhatsApp', label: 'Shop', channel: 'CH-1', window: { open: true }, kinds: ['text', 'template'] }
const closed = { ...open, window: { open: false }, kinds: ['template'] }
const telegram = { provider: 'Telegram', label: 'Support bot', channel: 'CH-2', window: { open: true }, kinds: ['text'] }
const template = { id: 't1', name: 'order_update', language: 'en', components: [{ type: 'BODY', text: 'Order {{1}} ships {{2}}' }] }

test('an open window offers text and a template; a closed window and other channels offer one kind', () => {
  assert.deepEqual(responseKinds(open).map(row => row.value), ['text', 'template'])
  assert.deepEqual(responseKinds(closed), [{ value: 'template', label: 'Approved template' }])
  assert.deepEqual(responseKinds(telegram), [{ value: 'text', label: 'Message' }])
  assert.deepEqual(responseKinds(null), [])
  assert.match(windowNote(closed), /only send an approved template/)
  assert.match(windowNote(open), /window is open/)
  assert.equal(windowNote(telegram), 'Replies on Telegram · Support bot')
})

test('a channel without templates takes no reply while its window is closed', () => {
  const instagram = { provider: 'Instagram', label: 'Shop page', window: { open: false }, window_hours: 24, kinds: [] }
  assert.deepEqual(responseKinds(instagram), [])
  assert.equal(windowNote(instagram), 'The 24-hour reply window is closed. You can reply when the customer writes again.')
  assert.equal(responseBlocked({ chat: instagram, kind: '', text: 'Hi' }), 'The reply window is closed')
})

test('the send button says what is missing', () => {
  assert.equal(responseBlocked({ chat: null, kind: 'text', text: 'Hi' }), 'Loading the ticket chat')
  assert.equal(responseBlocked({ chat: closed, kind: 'text', text: 'Hi' }), 'Choose an approved template')
  assert.equal(responseBlocked({ chat: closed, kind: 'template', text: '' }), 'Choose a template first')
  assert.equal(responseBlocked({ chat: closed, kind: 'template', text: '', template }), '')
  assert.equal(responseBlocked({ chat: open, kind: 'text', text: '  ' }), 'Type a response first')
  assert.equal(responseBlocked({ chat: telegram, kind: 'text', text: 'x'.repeat(4097) }), 'The response is too long')
  assert.equal(responseBlocked({ chat: telegram, kind: 'text', text: 'It ships today' }), '')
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

test('the ticket panel offers channel-aware Reply to editors of a ticket with a chat, on the shared template picker', async () => {
  const read = path => readFile(new URL('../src/components/' + path, import.meta.url), 'utf8')
  const ticket = await read('tickets/TicketPanel.vue'), dialog = await read('tickets/TicketResponseDialog.vue')
  assert.match(ticket, /<footer v-if="embedded && ticket\.can_edit && \(ticket\.messages\?\.length \|\| !closed\)" class="ticket-detail__footer">/)
  assert.match(ticket, /<template v-if="!embedded && ticket\.can_edit && \(ticket\.messages\?\.length \|\| !closed\)" #footer>/)
  assert.match(ticket, /<Button v-if="ticket\.messages\?\.length" :label="channelMeta\.label"/)
  assert.match(dialog, /coreApi\('ticket_responses\.send'/)
  assert.match(dialog, /<TemplateFields /)
  assert.match(dialog, /useApprovedTemplates\(/)
})
