import test from 'node:test'
import assert from 'node:assert/strict'
import { TICKET_TABS, activeTab, filterChips, groupLevels, listValues, narrowing, pickFilters, rowTime, shownTags, startFilters, tabFilters, tagOptions } from '../src/services/ticketList.js'
import { emptyTicketFilters, ticketFiltersFromRoute } from '../src/services/ticketSettings.js'

const tab = key => TICKET_TABS.find(row => row.key === key)
const names = { type: name => name, tag: name => name, person: () => 'Bala', status: name => name, business: name => name }
const chips = filters => filterChips({ ...emptyTicketFilters(), ...filters }, names)

test('the list starts with the tickets to answer, and every tab knows its count', () => {
  assert.equal(activeTab(startFilters(emptyTicketFilters())).key, 'answer')
  const counts = { needs_reply: 7, waiting: 1, mine: 4, unassigned: 3 }
  assert.deepEqual(TICKET_TABS.map(row => [row.label, row.count(counts)]), [['To answer', 7], ['Mine', 4], ['Waiting for customer', 1], ['Without owner', 3], ['Done', null]])
  for (const row of TICKET_TABS) assert.equal(activeTab({ ...emptyTicketFilters(), ...row.filters }), row)
})

test('a search and the filters narrow a tab, another tab keeps them, and the tabs of an owner drop the owner', () => {
  const narrowed = { ...startFilters(emptyTicketFilters()), query: 'lorry', tags: '["Urgent"]', assigned_to: 'bala' }
  assert.equal(activeTab(narrowed).key, 'answer')
  assert.deepEqual(narrowing(narrowed), { query: 'lorry', tags: '["Urgent"]', assigned_to: 'bala' })
  assert.deepEqual(narrowing(tab('unowned').filters), {})
  assert.deepEqual(tabFilters(tab('waiting'), narrowed), { query: 'lorry', ticket_status: '', mine: 0, tags: '["Urgent"]', assigned_to: 'bala', state: 'Open', reply: 'waiting' })
  assert.deepEqual(tabFilters(tab('mine'), narrowed), { query: 'lorry', ticket_status: '', mine: 1, tags: '["Urgent"]', state: 'Open' })
  assert.equal(tabFilters(tab('unowned'), narrowed).assigned_to, '')
  assert.equal(activeTab({ ...emptyTicketFilters(), state: 'Open', mine: 1, assigned_to: 'bala' }), undefined)
  assert.equal(activeTab({ ...emptyTicketFilters(), state: 'Open', overdue: 1 }), undefined)
})

test('one type stays a plain value in the address, several are a list, and an empty choice is no filter', () => {
  const start = startFilters(emptyTicketFilters()), one = pickFilters(start, { types: ['Delivery'] })
  assert.equal(one.ticket_type, 'Delivery')
  assert.deepEqual(listValues(one.ticket_type), ['Delivery'])
  const two = pickFilters(one, { types: ['Delivery', 'Return'], tags: ['Urgent'] })
  assert.deepEqual([listValues(two.ticket_type), listValues(two.tags)], [['Delivery', 'Return'], ['Urgent']])
  const none = pickFilters(two, { types: [], tags: [] })
  assert.ok(!('ticket_type' in none) && !('tags' in none))
  assert.deepEqual(listValues('[broken'), [])
  assert.equal(pickFilters({ ...start, business_type: 'Customer', group: 'North' }, { business_type: undefined }).group, undefined)
})

test('each chosen filter is a chip, and removing it changes only that one', () => {
  const filters = { state: 'Open', reply: 'needed', ticket_type: '["Delivery","Return"]', tags: '["Urgent"]', assigned_to: 'bala' }
  assert.deepEqual(chips(filters).map(chip => chip.label), ['Delivery', 'Return', 'Urgent', 'Bala'])
  const left = pickFilters({ ...emptyTicketFilters(), ...filters }, chips(filters)[0].patch)
  assert.deepEqual([left.ticket_type, left.tags, left.assigned_to, left.reply], ['Return', '["Urgent"]', 'bala', 'needed'])
  assert.deepEqual(chips({ state: 'Open', mine: 1 }), [], 'The tab says it already')
  assert.deepEqual(chips({ state: 'Open', assigned: 1, ticket_type: '' }).map(chip => chip.label), ['All open', 'No type', 'With an owner'])
  assert.deepEqual(chips({ query: 'lorry' }).map(chip => chip.label), ['All tickets'])
  const all = chips({ query: 'lorry' })[0]
  assert.equal(activeTab(pickFilters({ ...emptyTicketFilters(), query: 'lorry' }, all.patch)).key, 'answer')
})

test('the time of a row is how long the customer waits, or the last change where nobody waits for the team', () => {
  const now = Date.parse('2026-12-05T10:00:00'), settings = { statuses: [{ name: 'Open', state: 'Open' }, { name: 'Done', state: 'Closed' }] }
  const row = { ticket_status: 'Open', creation: '2026-12-01 10:00:00', modified: '2026-12-05 09:30:00', waiting_since: '2026-12-05 07:00:00', reply: 'needed' }
  const look = values => { const { label, late } = rowTime({ ...row, ...values }, settings, now); return [label, late] }
  assert.deepEqual(look({}), ['3 h', false])
  assert.deepEqual(look({ waiting_since: null, reply: '' }), ['4 days', true], 'Without a chat it waits since it was opened')
  assert.deepEqual(look({ waiting_since: null, reply: 'waiting' }), ['30 min', false])
  assert.deepEqual(look({ ticket_status: 'Done', modified: '2026-12-02 10:00:00' }), ['3 days', false])
})

test('a row shows two tags, and the drawer offers what the ticket does not have or a new tag', () => {
  assert.deepEqual(shownTags([1, 2, 3, 4]), { shown: [1, 2], more: [3, 4] })
  const tags = [{ label: 'Urgent', enabled: 1 }, { label: 'North', enabled: 1 }, { label: 'Old stock', enabled: 0 }], values = (...given) => tagOptions(tags, ...given).map(row => row.value)
  assert.deepEqual(values('', ['Urgent']), ['North'])
  assert.deepEqual(values('ur'), ['Urgent'])
  assert.deepEqual(values(' new   one ', [], true), ['new one'])
  assert.equal(tagOptions(tags, 'new one', [], true)[0].label, 'new one', 'The chip of a new tag is its name')
  assert.deepEqual(values('URGENT', [], true), ['Urgent'], 'The same name is no new tag')
  assert.deepEqual(values('old stock', [], true), [], 'A tag that is off is not offered, nor made again')
  assert.deepEqual(values('new'), [])
})

test('a business group narrows every tab, is one chip, and goes when the business type changes', () => {
  const north = JSON.stringify([{ field: 'territory', value: 'North' }, { field: 'area', value: 'Erode' }])
  const filters = pickFilters(startFilters(emptyTicketFilters()), { business_type: 'Customer', group_path: north })
  assert.equal(activeTab(filters).key, 'answer')
  assert.deepEqual(narrowing(filters), { business_type: 'Customer', group_path: north })
  const names = { business: name => name }
  assert.deepEqual(filterChips(filters, names).map(chip => chip.label), ['Customer', 'North › Erode'])
  assert.equal(pickFilters(filters, filterChips(filters, names)[1].patch).group_path, undefined)
  assert.equal(pickFilters(filters, { business_type: 'Supplier' }).group_path, undefined)
  assert.deepEqual(groupLevels('broken'), [])
})

test('an older link with a group and its plain path keeps the group', () => {
  const filters = ticketFiltersFromRoute('#/tickets?business_type=Customer&group=North&group_path=%5B%22North%22%2C%22Erode%22%5D')
  assert.deepEqual([filters.group, filters.group_path], ['North', undefined])
})
