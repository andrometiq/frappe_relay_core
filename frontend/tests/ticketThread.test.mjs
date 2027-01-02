import test from 'node:test'
import assert from 'node:assert/strict'
import { earlierLabel, entryTime, fileLabel, historyText, pageEntries, ticketChatStore, ticketEntries, wholeMessages } from '../src/services/ticketThread.js'

const settings = { statuses: [{ name: 'Open', label: 'Open', state: 'Open' }, { name: 'Wait', label: 'Waiting for customer', state: 'Open' }, { name: 'Done', label: 'Done', state: 'Closed' }] }
const message = (name, direction, creation, more = {}) => ({ message: name, direction, content: name, creation, ...more })

test('the page shows the customer\'s last message and the answer after it; the rest is earlier', () => {
  const notes = [{ name: 'C1', body: 'Ask the godown', author: 'bala', author_name: 'Bala', creation: '2026-12-04 10:02:00' }]
  const rows = ticketEntries([message('M1', 'Incoming', '2026-12-04 10:00:00'), message('M2', 'Incoming', '2026-12-04 10:03:00'),
    message('M3', 'Outgoing', '2026-12-05 09:00:00', { author: 'asha', author_name: 'Asha' })], notes, 'Meena')
  assert.deepEqual(rows.map(row => [row.key, row.kind, row.author]), [['M1', 'message', 'Meena'], ['C1', 'note', 'Bala'], ['M2', 'message', 'Meena'], ['M3', 'message', 'Asha']])
  const page = pageEntries(rows)
  assert.deepEqual([page.last.key, page.answer.key, page.earlier.map(row => row.key)], ['M2', 'M3', ['M1', 'C1']])
  assert.equal(earlierLabel(page.earlier), '1 earlier message and 1 note')
  assert.equal(earlierLabel([...page.earlier, rows[2]], true), '2+ earlier messages and 1 note')
  const onlyTeam = pageEntries(rows.slice(3))
  assert.deepEqual([onlyTeam.last.key, onlyTeam.answer, onlyTeam.earlier], ['M3', null, []])
  assert.deepEqual(pageEntries([]), { last: null, answer: null, earlier: [] })
})

test('a file names itself once it is read, and a long or a file message is not whole', () => {
  const [photo, long, short] = ticketEntries([message('M1', 'Incoming', '2026-12-04 10:00:00', { message_type: 'photo', content: 'Photo' }),
    message('M2', 'Incoming', '2026-12-04 10:01:00', { content: 'x'.repeat(500) }), message('M3', 'Incoming', '2026-12-04 10:02:00', { unmatched: true })])
  assert.deepEqual([photo.whole, long.whole, short.whole, short.unmatched], [false, false, true, true])
  assert.equal(fileLabel(photo), 'Photo')
  assert.equal(fileLabel(photo, { message_data: { kind: 'photo', media: { file_name: 'LR-copy.jpg' } } }), 'LR-copy.jpg')
  assert.equal(fileLabel(long), '')
})

test('an entry of today shows the clock, an older one its day', () => {
  const now = new Date('2026-12-05T18:00:00')
  assert.deepEqual(entryTime('2026-12-05 10:33:00', now), { short: '10:33', full: '10:33' })
  assert.match(entryTime('2026-12-04 10:33:00', now).full, /4.*10:33/)
  assert.doesNotMatch(entryTime('2026-12-04 10:33:00', now).short, /10:33/)
  assert.deepEqual(entryTime('', now), { short: '', full: '' })
})

test('whole messages are read once, again after a failure, and never for an older ticket', async () => {
  const calls = []; let fail = true, release
  const api = async (method, values) => { calls.push(JSON.parse(values.names)); if (values.contact === 'SLOW') await new Promise(resolve => { release = resolve }); if (fail) throw Error('Offline'); return { items: JSON.parse(values.names).map(name => ({ name })) } }
  const store = wholeMessages(api), entries = [{ key: 'M1', whole: false }, { key: 'M2', whole: true }]
  await store.show(entries); assert.deepEqual(calls, [], 'Without a chat there is nothing to read')
  store.open('CON-1')
  await store.show(entries); fail = false
  await store.show(entries); await store.show(entries)
  assert.deepEqual(calls, [['M1'], ['M1']])
  assert.deepEqual([...store.rows.keys()], ['M1'])
  store.open('SLOW'); const slow = store.show(entries); store.open('CON-2'); release(); await slow
  assert.equal(store.rows.size, 0)
})

test('the server\'s note about a sent reply names the sender and does not show twice', () => {
  const note = { name: 'C1', body: 'Responded via text\nIt ships today', author: 'asha', author_name: 'Asha', creation: '2026-12-05 09:00:02' }
  const sent = message('M1', 'Outgoing', '2026-12-05 09:00:00', { content: 'It ships today' })
  const rows = ticketEntries([sent], [note])
  assert.deepEqual(rows.map(row => [row.kind, row.author]), [['message', 'Asha']])
  assert.equal(ticketEntries([], [note]).length, 1, 'Without its message the note stays')
  assert.equal(ticketEntries([{ ...sent, status: 'Failed' }])[0].failed, true)
  assert.equal(ticketEntries([sent])[0].author, 'Team')
  const automatic = ticketEntries([{ ...sent, author: null, author_name: 'Automation' }])[0]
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
