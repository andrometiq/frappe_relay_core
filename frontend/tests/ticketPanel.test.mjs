import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { aiReplyAction, customerCell, linkedRecords, nextStep, ticketAge, ticketAiReplyStore } from '../src/services/ticketPanel.js'

const settings = { statuses: [{ name: 'Open', state: 'Open' }, { name: 'Closed', state: 'Closed' }] }
const open = { ticket_status: 'Open', assigned_to: 'a@example.invalid', messages: [{ message: 'M-1' }] }

test('a ticket age counts minutes, hours then days without a date, and turns stale after two days', () => {
  const now = Date.parse('2026-12-05T10:00:00')
  assert.deepEqual(ticketAge('2026-12-05 09:55:00', now), { label: '5m', stale: false })
  assert.deepEqual(ticketAge('2026-12-05 07:30:00', now), { label: '2h', stale: false })
  assert.deepEqual(ticketAge('2026-12-03 10:00:00', now), { label: '2d', stale: true })
  assert.deepEqual(ticketAge('2026-11-20 09:00:00', now), { label: '15d', stale: true })
  assert.deepEqual(ticketAge('', now), { label: '', stale: false })
})

test('the customer column names the business record, then the person or the record kind', () => {
  const label = doctype => doctype + ' record'
  assert.deepEqual(customerCell({ business_title: 'Lotus Trade House', contact_title: 'Meena P', business_doctype: 'Customer' }, label), { name: 'Lotus Trade House', note: 'Meena P' })
  assert.deepEqual(customerCell({ business_title: 'Lotus Trade House', contact_title: 'Lotus Trade House', business_doctype: 'Customer' }, label), { name: 'Lotus Trade House', note: 'Customer record' })
  assert.deepEqual(customerCell({ contact_title: 'Meena P' }, label), { name: 'Meena P', note: 'Not linked' })
  assert.deepEqual(customerCell({}, label), { name: '', note: 'Not linked' })
})

test('linked records list the business record once, before the contact links', () => {
  const ticket = { business_doctype: 'Customer', business_name: 'CUST-1' }
  const links = [{ doctype: 'Customer', name: 'CUST-1', doctype_label: 'Customer' }, { doctype: 'Supplier', name: 'SUP-1' }, { doctype: 'Supplier', name: 'SUP-1' }]
  assert.deepEqual(linkedRecords(ticket, links), [{ doctype: 'Customer', name: 'CUST-1' }, { doctype: 'Supplier', name: 'SUP-1' }])
  assert.deepEqual(linkedRecords({}, links), [{ doctype: 'Customer', name: 'CUST-1' }, { doctype: 'Supplier', name: 'SUP-1' }])
  assert.deepEqual(linkedRecords({ business_doctype: 'Customer' }), [])
})

test('the next step follows the ticket state, waits for the detail and is empty once closed', () => {
  assert.equal(nextStep(settings, { ticket_status: 'Open', assigned_to: '' }), '')
  assert.equal(nextStep(settings, { ...open, ticket_status: 'Closed' }), '')
  assert.match(nextStep(settings, { ...open, assigned_to: '' }), /Assign an owner/)
  assert.match(nextStep(settings, { ...open, ai_disabled: false }, true), /Relay AI is replying/)
  assert.match(nextStep(settings, { ...open, ai_disabled: false }, false), /Reply to the customer/)
  assert.match(nextStep(settings, { ...open, ai_disabled: true }, true), /Reply to the customer/)
  assert.match(nextStep(settings, { ...open, messages: [] }), /Add a comment/)
})

const chat = { name: 'TKT-00042', contact: 'RELAY-CON-1', can_edit: true }
function deferred() {
  let resolve, reject
  const promise = new Promise((ok, fail) => { resolve = ok; reject = fail })
  return { promise, resolve, reject }
}

test('Reply with AI shows for an editable ticket with a chat, and is disabled with the reason while the AI cannot reply', () => {
  const ready = { available: true, reason: '', window_open: true }
  assert.equal(aiReplyAction({ ticket: chat, aiEnabled: false, availability: ready }), null)
  assert.equal(aiReplyAction({ ticket: { ...chat, can_edit: false }, aiEnabled: true, availability: ready }), null)
  assert.equal(aiReplyAction({ ticket: { ...chat, contact: null }, aiEnabled: true, availability: ready }), null)
  assert.deepEqual(aiReplyAction({ ticket: chat, aiEnabled: true, availability: ready }), { disabled: false, title: 'Tell the AI how to reply to this customer' })
  assert.deepEqual(aiReplyAction({ ticket: chat, aiEnabled: true, availability: { available: false, reason: 'No live AI agent answers this chat' } }),
    { disabled: true, title: 'No live AI agent answers this chat' })
  assert.deepEqual(aiReplyAction({ ticket: chat, aiEnabled: true, availability: null }), { disabled: true, title: 'Checking whether the AI can reply…' })
  assert.deepEqual(aiReplyAction({ ticket: chat, aiEnabled: true, availability: null, error: 'Conversation is not accessible' }),
    { disabled: true, title: 'Conversation is not accessible' })
})

test('the availability check asks for the ticket chat only, keeps an error and drops the answer for an older ticket', async () => {
  const calls = [], pending = []
  const store = ticketAiReplyStore((method, values) => { const step = deferred(); calls.push([method, values]); pending.push(step); return step.promise })
  await store.check({ ...chat, contact: null }, true)
  await store.check(chat, false)
  assert.equal(calls.length, 0)

  const older = store.check(chat, true)
  const newer = store.check({ ...chat, name: 'TKT-00043', contact: 'RELAY-CON-2' }, true)
  assert.deepEqual(calls, [['ai_reply.availability', { contact: 'RELAY-CON-1' }], ['ai_reply.availability', { contact: 'RELAY-CON-2' }]])
  pending[1].resolve({ available: false, reason: 'Your Relay role can only read', window_open: false })
  pending[0].resolve({ available: true, reason: '', window_open: true })
  await Promise.all([older, newer])
  assert.equal(store.availability.value.reason, 'Your Relay role can only read')

  const failed = store.check(chat, true)
  pending[2].reject(Error('Conversation is not accessible'))
  await failed
  assert.equal(store.availability.value, null)
  assert.equal(store.error.value, 'Conversation is not accessible')
})

test('the ticket panel opens the chat Reply with AI dialog for its ticket', async () => {
  const panel = await readFile(new URL('../src/components/tickets/TicketPanel.vue', import.meta.url), 'utf8')
  assert.match(panel, /import\('\.\.\/messages\/AiReplyDialog\.vue'\)/)
  assert.match(panel, /<AiReplyDialog [^>]*:ticket="ticket\.name"[^>]*@sent="aiSent"/)
  assert.match(panel, /<Button v-if="aiAction" label="Reply with AI"[^>]*:disabled="busy \|\| aiAction\.disabled" :title="aiAction\.title"/)
})

test('a ticket with a need shows it in the summary, also without a summary text, and only once', async () => {
  const panel = await readFile(new URL('../src/components/tickets/TicketPanel.vue', import.meta.url), 'utf8')
  const source = panel.match(/const need = computed\(\(\) => (.+)\)\n/)[1]
  const need = ticket => new Function('props', 'return ' + source)({ ticket })
  assert.equal(need({ brief: '', need: 'Find the 2 missing cartons.' }), 'Find the 2 missing cartons.')
  assert.equal(need({ brief: 'Find the 2 missing cartons.', need: 'Find the 2 missing cartons.' }), '')
  assert.equal(need({ brief: 'Two cartons are missing.' }), '')
  assert.match(panel, /<section v-if="ticket\.brief \|\| need \|\| step/)
})
