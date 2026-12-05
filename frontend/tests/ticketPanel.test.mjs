import test from 'node:test'
import assert from 'node:assert/strict'
import { customerCell, linkedRecords, nextStep, ticketAge } from '../src/services/ticketPanel.js'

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
