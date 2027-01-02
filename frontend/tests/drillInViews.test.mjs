import { useLoadMore } from '../src/composables/useLoadMore.js'
import { useDebouncedSearch } from '../src/composables/useDebouncedSearch.js'
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { computed, effectScope, nextTick, ref, watch } from 'vue'
import { closeRoute, openRoute } from '../src/useViewRoute.js'
import { browser } from './browserHistory.js'
import { hasManyNumbers, numberName, whatsappNumbers } from '../src/services/whatsappNumbers.js'
import { inputTime, siteTime } from '../src/services/campaignAudience.js'
import { defaultDashboardRange, emptySettings, emptyTicketFilters, readTicketRoute, statusLook, ticketFilterRoute, ticketRoute } from '../src/services/ticketSettings.js'
import { businessTypeOptions } from '../src/services/ticketForm.js'
import { upcomingTicket } from '../src/services/ticketPanel.js'
import { TICKET_TABS, activeTab, narrowing, pickFilters, startFilters, tabFilters } from '../src/services/ticketList.js'

const settle = () => new Promise(resolve => setTimeout(resolve, 0))

// Runs a component's <script setup> with the given globals and returns the named bindings after mount.
async function component(t, file, values, bindings) {
  const source = await readFile(new URL('../src/components/' + file, import.meta.url), 'utf8')
  const script = source.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import[\s\S]*?from .*\n/gm, '')
  const mounted = [], scope = effectScope()
  const globals = { useLoadMore, useDebouncedSearch, computed, ref, watch, openRoute, closeRoute, onMounted: callback => mounted.push(callback), onBeforeUnmount() {},
    useRealtimeRefresh() {}, ...values }
  const make = new Function(...Object.keys(globals), `${script}\nreturn { ${bindings.join(', ')} };`)
  const state = scope.run(() => make(...Object.values(globals)))
  t.after(() => scope.stop())
  for (const callback of mounted) await callback()
  await settle()
  return state
}

function tickets(t, calls = [], failure = null, taken = null) {
  const api = async (method, values) => {
    calls.push([method, values])
    if (method === 'tickets.close_and_release' && failure) throw Error(failure)
    if (method === 'tickets.take' && taken) throw Error(taken)
    if (method === 'tickets.directory') return { items: [{ name: 'T-1' }, { name: 'T-2' }] }
    if (method === 'business_types.list_types') return [{ business_doctype: 'Customer', enabled: 1 }]
    if (values?.name === 'T-MISSING') throw Error('Ticket not found')
    if (method === 'tickets.read') return { name: values.name, status: 'Open' }
    if (method === 'tickets.tab_counts') return { needs_reply: 1, waiting: 1, mine: 0, unassigned: 1 }
    if (method === 'tickets.dashboard') return { totals: { open: 2, assigned: 1, unassigned: 1, resolved_today: 0, needs_reply: 1, waiting: 1 }, statuses: [], assignees: [], business_types: [], oldest_open: null, recent: [] }
    return { items: [], next: null }
  }
  return component(t, 'TicketsWorkspace.vue', { coreApi: api, inject: () => ref({ ai: true }), nextTick, statusLook, upcomingTicket, emptyTicketFilters, readTicketRoute, ticketRoute, linkedTitle: () => '', toast: () => {},
    startFilters, tabFilters, pickFilters, narrowing, businessTypeOptions, defaultDashboardRange, useTicketSettings: () => ({ settings: ref(emptySettings()), load: async () => {} }) },
  ['selected', 'select', 'close', 'error', 'page', 'setFilter', 'pickTab', 'pick', 'openView', 'view', 'filters', 'readRoute', 'update', 'take', 'saveError', 'load', 'nextTicket', 'refreshView'])
}
const tab = key => TICKET_TABS.find(row => row.key === key)

test('a ticket opened from the list adds one entry, switching replaces it and Back shows the list', async t => {
  const page = browser(t, '#/tickets?view=tickets')
  const state = await tickets(t)
  state.select(state.page.value.items[0])
  state.select(state.page.value.items[1])
  assert.deepEqual(page.entries(), ['#/tickets?view=tickets', '#/tickets?ticket=T-2'])
  page.history.back()
  assert.equal(state.selected.value, null)
  assert.equal(state.view.value, 'tickets')
})

test('the dashboard adds a history entry, the tabs and the filters replace the URL, and the list to answer needs no filter in it', async t => {
  const page = browser(t, '#/tickets')
  const state = await tickets(t)
  assert.equal(activeTab(state.filters.value).key, 'answer')
  state.openView('dashboard')
  await settle()
  assert.deepEqual(page.entries(), ['#/tickets', '#/tickets?view=dashboard'])
  state.openView('tickets')
  await settle()
  assert.deepEqual([page.location.hash, state.view.value], ['#/tickets', 'tickets'])
  state.pickTab(tab('mine'))
  await settle()
  assert.deepEqual(page.entries(), ['#/tickets?mine=1&state=Open'])
  state.setFilter({ query: 'parcel' }); state.pickTab(tab('unowned'))
  await settle()
  assert.deepEqual(page.entries(), ['#/tickets?query=parcel&state=Open&assigned_to='])
  state.setFilter({ query: '' }); state.pickTab(tab('answer'))
  await settle()
  assert.deepEqual(page.entries(), ['#/tickets'])
  state.pick({ types: ['Delivery', 'Payment'], tags: ['Urgent'] })
  await settle()
  const filters = readTicketRoute(page.location.hash).filters
  assert.deepEqual([filters.ticket_type, filters.tags, activeTab(filters).key], ['["Delivery","Payment"]', '["Urgent"]', 'answer'])
})

test('a ticket that left the list still offers the one that came after it', async t => {
  browser(t, '#/tickets')
  const state = await tickets(t)
  state.select(state.page.value.items[0])
  await settle()
  assert.equal(state.nextTicket.value.name, 'T-2')
  state.page.value = { items: [{ name: 'T-0' }, { name: 'T-2' }] }
  await settle()
  assert.equal(state.nextTicket.value.name, 'T-2')
})

test('a long list is read again at its full length', async t => {
  browser(t, '#/tickets')
  const calls = [], state = await tickets(t, calls)
  state.page.value = { items: Array.from({ length: 90 }, (_, index) => ({ name: 'T-' + index })) }
  await state.load()
  assert.equal(calls.filter(([method]) => method === 'tickets.directory').at(-1)[1].limit, 90)
})

test('a ticket event refreshes the list only while it shows, and the counts once', async t => {
  browser(t, '#/tickets')
  const calls = []
  const state = await tickets(t, calls)
  const count = method => calls.filter(([name]) => name === method).length
  let before = [count('tickets.directory'), count('tickets.tab_counts')]
  await state.refreshView()
  assert.deepEqual([count('tickets.directory') - before[0], count('tickets.tab_counts') - before[1]], [1, 1])
  assert.equal(count('tickets.dashboard'), 0, 'The list asks only for the numbers on its tabs')
  state.view.value = 'dashboard'
  await settle()
  before = [count('tickets.directory'), count('tickets.dashboard')]
  await state.refreshView()
  assert.deepEqual([count('tickets.directory') - before[0], count('tickets.dashboard') - before[1]], [0, 1], 'The dashboard view reads only the counts')
  state.view.value = 'tickets'
  await settle()
  assert.equal(count('tickets.directory') - before[0], 1, 'The list reloads once when it shows again')
})

test('a ticket that somebody else took first shows the reason and is read again', async t => {
  browser(t, '#/tickets?ticket=T-1')
  const calls = [], state = await tickets(t, calls, null, 'Bala Kumaran already has this ticket. Only a manager can move it.')
  const reads = () => calls.filter(([method]) => method === 'tickets.read').length, before = reads()
  await state.update('take')
  assert.match(state.saveError.value, /already has this ticket/)
  assert.equal(reads(), before + 1)
})

test('closing a ticket returns to the exact filtered list, also after another tab', async t => {
  const list = '#/tickets?state=Open&assigned_to=a%40example.invalid'
  const page = browser(t, list)
  const state = await tickets(t)
  assert.equal(state.filters.value.assigned_to, 'a@example.invalid')
  state.select({ name: 'T-1' })
  state.close()
  assert.deepEqual(page.entries(), [list])
  assert.equal(state.view.value, 'tickets')
  state.pickTab(tab('done'))
  await settle()
  assert.deepEqual(page.entries(), ['#/tickets?state=Closed&assigned_to=a%40example.invalid'])
})

test('a ticket opened from the dashboard closes back to the dashboard', async t => {
  const page = browser(t, '#/tickets?view=dashboard')
  const state = await tickets(t)
  state.select({ name: 'T-9' })
  assert.deepEqual(page.entries(), ['#/tickets?view=dashboard', '#/tickets?view=dashboard&ticket=T-9'])
  state.close()
  assert.deepEqual(page.entries(), ['#/tickets?view=dashboard'])
  assert.equal(state.view.value, 'dashboard')
})

test('a filter is sent with the list', async t => {
  browser(t, '#/tickets')
  const calls = []
  const state = await tickets(t, calls)
  state.setFilter({ ticket_status: 'Closed', mine: 1 })
  await new Promise(resolve => setTimeout(resolve, 350))
  assert.deepEqual(calls.filter(([method]) => method === 'tickets.directory').at(-1)[1], { query: '', ticket_status: 'Closed', mine: 1, state: 'Open', reply: 'needed' })
})

test('a ticket opened from a chat link closes to the ticket list', async t => {
  const page = browser(t, '#/tickets?ticket=T-2')
  const state = await tickets(t)
  assert.equal(state.view.value, 'tickets')
  state.close()
  assert.deepEqual(page.entries(), ['#/tickets'])
  assert.equal(state.selected.value, null)
})

test('a ticket link opens its detail and a missing ticket falls back to the list', async t => {
  browser(t, '#/tickets?ticket=T-2')
  assert.equal((await tickets(t)).selected.value.name, 'T-2')
  const page = browser(t, '#/tickets?ticket=T-MISSING')
  const state = await tickets(t)
  assert.equal(state.selected.value, null)
  assert.equal(state.error.value, 'Ticket not found')
  assert.equal(page.location.hash, '#/tickets')
})

test('dashboard links select the Tickets tab with assignee, Others or type filters', async t => {
  for (const filters of [{ assigned_to: 'a@example.invalid' }, { assigned_to: '' },
    { exclude_assignees: JSON.stringify(['a@example.invalid', 'b@example.invalid']) }, { ticket_type: 'Delivery' }]) {
    const page = browser(t, '#/tickets?view=dashboard')
    const calls = [], state = await tickets(t, calls)
    openRoute(ticketFilterRoute(filters))
    state.readRoute()
    assert.equal(state.view.value, 'tickets')
    await state.load()
    assert.deepEqual(calls.filter(([method]) => method === 'tickets.directory').at(-1)[1], { ...emptyTicketFilters(), ...filters })
    page.history.back()
    assert.equal(state.view.value, 'dashboard')
  }
})

test('failed saves remain in the open ticket dialog across list refreshes and clear on close', async t => {
  browser(t, '#/tickets')
  const state = await tickets(t, [], 'Choose an enabled owner')
  state.select(state.page.value.items[0])
  await settle()
  await state.update('close')
  assert.equal(state.selected.value.name, 'T-1')
  assert.equal(state.saveError.value, 'Choose an enabled owner')
  assert.equal(state.error.value, '')
  await state.load()
  assert.equal(state.saveError.value, 'Choose an enabled owner')
  state.close()
  assert.equal(state.saveError.value, '')
})

function campaigns(t, capabilities = {}, calls = []) {
  const campaign = ref(null), error = ref('')
  const workspace = {
    busy: ref(false), error, items: ref([]), campaign, sheet: ref(null), templates: ref([]), filter: ref(''), replyWindow: ref(null),
    refresh() {}, loadTemplates(channel) { calls.push(['templates', channel]) },
    async create(values) { calls.push(['create', values]); campaign.value = { name: 'C-NEW', counts: {} }; return campaign.value },
    async open(name) { if (name === 'C-MISSING') error.value = 'Campaign not found'; else campaign.value = { name, counts: {} } },
  }
  const values = { inject: () => ref(capabilities), useCampaigns: () => workspace, channelFeature: () => false, messageTypes: () => [],
    placeholders: () => [], missingMapping: () => [], hasManyNumbers, numberName, whatsappNumbers, campaignMessage: () => ({}),
    inputTime, siteTime }
  return component(t, 'CampaignsWorkspace.vue', values, ['campaign', 'creating', 'openCampaign', 'startCreate', 'back', 'ready', 'title',
    'template', 'number', 'chooseNumber', 'create'])
}

test('a campaign on a site with two numbers names its number and lists that number\'s templates', async t => {
  browser(t, '#/whatsapp?tab=campaigns')
  const calls = []
  const state = await campaigns(t, { whatsapp_numbers: [{ name: 'WA-1', label: 'Sales line' }, { name: 'WA-2', label: 'Support line' }] }, calls)
  state.startCreate()
  assert.deepEqual(calls, [])
  state.title.value = 'Winter launch'; state.template.value = 'offer|en'
  assert.equal(Boolean(state.ready.value), false)
  state.chooseNumber('WA-2')
  assert.equal(state.template.value, '')
  state.template.value = 'offer|en'
  assert.equal(Boolean(state.ready.value), true)
  await state.create()
  assert.deepEqual(calls, [['templates', 'WA-2'], ['create', { title: 'Winter launch', template_name: 'offer', language: 'en', channel: 'WA-2' }]])
})

test('a one-number site creates a campaign as before', async t => {
  browser(t, '#/whatsapp?tab=campaigns')
  const calls = []
  const state = await campaigns(t, { whatsapp_numbers: [{ name: 'WA-1', label: 'Sales line' }] }, calls)
  state.startCreate()
  state.title.value = 'Winter launch'; state.template.value = 'offer|en'
  assert.equal(Boolean(state.ready.value), true)
  await state.create()
  assert.deepEqual(calls, [['templates', undefined], ['create', { title: 'Winter launch', template_name: 'offer', language: 'en' }]])
})

test('a campaign opened from the list adds one entry and Back shows the list', async t => {
  const page = browser(t, '#/whatsapp?tab=campaigns')
  const state = await campaigns(t)
  state.openCampaign('C-1')
  await settle()
  assert.equal(page.location.hash, '#/whatsapp?tab=campaigns&campaign=C-1')
  page.history.back()
  assert.equal(state.campaign.value, null)
  state.startCreate()
  state.back()
  assert.deepEqual(page.entries(), ['#/whatsapp?tab=campaigns'])
  assert.equal(state.creating.value, false)
})

test('a campaign link opens it and a missing campaign falls back to the list', async t => {
  browser(t, '#/whatsapp?tab=campaigns&campaign=C-2')
  assert.equal((await campaigns(t)).campaign.value.name, 'C-2')
  const page = browser(t, '#/whatsapp?tab=campaigns&campaign=C-MISSING')
  const state = await campaigns(t)
  assert.equal(state.campaign.value, null)
  assert.equal(page.location.hash, '#/whatsapp?tab=campaigns')
})

function teams(t) {
  const api = async method => {
    if (method === 'api.business_types') return ['Customer']
    if (method === 'business_groups.directory') return { field: 'territory', items: [{ value: 'North', label: 'North' }, { value: 'South', label: 'South' }] }
    return { items: [], next: null }
  }
  return component(t, 'TeamsWorkspace.vue', { coreApi: api }, ['selected', 'groups', 'choose', 'clearSelection'])
}

test('a business group opened from the list adds one entry, switching replaces it and Back shows the groups', async t => {
  const page = browser(t, '#/teams')
  const state = await teams(t)
  state.choose(state.groups.value[0])
  state.choose(state.groups.value[1])
  assert.deepEqual(page.entries(), ['#/teams', '#/teams?business_doctype=Customer&group=South'])
  page.history.back()
  assert.equal(state.selected.value, null)
})

test('the mobile back button returns to the group list entry and a missing group link falls back', async t => {
  const page = browser(t, '#/teams')
  const state = await teams(t)
  state.choose(state.groups.value[0])
  state.clearSelection()
  assert.deepEqual(page.entries(), ['#/teams'])
  const missing = browser(t, '#/teams?business_doctype=Customer&group=West')
  assert.equal((await teams(t)).selected.value, null)
  assert.equal(missing.location.hash, '#/teams')
})
