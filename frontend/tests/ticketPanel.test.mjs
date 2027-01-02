import test from 'node:test'
import assert from 'node:assert/strict'
import { customerNames, factLines, linkedRecords, nextOpenTicket, NO_OWNER, ownerChoices, shortName, upcomingTicket, waitingLook } from '../src/services/ticketPanel.js'

const settings = { statuses: [{ name: 'Open', state: 'Open' }, { name: 'Closed', state: 'Closed' }] }

test('a ticket names its person and its business once, and an answer names the person shortly', () => {
  assert.equal(customerNames('Meena P', 'Lotus Trade House'), 'Meena P, Lotus Trade House')
  assert.equal(customerNames('Lotus Trade House', 'Lotus Trade House'), 'Lotus Trade House')
  assert.equal(customerNames('', undefined), '')
  assert.equal(shortName('Meena Prabhu'), 'Meena')
  assert.equal(shortName('K. Ravi'), 'Ravi')
  assert.equal(shortName('Sri Murugan Textiles Salem'), 'Sri Murugan Textiles Salem')
  assert.equal(shortName('முருகேசன்'), 'முருகேசன்')
  assert.equal(shortName(''), '')
})

test('facts come as texts or with their note mark, and empty ones are left out', () => {
  assert.deepEqual(factLines([{ text: ' 6 of 8 ', note: 0 }, { text: 'Asking the godown', note: true }, { text: '' }]), [{ text: '6 of 8', note: false }, { text: 'Asking the godown', note: true }])
  assert.deepEqual(factLines(['One']), [{ text: 'One', note: false }])
  assert.deepEqual(factLines(null), [])
})

test('linked records list the business record once, before the contact links', () => {
  const ticket = { business_doctype: 'Customer', business_name: 'CUST-1' }
  const links = [{ doctype: 'Customer', name: 'CUST-1', doctype_label: 'Customer' }, { doctype: 'Supplier', name: 'SUP-1' }, { doctype: 'Supplier', name: 'SUP-1' }]
  assert.deepEqual(linkedRecords(ticket, links), [{ doctype: 'Customer', name: 'CUST-1' }, { doctype: 'Supplier', name: 'SUP-1' }])
  assert.deepEqual(linkedRecords({}, links), [{ doctype: 'Customer', name: 'CUST-1' }, { doctype: 'Supplier', name: 'SUP-1' }])
  assert.deepEqual(linkedRecords({ business_doctype: 'Customer' }), [])
})

test('the waiting time counts from the first unanswered message and is late after a day', () => {
  const now = Date.parse('2026-12-05T10:00:00')
  assert.equal(waitingLook(null, now), null)
  assert.deepEqual(waitingLook('2026-12-05 07:00:00', now), { label: '3 h', late: false })
  assert.deepEqual(waitingLook('2026-12-04 10:00:00', now), { label: '1 day', late: true })
  assert.deepEqual(waitingLook('2026-12-02 09:00:00', now), { label: '3 days', late: true })
  assert.deepEqual(waitingLook('2026-12-05 09:48:00', now), { label: '12 min', late: false })
  assert.equal(waitingLook('2026-12-05 10:00:30', now).label, '1 min', 'A clock that runs ahead')
})

test('after a ticket is closed the next open one follows, then the first of the list', () => {
  const rows = [{ name: 'A', ticket_status: 'Open' }, { name: 'B', ticket_status: 'Open' }, { name: 'C', ticket_status: 'Closed' }]
  assert.equal(nextOpenTicket(settings, rows, 'A').name, 'B')
  assert.equal(nextOpenTicket(settings, rows, 'B').name, 'A')
  assert.equal(nextOpenTicket(settings, rows, 'X').name, 'A', 'A ticket outside the list starts at the top')
  assert.equal(nextOpenTicket(settings, [rows[2]], 'X'), null)
})

test('a ticket that left the list keeps the one that came after it, unless that one is closed too', () => {
  const rows = [{ name: 'A', ticket_status: 'Open' }, { name: 'B', ticket_status: 'Open' }, { name: 'C', ticket_status: 'Open' }]
  const next = upcomingTicket(settings, rows, 'B', null)
  assert.equal(next.name, 'C')
  assert.equal(upcomingTicket(settings, [rows[0], rows[2]], 'B', next).name, 'C')
  assert.equal(upcomingTicket(settings, [rows[0], { ...rows[2], ticket_status: 'Closed' }], 'B', next).name, 'A')
  assert.equal(upcomingTicket(settings, [], 'B', next), null)
})

test('the owner picker starts with Take it and Without owner, and a search shows people only', () => {
  const people = [{ value: 'me', label: 'Asha' }, { value: 'b', label: 'Bala' }, { value: 'c', label: 'Chitra' }]
  assert.deepEqual(ownerChoices(people, { me: 'me', owner: '' }).map(row => row.value), ['me', 'b', 'c'])
  assert.deepEqual(ownerChoices(people, { me: 'me', owner: 'b' }).map(row => row.value), ['me', NO_OWNER, 'c'])
  assert.deepEqual(ownerChoices(people, { me: 'me', owner: 'me' }).map(row => row.value), [NO_OWNER, 'b', 'c'])
  assert.deepEqual(ownerChoices(people, { me: 'me', owner: 'b', query: 'ba' }), people)
})
