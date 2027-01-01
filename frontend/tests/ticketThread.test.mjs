import test from 'node:test'
import assert from 'node:assert/strict'
import { dayLabel, historyText, ticketChatStore, ticketConversation } from '../src/services/ticketThread.js'

const settings = { statuses: [{ name: 'Open', label: 'Open', state: 'Open' }, { name: 'Wait', label: 'Waiting for customer', state: 'Open' }, { name: 'Done', label: 'Done', state: 'Closed' }] }
const message = (name, direction, creation, more = {}) => ({ message: name, direction, content: name, creation, ...more })

test('messages, notes and changes are one conversation, oldest first, with a head per sender and a line per day', () => {
  const rows = ticketConversation([message('M1', 'Incoming', '2026-12-04 10:00:00'), message('M2', 'Incoming', '2026-12-04 10:01:00'),
    message('M3', 'Outgoing', '2026-12-05 09:00:00', { author: 'asha', author_name: 'Asha' })],
  [{ name: 'C1', body: 'Ask the godown', author: 'bala', author_name: 'Bala', creation: '2026-12-04 10:02:00' }], 'Meena', [{ text: 'Bala took this ticket', creation: '2026-12-04 10:03:00' }])
  assert.deepEqual(rows.map(row => [row.kind, row.author, row.start, row.day]), [['message', 'Meena', true, true], ['message', 'Meena', false, false],
    ['note', 'Bala', true, false], ['change', undefined, true, false], ['message', 'Asha', true, true]])
  assert.equal(rows[4].mine, true)
})

test('the server\'s note about a sent reply names the sender and does not show twice', () => {
  const note = { name: 'C1', body: 'Responded via text\nIt ships today', author: 'asha', author_name: 'Asha', creation: '2026-12-05 09:00:02' }
  const sent = message('M1', 'Outgoing', '2026-12-05 09:00:00', { content: 'It ships today' })
  const rows = ticketConversation([sent], [note])
  assert.deepEqual(rows.map(row => [row.kind, row.author]), [['message', 'Asha']])
  assert.equal(ticketConversation([], [note]).length, 1, 'Without its message the note stays')
  assert.equal(ticketConversation([{ ...sent, status: 'Failed' }])[0].failed, true)
  assert.equal(ticketConversation([sent])[0].author, 'Team')
  const automatic = ticketConversation([{ ...sent, author: null, author_name: 'Automation' }])[0]
  assert.deepEqual([automatic.author, automatic.user], ['Automation', ''], 'A flow is not a person')
})

test('a change of the ticket is one plain line', () => {
  const line = values => historyText({ by_name: 'Asha', reason: '', ...values }, settings)
  assert.equal(line({ field: 'assigned_to', new: 'Chitra' }), 'Asha assigned this ticket to Chitra')
  assert.equal(line({ field: 'assigned_to', new: 'Asha' }), 'Asha took this ticket')
  assert.equal(line({ field: 'assigned_to', old: 'Asha', new: '' }), 'Asha removed the owner')
  assert.equal(line({ field: 'ticket_status', old: 'Open', new: 'Done' }), 'Asha closed this ticket')
  assert.equal(line({ field: 'ticket_status', old: 'Done', new: 'Open' }), 'Asha opened this ticket again')
  assert.equal(line({ field: 'ticket_status', old: 'Open', new: 'Wait' }), 'Asha changed the status to Waiting for customer')
  assert.equal(line({ field: 'ticket_status', old: 'Done', new: 'Open', by_name: '', reason: 'Customer wrote again' }), 'Customer wrote again. The ticket is open again.')
})

test('a day line says Today and Yesterday, then the date', () => {
  const now = Date.parse('2026-12-05T10:00:00')
  assert.equal(dayLabel(now - 3600000, now), 'Today')
  assert.equal(dayLabel(now - 86400000, now), 'Yesterday')
  assert.match(dayLabel(Date.parse('2025-12-01T10:00:00'), now), /2025/)
})

test('the chat of an older ticket never replaces the newer one, and a failed refresh keeps what shows', async () => {
  const pending = [], store = ticketChatStore((method, values) => new Promise((resolve, reject) => pending.push({ method, values, resolve, reject })))
  const older = store.open('TKT-00001'), newer = store.open('TKT-00002')
  assert.deepEqual(pending.map(row => [row.method, row.values.name]), [['ticket_chat.read', 'TKT-00001'], ['ticket_chat.read', 'TKT-00002']])
  pending[1].resolve({ messages: ['new'] }); pending[0].resolve({ messages: ['old'] })
  await Promise.all([older, newer])
  assert.deepEqual(store.chat.value, { messages: ['new'] })
  const again = store.load(); pending[2].reject(Error('Offline')); await again
  assert.deepEqual([store.chat.value, store.error.value], [{ messages: ['new'] }, 'Offline'])
})
