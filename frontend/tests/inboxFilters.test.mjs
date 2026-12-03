import test from 'node:test'
import assert from 'node:assert/strict'
import { EMPTY_FILTERS, NO_RECORD, TABS, VIEWS, channelOptions, filterChips, filterParams, listParams, loadFilters, replyParams, routeFilters, saveFilters, storageKey, withoutFilter, withoutFilters } from '../src/services/inboxFilters.js'

const CHANNELS = [
  { name: 'WA-1', label: 'Sales line', address: '+91 1', medium: 'WhatsApp' },
  { name: 'WA-2', label: 'Support line', address: '+91 2', medium: 'WhatsApp' },
  { name: 'TG-1', label: 'Bot', address: '123', medium: 'Telegram' },
]
const memory = () => { const store = new Map(); return { getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, value), store } }

test('the inbox has All, Unread and Read tabs and the sidebar views; a saved Not linked tab becomes the Not linked view', () => {
  assert.deepEqual(TABS.map(([value, label]) => [value, label]), [['all', 'All'], ['unread', 'Unread'], ['read', 'Read']])
  assert.deepEqual(VIEWS.map(([value, label]) => [value, label]), [['all', 'All chats'], ['mine', 'Assigned to me'], ['starred', 'Starred'], ['unlinked', 'Not linked']])
  const storage = memory()
  storage.setItem(storageKey('ann@x'), JSON.stringify({ tab: 'read' }))
  assert.equal(loadFilters(storage, 'ann@x').tab, 'read')
  storage.setItem(storageKey('ann@x'), JSON.stringify({ tab: 'unlinked' }))
  assert.deepEqual([loadFilters(storage, 'ann@x').tab, loadFilters(storage, 'ann@x').view], ['all', 'unlinked'])
  storage.setItem(storageKey('ann@x'), JSON.stringify({ view: 'mentions' }))
  assert.equal(loadFilters(storage, 'ann@x').view, 'all', 'A view the server does not filter falls back to All chats')
})

test('each sidebar view adds its server filter; Not linked replaces a chosen record', () => {
  const filters = { ...EMPTY_FILTERS, channels: ['WA-1'], businessType: 'Customer', businessName: 'CUST-1' }
  assert.deepEqual(listParams(filters, CHANNELS, 'all'), { channels: '["WA-1"]', business_type: 'Customer', business_name: 'CUST-1' })
  assert.deepEqual(listParams(filters, CHANNELS, 'mine'), { channels: '["WA-1"]', business_type: 'Customer', business_name: 'CUST-1', assigned: 'me' })
  assert.deepEqual(listParams(filters, CHANNELS, 'starred'), { channels: '["WA-1"]', business_type: 'Customer', business_name: 'CUST-1', starred: 1 })
  assert.deepEqual(listParams(filters, CHANNELS, 'unlinked'), { channels: '["WA-1"]', business_type: NO_RECORD })
})

test('filters persist per user and survive a blocked or damaged store', () => {
  const storage = memory()
  const filters = { tab: 'unread', view: 'starred', channels: ['WA-2'], businessType: 'Customer', businessName: 'CUST-1', businessLabel: 'Acme',
    reply: 'waiting', group: { type: 'Customer', value: 'Retail' } }
  saveFilters(storage, 'ann@x', filters)
  assert.deepEqual(loadFilters(storage, 'ann@x'), filters)
  assert.deepEqual(loadFilters(storage, 'bob@x'), EMPTY_FILTERS, 'Another user starts with no filters')
  storage.setItem(storageKey('bob@x'), '{not json')
  assert.deepEqual(loadFilters(storage, 'bob@x'), EMPTY_FILTERS)
  storage.setItem(storageKey('bob@x'), JSON.stringify({ tab: 'mine', channels: 'WA-1', businessType: NO_RECORD, businessName: 'X' }))
  assert.deepEqual(loadFilters(storage, 'bob@x'), { ...EMPTY_FILTERS, businessType: NO_RECORD }, 'Old tabs and bad values fall back')
  const blocked = { getItem() { throw Error('SecurityError') }, setItem() { throw Error('QuotaExceeded') } }
  assert.deepEqual(loadFilters(blocked, 'ann@x'), EMPTY_FILTERS)
  assert.doesNotThrow(() => saveFilters(blocked, 'ann@x', filters))
  assert.doesNotThrow(() => saveFilters(undefined, 'ann@x', filters))
})

test('channel choices follow the medium and only offered channels are sent', () => {
  const capabilities = { inbox_channels: CHANNELS }
  assert.deepEqual(channelOptions(capabilities, 'WhatsApp').map(row => row.name), ['WA-1', 'WA-2'])
  assert.equal(channelOptions(capabilities, 'all').length, 3)
  assert.deepEqual(channelOptions({}, 'all'), [])
  const filters = { ...EMPTY_FILTERS, channels: ['TG-1', 'WA-2'] }
  assert.deepEqual(filterParams(filters, channelOptions(capabilities, 'WhatsApp')), { channels: '["WA-2"]' })
  assert.deepEqual(filterParams(filters, channelOptions(capabilities, 'Email')), {}, 'No offered channel means every channel')
})

test('a business type, one record or no record become request parameters', () => {
  assert.deepEqual(filterParams({ ...EMPTY_FILTERS, businessType: 'Customer' }, []), { business_type: 'Customer' })
  assert.deepEqual(filterParams({ ...EMPTY_FILTERS, businessType: 'Customer', businessName: 'CUST-1' }, []), { business_type: 'Customer', business_name: 'CUST-1' })
  assert.deepEqual(filterParams({ ...EMPTY_FILTERS, businessType: NO_RECORD, businessName: 'stale' }, []), { business_type: NO_RECORD })
  assert.deepEqual(filterParams({ ...EMPTY_FILTERS, businessName: 'stale' }, []), {})
})

test('active filters show as removable chips', () => {
  const filters = { tab: 'unread', view: 'mine', channels: ['WA-1', 'WA-2'], businessType: 'Customer', businessName: 'CUST-1', businessLabel: 'Acme' }
  assert.deepEqual(filterChips(filters, CHANNELS), [{ key: 'channels', label: 'Sales line, Support line' }, { key: 'business', label: 'Customer: Acme' }])
  assert.deepEqual(filterChips({ ...EMPTY_FILTERS, businessType: 'Supplier' }, CHANNELS), [{ key: 'business', label: 'Any Supplier' }])
  assert.deepEqual(filterChips({ ...EMPTY_FILTERS, businessType: NO_RECORD }, CHANNELS), [{ key: 'business', label: 'No business record' }])
  assert.deepEqual(filterChips(EMPTY_FILTERS, CHANNELS), [])
  assert.deepEqual(withoutFilter(filters, 'channels'), { ...filters, channels: [] })
  assert.deepEqual(withoutFilter(filters, 'business'), { ...filters, businessType: '', businessName: '', businessLabel: '', group: null })
  assert.deepEqual(withoutFilters(filters), { ...EMPTY_FILTERS, tab: 'unread', view: 'mine' })
})

test('reply state and group reach the chat list and counts, not the record browser', () => {
  const filters = { ...EMPTY_FILTERS, businessType: 'Customer', reply: 'needed', group: { type: 'Customer', value: '' } }
  assert.deepEqual(filterParams(filters, []), { business_type: 'Customer' })
  assert.deepEqual(replyParams(filters), { reply: 'needed', group: '' }, 'An empty group is the records without a value')
  assert.deepEqual(listParams(filters, [], 'all'), { business_type: 'Customer', reply: 'needed', group: '' })
  assert.deepEqual(listParams(filters, [], 'unlinked'), { business_type: NO_RECORD, reply: 'needed' }, 'Not linked has no group')
  assert.deepEqual(replyParams({ ...filters, businessType: 'Supplier' }), { reply: 'needed' }, 'Another business type drops the group')
  assert.deepEqual(replyParams({ ...filters, reply: 'later' }), { group: '' })
})

test('reply and group chips name the filter and remove only it', () => {
  const filters = { ...EMPTY_FILTERS, businessType: 'Customer', reply: 'waiting', group: { type: 'Customer', value: 'Retail' } }
  assert.deepEqual(filterChips(filters, []), [{ key: 'business', label: 'Any Customer' }, { key: 'group', label: 'Group: Retail' },
    { key: 'reply', label: 'Waiting on customer' }])
  assert.deepEqual(filterChips({ ...filters, reply: 'needed', group: { type: 'Customer', value: '' } }, []).slice(1).map(chip => chip.label), ['Group: Not set', 'Needs reply'])
  assert.deepEqual(withoutFilter(filters, 'reply'), { ...filters, reply: '' })
  assert.deepEqual(withoutFilter(filters, 'group'), { ...filters, group: null })
  assert.deepEqual(withoutFilter(filters, 'business'), { ...filters, businessType: '', businessName: '', businessLabel: '', group: null })
})

test('a dashboard link puts its filters on the inbox and leaves the hash', () => {
  assert.equal(routeFilters('#/messages'), null)
  assert.equal(routeFilters('#/messages?contact=RELAY-CON-1'), null, 'A chat link is not a filter link')
  const routed = routeFilters('#/messages?reply=needed&business_type=Customer&group=Retail&contact=RELAY-CON-1')
  assert.deepEqual(routed, { tab: 'all', hash: '#/messages?contact=RELAY-CON-1', filters: { tab: 'all', view: 'all', channels: [], businessType: 'Customer',
    businessName: '', businessLabel: '', reply: 'needed', group: { type: 'Customer', value: 'Retail' } } })
  const unread = routeFilters('#/messages?tab=unread&business_type=none&group=x')
  assert.deepEqual([unread.tab, unread.filters.businessType, unread.filters.group, unread.hash], ['unread', NO_RECORD, null, '#/messages'])
  assert.equal(routeFilters('#/messages?reply=later&tab=bad').filters.reply, '')
  assert.equal(routeFilters('#/messages?reply=later&tab=bad').tab, 'all')
})
