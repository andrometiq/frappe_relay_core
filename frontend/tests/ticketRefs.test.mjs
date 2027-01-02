import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { ticketLink, ticketParts, ticketRefStore, ticketSearch } from '../src/services/ticketRefs.js'
import { insertTicket, mentionListPlacement, mentionQuery, ticketQuery } from '../src/services/ticketForm.js'

test('only whole ticket numbers become links, a # before one belongs to it, and nothing else of the text changes', () => {
  const text = 'Same as #TKT-00042, see TKT-00007.\n<b>TKT-123</b> XTKT-00042 TKT-00042-A /relay#/tickets?ticket=TKT-00009'
  const parts = ticketParts(text)
  assert.deepEqual(parts.filter(part => part.ticket), [{ text: '#TKT-00042', ticket: 'TKT-00042' }, { text: 'TKT-00007', ticket: 'TKT-00007' }])
  assert.equal(parts.map(part => part.text).join(''), text)
  assert.deepEqual(ticketParts(null), [])
})

test('a ticket has one address and opens in a new tab, except in the phone app', () => {
  assert.deepEqual(ticketLink('TKT-00042'), { href: '#/tickets?ticket=TKT-00042', target: '_blank', rel: 'noopener' })
  assert.deepEqual(ticketLink('TKT-00042', true), { href: '#/tickets?ticket=TKT-00042' })
})

test('the tickets of a screen are looked up in one call; one the user may not open stays plain', async () => {
  const calls = [], plans = []
  let readable = [{ name: 'TKT-00001', subject: 'Late parcel', ticket_status: 'Open' }]
  const store = ticketRefStore(async (method, { names }) => { calls.push([method, JSON.parse(names)]); return { items: readable } }, run => plans.push(run))
  const run = async () => { while (plans.length) await plans.shift()() }
  store.show(['TKT-00001', 'TKT-00002']); store.show(['TKT-00001', 'TKT-00003'])
  await run()
  assert.deepEqual(calls, [['ticket_refs.resolve', ['TKT-00001', 'TKT-00002', 'TKT-00003']]])
  assert.deepEqual([...store.tickets.keys()], ['TKT-00001'])
  store.show(['TKT-00001']); await run()
  assert.equal(calls.length, 1, 'A known ticket is not asked again')
  store.hide(['TKT-00001', 'TKT-00002']); store.hide(['TKT-00001', 'TKT-00003'])
  readable = []
  store.refresh(); await run()
  assert.deepEqual(calls[1][1], ['TKT-00001'], 'A refresh asks for what still shows')
  assert.equal(store.tickets.size, 0, 'A ticket that is no longer readable loses its title')
})

test('a failed lookup keeps the titles that show', async () => {
  const plans = []
  let fail = false
  const store = ticketRefStore(async () => { if (fail) throw Error('Offline'); return { items: [{ name: 'TKT-00001' }] } }, run => plans.push(run))
  store.show(['TKT-00001']); await plans.shift()()
  fail = true; store.refresh(); await plans.shift()()
  assert.equal(store.tickets.size, 1)
})

test('# starts a ticket search, never inside a word, and @ stays for colleagues', () => {
  assert.deepEqual(ticketQuery('Same as #10', 11), { start: 8, query: '10' })
  assert.deepEqual(ticketQuery('#', 1), { start: 0, query: '' })
  assert.equal(ticketQuery('Order#10', 8), null)
  assert.equal(ticketQuery('#10 cartons', 11), null, 'A space ends it')
  assert.equal(ticketQuery('@bal', 4), null)
  assert.equal(mentionQuery('#10', 3), null)
  assert.equal(insertTicket('Same as #10 please', 8, 11, 'TKT-01042'), 'Same as TKT-01042  please')
})

test('the list shows number, title and status, and says whose ticket it is', async () => {
  const calls = [], signal = {}
  const search = ticketSearch(async (...args) => { calls.push(args); return { items: [{ name: 'TKT-00001', subject: 'Late', ticket_status: 'Open', same_customer: true }, { name: 'TKT-00002', subject: 'Other', ticket_status: 'Open', same_customer: false }] } },
    () => ({ contact: 'RELAY-CON-1' }), row => row.ticket_status)
  assert.deepEqual(await search('la', signal), [{ value: 'TKT-00001', label: 'TKT-00001 · Late', description: 'Open · Same customer' }, { value: 'TKT-00002', label: 'TKT-00002 · Other', description: 'Open' }])
  assert.deepEqual(calls, [['ticket_refs.search', { query: 'la', contact: 'RELAY-CON-1' }, false, { signal }]])
})

test('a narrow note field on a phone still gets a readable list', () => {
  assert.equal(mentionListPlacement({ left: 20, top: 700, bottom: 740, width: 200 }, 844, 220, 390).width, '340px')
  assert.equal(mentionListPlacement({ left: 20, top: 700, bottom: 740, width: 600 }, 844, 220, 1400).width, '600px')
})

test('every note shows its text through the escaped ticket text, and only notes search tickets', async () => {
  const read = path => readFile(new URL('../src/components/' + path, import.meta.url), 'utf8')
  for (const file of ['messages/MessageThread.vue', 'messages/InternalNotes.vue', 'tickets/TicketEarlier.vue', 'tickets/TicketNeed.vue', 'tickets/TicketDetails.vue']) assert.match(await read(file), /<TicketText /, file)
  assert.doesNotMatch(await read('tickets/TicketText.vue'), /v-html/)
  const composer = await read('tickets/TicketComposer.vue')
  assert.equal(composer.match(/:tickets="/g).length, 1)
  assert.match(composer, /<textarea v-else v-model="text" class="ticket-composer__text"/, 'The reply box stays plain')
  assert.doesNotMatch(await read('messages/MessageComposer.vue'), /useNoteTickets|ticketQuery/)
})

test('the colleagues a note names stand out, the longest name first, and a part of a word never', () => {
  assert.deepEqual(ticketParts('@Sam Iyer and @Samantha, see TKT-00042 @Sam', ['Sam', 'Sam Iyer']), [{ text: '@Sam Iyer', person: true }, { text: ' and @Samantha, see ' },
    { text: 'TKT-00042', ticket: 'TKT-00042' }, { text: ' ' }, { text: '@Sam', person: true }])
})
