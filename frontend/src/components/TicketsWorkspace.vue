<script setup>
import { useLoadMore } from '../composables/useLoadMore'
import { useDebouncedSearch } from '../composables/useDebouncedSearch'
import { linkedTitle } from '../services/linkedTitle'
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Button, ErrorMessage, toast } from '@relay/ui'
import TicketSettings from './TicketSettings.vue'
import TicketDashboard from './tickets/TicketDashboard.vue'
import TicketList from './tickets/TicketList.vue'
import TicketPage from './tickets/TicketPage.vue'
import NewTicketDialog from './tickets/NewTicketDialog.vue'
import { useTicketSettings } from '../composables/useTicketSettings'
import { defaultDashboardRange, emptyTicketFilters, readTicketRoute, statusLook, ticketRoute } from '../services/ticketSettings'
import { coreApi } from '../services/coreApi'
import { businessTypeOptions } from '../services/ticketForm'
import { narrowing, pickFilters, startFilters, tabFilters } from '../services/ticketList'
import { upcomingTicket } from '../services/ticketPanel'
import { useRealtimeRefresh } from '../composables/useRealtimeRefresh'
import { closeRoute, openRoute } from '../useViewRoute'
const capabilities = inject('relayCapabilities', ref({}))
const aiEnabled = computed(() => Boolean(capabilities.value?.ai))
const { settings, load: loadSettings } = useTicketSettings()
const view = ref('tickets')
const businessTypes = ref([])
const typeOptions = computed(() => businessTypeOptions(businessTypes.value))
const filters = ref(startFilters(readTicketRoute(location.hash).filters))
const page = ref({ items: [] }), selected = ref(null), error = ref(''), saveError = ref(''), creating = ref(false)
const listBusy = ref(false), detailBusy = ref(false), saving = ref(false)
// The numbers of the dashboard, and those on the tabs, which follow the filters. Both refresh with ticket events.
const counts = ref(null), tabCounts = ref(null)
// The dashboard's range metrics, read for the range in the URL while the dashboard shows, and its to-do board.
const range = ref(defaultDashboardRange()), metrics = ref(null), todo = ref(null)
// The ticket to offer after the open one; it is kept when the open one leaves the list.
const nextTicket = ref(null)
watch([page, selected, settings], () => {
  nextTicket.value = selected.value ? upcomingTicket(settings.value, page.value.items, selected.value.name, nextTicket.value) : null
})
// The list that a bare #/tickets shows has no filters in its URL.
const sameFilters = (one, other) => ticketRoute({ filters: one }) === ticketRoute({ filters: other })
const route = ticket => ticketRoute({ view: view.value, range: range.value, ticket,
  filters: sameFilters(filters.value, startFilters(emptyTicketFilters())) ? {} : filters.value })
const listRoute = () => route('')
watch(listRoute, hash => { if (location.hash.startsWith('#/tickets') && !selected.value) openRoute(hash, true) })
let generation = 0, detailGeneration = 0, countGeneration = 0, metricGeneration = 0, todoGeneration = 0
async function loadCounts() {
  const request = ++countGeneration, tabs = view.value === 'tickets'
  try {
    const result = tabs ? await coreApi('tickets.tab_counts', narrowing(filters.value)) : await coreApi('tickets.dashboard')
    if (request === countGeneration) (tabs ? tabCounts : counts).value = result
  }
  catch (e) { if (request === countGeneration) error.value = e.message }
}
// A custom range waits for both dates; the previous figures stay until the new ones arrive.
async function loadMetrics() {
  const { period, start, end } = range.value
  if (view.value !== 'dashboard' || (period === 'custom' && !(start && end))) return
  const request = ++metricGeneration
  try {
    const result = await coreApi('ticket_dashboard.metrics', period === 'custom' ? { period, start, end } : { period })
    if (request === metricGeneration) metrics.value = result
  } catch (e) { if (request === metricGeneration) error.value = e.message }
}
async function loadTodo() {
  if (view.value !== 'dashboard') return
  const request = ++todoGeneration
  try { const result = await coreApi('ticket_dashboard.todo'); if (request === todoGeneration) todo.value = result }
  catch (e) { if (request === todoGeneration) error.value = e.message }
}
watch(() => JSON.stringify(range.value), () => { metrics.value = null })
watch([view, () => JSON.stringify(range.value)], () => { error.value = ''; loadMetrics() })
watch(view, () => { loadCounts(); loadTodo() })
async function detail(name) {
  const request = ++detailGeneration; detailBusy.value = true
  try {
    const ticket = await coreApi('tickets.read', { name })
    if (request === detailGeneration && selected.value?.name === name) selected.value = ticket
  } catch (e) {
    if (request === detailGeneration) { close(); error.value = e.message }
  } finally { if (request === detailGeneration) detailBusy.value = false }
}
// A refresh reads as many rows as the list shows, so the place in a long list stays.
async function load(cursor = {}) {
  const request = ++generation; listBusy.value = true; error.value = ''
  const shown = page.value.items.length
  try {
    const [result] = await Promise.all([
      coreApi('tickets.directory', { ...filters.value, ...cursor, ...(!cursor.after && shown > 30 ? { limit: Math.min(shown, 200) } : {}) }),
      selected.value ? detail(selected.value.name) : Promise.resolve(),
    ])
    if (request === generation) page.value = { ...result, items: cursor.after ? [...page.value.items, ...result.items] : result.items }
  } catch (e) { if (request === generation) error.value = e.message }
  finally { if (request === generation) listBusy.value = false }
}
const setFilter = values => { filters.value = startFilters({ ...filters.value, ...values }) }
const pickTab = tab => { filters.value = tabFilters(tab, filters.value) }
const pick = values => { filters.value = pickFilters(filters.value, values) }
const replaceFilters = values => { filters.value = startFilters({ ...emptyTicketFilters(), ...values }) }
// The dashboard and the settings are pages of their own, so Back returns from them to the list.
function openView(name) {
  view.value = name
  if (name === 'tickets') closeRoute(listRoute())
  else openRoute(listRoute())
}
function dismiss() { ++detailGeneration; selected.value = null; detailBusy.value = false; saveError.value = ''; nextTicket.value = null }
function select(row) {
  openRoute(route(row.name), !!selected.value)
  show(row)
}
function show(row) {
  dismiss(); selected.value = row; error.value = ''
  detail(row.name)
}
function close() {
  const name = selected.value?.name
  closeRoute(listRoute()); dismiss()
  nextTick(() => list.value?.focusRow(name))
}
const list = ref(null)
function created(ticket) {
  toast('Ticket ' + ticket.name + ' created')
  loadCounts(); load(); select(ticket)
}
function readRoute() {
  if (location.hash.split('?')[0] !== '#/tickets') return
  const target = readTicketRoute(location.hash), wanted = startFilters(target.filters)
  view.value = target.view
  if (!sameFilters(wanted, filters.value)) filters.value = wanted
  if (target.view === 'dashboard' && JSON.stringify(target.range) !== JSON.stringify(range.value)) range.value = target.range
  const name = target.ticket
  if (!name) { if (selected.value) { const left = selected.value.name; dismiss(); nextTick(() => list.value?.focusRow(left)) } }
  else if (name !== selected.value?.name) show(page.value.items.find(row => row.name === name) || { name })
}
// What the person can change on a ticket: the API method, and the words once it is done.
const CHANGES = {
  claim: ['tickets.claim', () => 'You took over. AI is stopped for this conversation.'],
  resume_ai: ['tickets.resume_ai', () => 'AI resumed'],
  close: ['tickets.close_and_release', () => 'Ticket done'],
  status: ['tickets.update_status', values => 'Status: ' + statusLook(settings.value, { ticket_status: values.status }).label],
  type: ['tickets.update_type', () => 'Type changed'],
  tags: ['ticket_problems.update_tags', () => 'Tags changed'],
  need: ['ticket_problems.update_need', () => 'Saved'],
  belongs: ['ticket_problems.add_messages', () => 'Belongs to this ticket now'],
  take: ['tickets.take', () => 'This ticket is yours'],
  assign: ['tickets.assign', values => values.user ? linkedTitle('User', values.user, 'Your colleague') + ' has this ticket now' : 'This ticket has no owner now'],
}
async function update(change, values = {}, name = selected.value.name) {
  const [method, words] = CHANGES[change], open = () => selected.value?.name === name
  saving.value = true; saveError.value = ''
  try {
    await coreApi(method, { name, ...values }, true)
    await load()
    toast(words(values))
    return true
  } catch (e) {
    if (change === 'take') await load()  // Somebody else was first: show who has it now.
    if (open()) saveError.value = e.message
    else error.value = e.message
    return false
  } finally { saving.value = false }
}
const take = row => update('take', {}, row.name)
function splitOff(ticket) {
  toast('Ticket ' + ticket.name + ' created')
  load(); loadCounts()
}
useDebouncedSearch(() => JSON.stringify(narrowing(filters.value)), loadCounts)
useDebouncedSearch(() => JSON.stringify(filters.value), () => load(), () => { ++generation; page.value = { items: [] }; listBusy.value = true })
onMounted(() => {
  loadSettings().catch(e => { error.value = e.message })
  coreApi('business_types.list_types').then(rows => { businessTypes.value = rows }, e => { error.value = e.message })
  loadCounts()
})
onMounted(() => { readRoute(); load(); window.addEventListener('popstate', readRoute); window.addEventListener('hashchange', readRoute) })
onBeforeUnmount(() => { window.removeEventListener('popstate', readRoute); window.removeEventListener('hashchange', readRoute) })
// One coalesced refresh per burst of ticket events: the counts always, the list only while it shows.
let listStale = false
function refreshView() {
  listStale = view.value !== 'tickets'
  return listStale ? Promise.all([loadCounts(), loadMetrics(), loadTodo()]) : Promise.all([load(), loadCounts()])
}
watch(view, value => { if (value === 'tickets' && listStale) { listStale = false; load() } })
useRealtimeRefresh(['Relay Ticket'], ['tickets', 'messages'], refreshView)
const busy = computed(() => listBusy.value || detailBusy.value || saving.value)
const ticketSentinel = useLoadMore({ loading: busy, hasMore: () => page.value.next && !selected.value, error, load: () => load(page.value.next) })
const pageTitle = computed(() => view.value === 'settings' ? 'Statuses and types' : 'Dashboard')
</script>
<template>
  <div class="relay-page ticket-desk">
    <main v-if="view !== 'tickets' && !selected" class="page-main" :aria-label="pageTitle">
      <header class="page-head"><Button label="Tickets" icon-left="chevron-left" variant="ghost" class="hit-zone" @click="openView('tickets')" /><h2>{{ pageTitle }}</h2></header>
      <div v-if="view === 'settings'" class="ticket-desk__settings"><TicketSettings v-if="settings.can_manage" /><p v-else class="page-note">Only a manager can change statuses and types.</p></div>
      <div v-else class="ticket-desk__dashboard"><ErrorMessage :message="error" /><TicketDashboard v-model:range="range" :settings="settings" :counts="counts" :metrics="metrics" :todo="todo" @open="select" /></div>
    </main>
    <TicketList v-show="view === 'tickets' && !selected" ref="list" :items="page.items" :settings="settings" :counts="tabCounts" :filters="filters" :business-types="typeOptions" :busy="listBusy" :saving="saving" :error="error"
      @open="select" @take="take" @tab="pickTab" @pick="pick" @filter="setFilter" @replace="replaceFilters" @view="openView" @create="creating = true" @retry="load()">
      <div v-if="page.next" ref="ticketSentinel" class="h-px" aria-hidden="true" />
    </TicketList>
    <NewTicketDialog v-model="creating" :business-types="typeOptions" @created="created" />
    <TicketPage v-if="selected" :ticket="selected" :settings="settings" :error="saveError" :busy="detailBusy || saving" :saving="saving" :ai-enabled="aiEnabled" :capabilities="capabilities" :back="view === 'dashboard' ? 'Dashboard' : 'Tickets'" :next="nextTicket" :change="update"
      @close="close" @next="select(nextTicket)" @refresh="detail(selected.name)" @split="splitOff" />
  </div>
</template>

<style scoped>
.ticket-desk { grid-template-columns:minmax(0,1fr); grid-template-rows:minmax(0,1fr); }
.ticket-desk__dashboard { display:flex; flex-direction:column; gap:12px; padding:16px 20px; }
.ticket-desk__settings { padding:16px 20px 32px; }
</style>
