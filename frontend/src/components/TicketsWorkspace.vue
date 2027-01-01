<script setup>
import { useLoadMore } from '../composables/useLoadMore'
import { useDebouncedSearch } from '../composables/useDebouncedSearch'
import { recordTitle } from '../services/recordTitle'
import { linkedTitle } from '../services/linkedTitle'
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Button, ErrorMessage, FeatherIcon, TextInput, toast } from '@relay/ui'
import TicketSettings from './TicketSettings.vue'
import PageSidebar from './shell/PageSidebar.vue'
import TicketDashboard from './tickets/TicketDashboard.vue'
import TicketPanel from './tickets/TicketPanel.vue'
import NewTicketDialog from './tickets/NewTicketDialog.vue'
import TicketRow from './tickets/TicketRow.vue'
import { useTicketSettings } from '../composables/useTicketSettings'
import { defaultDashboardRange, emptyTicketFilters, isClosed, pickerOptions, readTicketRoute, statusLook, ticketRoute, ticketViewFilters, ticketViewKey, ticketViews } from '../services/ticketSettings'
import { windowLabel } from '../services/ticketDashboard'
import { coreApi } from '../services/coreApi'
import { businessTypeOptions } from '../services/ticketForm'
import { customerCell, nextOpenTicket, ticketAge, waitingLook } from '../services/ticketPanel'
import { useRealtimeRefresh } from '../composables/useRealtimeRefresh'
import LoadingRows from './LoadingRows.vue'
import { dateTime } from './relativeTime'
import { DOCKED_PANEL_WIDTH, useMobileLayout, useWideScreen } from '../composables/useMobileLayout'
import { closeRoute, openRoute } from '../useViewRoute'
const capabilities = inject('relayCapabilities', ref({}))
const aiEnabled = computed(() => Boolean(capabilities.value?.ai))
const me = window.frappe?.session?.user || ''
const { settings, load: loadSettings } = useTicketSettings()
const view = ref('tickets')
const businessTypes = ref([])
const typeOptions = computed(() => businessTypeOptions(businessTypes.value))
const filters = ref(emptyTicketFilters())
const typeLabel = doctype => typeOptions.value.find(row => row.value === doctype)?.label || doctype
const page = ref({ items: [] }), selected = ref(null), error = ref(''), saveError = ref(''), creating = ref(false)
const listBusy = ref(false), detailBusy = ref(false), saving = ref(false)
const busy = computed(() => listBusy.value || detailBusy.value || saving.value)
const statusOptions = computed(() => pickerOptions(settings.value.statuses, 'All statuses'))
const look = ticket => statusLook(settings.value, ticket)
// List rows with their customer line, age and waiting time. The red of an old ticket is for one without a chat; the others show who waits.
const rows = computed(() => page.value.items.map(row => {
  const age = ticketAge(row.creation), customer = customerCell(row, typeLabel)
  const groups = (page.value.group_fields || []).map(field => row.group_values?.[field.fieldname])
  return { ...row, about: [customer.name, customer.note, ...groups].filter(Boolean).join(' · '), age: age.label, waiting: waitingLook(row.waiting_since),
    stale: age.stale && !row.reply && !isClosed(settings.value, row) }
}))
const hasFilters = computed(() => Object.entries(filters.value).some(([key, value]) => ['assigned_to', 'ticket_type', 'group'].includes(key) || Boolean(value)))
// The dashboard numbers count the sidebar views and the stat cards; they refresh with ticket events.
const counts = ref(null)
// The dashboard's range metrics, read for the range in the URL while the dashboard shows, and its to-do board.
const range = ref(defaultDashboardRange()), metrics = ref(null), todo = ref(null)
const views = computed(() => ticketViews(counts.value, settings.value, me, typeOptions.value))
const manage = computed(() => ({ key: 'manage', title: 'Manage', items: [{ key: 'dashboard', label: 'Dashboard', icon: 'chart-column', view: 'dashboard' },
  ...(settings.value.can_manage ? [{ key: 'settings', label: 'Statuses and types', icon: 'settings', view: 'settings' }] : [])] }))
const sections = computed(() => [...views.value, manage.value])
const activeView = computed(() => ticketViewKey(views.value, filters.value))
const activeItem = computed(() => views.value.flatMap(section => section.items).find(item => item.key === activeView.value))
// Who waits for an answer, where the view does not say it already.
const replyView = computed(() => Boolean(activeItem.value?.filters?.reply))
const pickedStatus = computed(() => filters.value.ticket_status || (filters.value.reply && !replyView.value ? 'reply:' + filters.value.reply : ''))
const heading = computed(() => activeItem.value ? (activeItem.value.key.startsWith('type:') ? 'Open · ' + activeItem.value.label : activeItem.value.label) : 'Filtered tickets')
// Beside the list on wide screens; a narrow screen shows the list or the ticket, and a phone the ticket as its own page.
const isMobile = useMobileLayout(), splitWide = useWideScreen(1100), dockedWide = useWideScreen(DOCKED_PANEL_WIDTH)
const details = ref(dockedWide.value)
watch(dockedWide, value => { details.value = value })
const alone = computed(() => Boolean(selected.value) && (view.value !== 'tickets' || (!splitWide.value && !isMobile.value)))
const backLabel = computed(() => view.value === 'dashboard' ? 'Back to dashboard' : isMobile.value || alone.value ? 'Back to tickets' : '')
// The ticket to offer once the open one is closed; it is picked before the closed one leaves the list.
const nextTicket = ref(null)
// Dashboard filters that have no control of their own on the list.
const filterLabel = computed(() => {
  if (activeView.value) return ''
  const { state, reply, assigned, resolved_today, assigned_to, ticket_type, exclude_assignees, unlinked, mine, business_type, group,
    created_after, created_before, resolved_after, resolved_before } = filters.value
  const overdue = created_before && !created_after
  return [resolved_today && 'Resolved today', resolved_after && 'Resolved ' + windowLabel(resolved_after, resolved_before),
    !resolved_today && !resolved_after && !overdue && !reply && state && state + ' tickets', reply && (reply === 'needed' ? 'Needs reply' : 'Waiting for customer'), overdue && 'Open since before ' + dateTime(created_before), Number(mine) && 'Assigned to me',
    business_type && 'Business type: ' + typeLabel(business_type), group !== undefined && 'Group: ' + (group || 'Not set'), assigned && 'With an owner',
    exclude_assignees && 'Other assignees', assigned_to === '' ? 'Unassigned' : assigned_to && 'Assigned to: ' + linkedTitle('User', assigned_to),
    ticket_type !== undefined && 'Type: ' + (ticket_type || 'No type'), unlinked && 'Not linked to a business record',
    created_after && 'Created ' + windowLabel(created_after, created_before)].filter(Boolean).join(' · ')
})
const resetFilters = () => { filters.value = emptyTicketFilters() }
const listRoute = () => ticketRoute({ view: view.value, filters: filters.value, range: range.value })
watch(listRoute, route => { if (location.hash.startsWith('#/tickets') && !selected.value) openRoute(route, true) })
let generation = 0, detailGeneration = 0, countGeneration = 0, metricGeneration = 0, todoGeneration = 0
async function loadCounts() {
  const request = ++countGeneration
  try { const result = await coreApi('tickets.dashboard'); if (request === countGeneration) counts.value = result }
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
watch(view, () => loadTodo())
async function detail(name) {
  const request = ++detailGeneration; detailBusy.value = true
  try {
    const ticket = await coreApi('tickets.read', { name })
    if (request === detailGeneration && selected.value?.name === name) selected.value = ticket
  } catch (e) {
    if (request === detailGeneration) { close(); error.value = e.message }
  } finally { if (request === detailGeneration) detailBusy.value = false }
}
async function load(cursor = {}) {
  const request = ++generation; listBusy.value = true; error.value = ''
  try {
    const [result] = await Promise.all([
      coreApi('tickets.directory', { ...filters.value, ...cursor }),
      selected.value ? detail(selected.value.name) : Promise.resolve(),
    ])
    if (request === generation) page.value = { ...result, items: cursor.after ? [...page.value.items, ...result.items] : result.items }
  } catch (e) { if (request === generation) error.value = e.message }
  finally { if (request === generation) listBusy.value = false }
}
const setFilter = values => { filters.value = { ...filters.value, ...values } }
// The select holds the statuses and who waits for an answer; one of them counts at a time, except in the reply views.
function pickStatus(value) {
  const { state, resolved_today, reply, ...rest } = filters.value
  if (value.startsWith('reply:')) filters.value = { ...rest, state: 'Open', ticket_status: '', reply: value.slice(6) }
  else filters.value = { ...rest, ...(replyView.value ? { state, reply } : {}), ticket_status: value }
}
function pickView(item) {
  if (item.view) { if (selected.value) close(); view.value = item.view; return }
  if (selected.value && !splitWide.value) close()
  view.value = 'tickets'
  filters.value = ticketViewFilters(item, filters.value)
}
function dismiss() { ++detailGeneration; selected.value = null; detailBusy.value = false; saveError.value = ''; nextTicket.value = null }
function select(row) {
  openRoute(ticketRoute({ view: view.value, filters: filters.value, range: range.value, ticket: row.name }), !!selected.value)
  show(row)
}
function show(row) {
  dismiss(); selected.value = row; error.value = ''
  detail(row.name)
}
function close() { closeRoute(listRoute()); dismiss() }
function created(ticket) {
  toast('Ticket ' + ticket.name + ' created')
  loadCounts(); load(); select(ticket)
}
function readRoute() {
  if (location.hash.split('?')[0] !== '#/tickets') return
  const route = readTicketRoute(location.hash)
  view.value = route.view
  if (JSON.stringify(route.filters) !== JSON.stringify(filters.value)) filters.value = route.filters
  if (route.view === 'dashboard' && JSON.stringify(route.range) !== JSON.stringify(range.value)) range.value = route.range
  const name = route.ticket
  if (!name) { if (selected.value) dismiss() }
  else if (name !== selected.value?.name) show(page.value.items.find(row => row.name === name) || { name })
}
const updated = {
  claim: () => 'You took over. AI is stopped for this conversation.',
  resume_ai: () => 'AI resumed',
  close_and_release: () => 'Ticket closed',
  update_status: values => 'Status changed to ' + (settings.value.statuses.find(row => row.name === values.status)?.label || values.status),
  take: () => 'This ticket is yours',
  assign: values => values.user ? 'Assigned to ' + linkedTitle('User', values.user) : 'Owner removed',
}
async function update(method, values = {}) {
  const name = selected.value.name, following = nextOpenTicket(settings.value, page.value.items, name)
  saving.value = true; saveError.value = ''
  try {
    await coreApi('tickets.' + method, { name, ...values }, true)
    nextTicket.value = selected.value?.name === name ? following : null
    if (selected.value?.name === name) await load()
    toast(updated[method](values))
  } catch (e) {
    if (selected.value?.name === name) saveError.value = e.message
    else error.value = e.message
    if (method === 'take') load()  // Somebody else was first: show who has it now.
  } finally { saving.value = false }
}
useDebouncedSearch(() => JSON.stringify(filters.value), () => load(), () => { ++generation; page.value = { items: [] }; listBusy.value = true })
onMounted(() => {
  loadSettings().catch(e => { error.value = e.message })
  coreApi('business_types.list_types').then(rows => { businessTypes.value = rows }, e => { error.value = e.message })
  loadCounts()
})
onMounted(() => { load(); readRoute(); window.addEventListener('popstate', readRoute); window.addEventListener('hashchange', readRoute) })
onBeforeUnmount(() => { window.removeEventListener('popstate', readRoute); window.removeEventListener('hashchange', readRoute) })
// One coalesced refresh per burst of ticket events: the counts always, the list only while it shows.
let listStale = false
function refreshView() {
  listStale = view.value !== 'tickets'
  return listStale ? Promise.all([loadCounts(), loadMetrics(), loadTodo()]) : Promise.all([load(), loadCounts()])
}
watch(view, value => { if (value === 'tickets' && listStale) { listStale = false; load() } })
useRealtimeRefresh(['Relay Ticket'], ['tickets', 'messages'], refreshView)
// The arrow keys walk the list; Enter opens the focused ticket.
function walk(event, step) {
  const items = [...event.currentTarget.querySelectorAll('.ticket-row')]
  items[items.indexOf(document.activeElement) + step]?.focus()
}
const ticketSentinel = useLoadMore({ loading: busy, hasMore: () => page.value.next, error, load: () => load(page.value.next) })
</script>
<template>
  <div class="relay-page ticket-page" :class="{ 'is-split': view === 'tickets' }">
    <PageSidebar title="Tickets" label="Ticket views" :sections="sections" :active="view === 'tickets' ? activeView : view" @select="pickView" />
    <main v-if="!alone && view === 'settings' && settings.can_manage" class="page-main" aria-label="Ticket statuses and types">
      <header class="page-head"><h2>Statuses and types</h2></header>
      <div class="settings-page"><TicketSettings /></div>
    </main>
    <main v-else-if="!alone && view === 'dashboard'" class="page-main" aria-label="Ticket dashboard">
      <header class="page-head"><h2>Dashboard</h2></header>
      <div class="ticket-dashboard-wrap"><ErrorMessage :message="error" /><TicketDashboard v-model:range="range" :settings="settings" :counts="counts" :metrics="metrics" :todo="todo" @open="select" /></div>
    </main>
    <main v-else-if="!alone" class="ticket-list" aria-label="Tickets">
      <header class="ticket-list__head">
        <h2>{{ heading }}</h2><small v-if="activeItem?.count != null">{{ activeItem.count }}</small>
        <Button v-if="typeOptions.length" class="hit-zone" variant="solid" icon-left="plus" label="New ticket" @click="creating = true" />
      </header>
      <div class="ticket-list__filters">
        <TextInput v-model="filters.query" class="page-search" type="search" placeholder="Search tickets" aria-label="Search tickets" maxlength="80"><template #prefix><FeatherIcon name="search" /></template></TextInput>
        <select class="page-select" aria-label="Ticket status" :value="pickedStatus" @change="pickStatus($event.target.value)">
          <option v-for="option in statusOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
          <optgroup v-if="!replyView" label="Who waits"><option value="reply:needed">Needs reply</option><option value="reply:waiting">Waiting for customer</option></optgroup>
        </select>
      </div>
      <div v-if="filterLabel" class="ticket-list__filter"><span :title="filterLabel">{{ filterLabel }}</span><Button label="Clear" variant="ghost" size="xs" class="hit-zone" aria-label="Clear filter" @click="resetFilters" /></div>
      <div v-if="error" class="ticket-list__error"><ErrorMessage :message="error" /><Button label="Try again" variant="outline" :disabled="listBusy" @click="load()" /></div>
      <div class="ticket-list__rows" @keydown.down.prevent="walk($event, 1)" @keydown.up.prevent="walk($event, -1)">
        <LoadingRows v-if="listBusy && !rows.length" label="Loading tickets…" :count="6" />
        <TicketRow v-for="row in rows" :key="row.name" :row="row" :look="look(row)" :active="selected?.name === row.name" @open="select" />
        <div v-if="!listBusy && !error && !rows.length" class="page-empty">
          <strong>No tickets here</strong><p>{{ hasFilters ? 'Try another view or clear the search.' : 'Tickets will appear here when they are created.' }}</p>
          <Button v-if="hasFilters" label="Show all tickets" variant="outline" @click="resetFilters" />
        </div>
        <div v-if="page.next" ref="ticketSentinel" class="h-px" aria-hidden="true" />
      </div>
    </main>
    <NewTicketDialog v-model="creating" :business-types="typeOptions" @created="created" />
    <TicketPanel v-if="selected" v-model:details="details" :class="{ 'ticket-alone': alone }" :ticket="selected" :settings="settings" :error="saveError" :busy="detailBusy || saving" :ai-enabled="aiEnabled" :back="backLabel" :next="nextTicket"
      @update="update" @close="close" @next="select(nextTicket)" @refresh="detail(selected.name)" />
    <div v-else-if="view === 'tickets' && splitWide" class="ticket-none"><FeatherIcon name="ticket" :size="24" /><strong>Select a ticket</strong><p>Read it and answer it here.</p></div>
  </div>
</template>

<style scoped>
.ticket-page { grid-template-columns:220px minmax(0,1fr); }
.ticket-page.is-split { grid-template-columns:220px 330px minmax(0,1fr); }
.ticket-alone { grid-column:2 / -1; }
.ticket-dashboard-wrap { display:flex; flex-direction:column; gap:12px; padding:16px 20px; }
.ticket-list { display:flex; flex-direction:column; min-width:0; min-height:0; border-right:1px solid var(--relay-stroke); }
.ticket-list__head { display:flex; flex:none; align-items:center; gap:8px; min-height:52px; padding:8px 12px 8px 16px; }
.ticket-list__head h2 { min-width:0; overflow:hidden; color:var(--relay-ink); font-size:15px; font-weight:600; text-overflow:ellipsis; white-space:nowrap; }
.ticket-list__head small { color:var(--relay-ink-3); font-size:12.5px; font-variant-numeric:tabular-nums; }
.ticket-list__head .relay-button { flex:none; margin-left:auto; }
.ticket-list__filters { display:flex; flex:none; gap:8px; padding:0 12px 10px; border-bottom:1px solid var(--relay-stroke); }
.ticket-list__filters .page-search { flex:1; min-width:0; }
.ticket-list__filters .page-search :deep(.relay-input-shell) { min-height:30px; background:var(--relay-layer); }
.ticket-list__filters .page-select { flex:0 1 128px; min-width:0; }
.ticket-list__filter { display:flex; flex:none; align-items:center; gap:8px; padding:6px 12px 6px 16px; border-bottom:1px solid var(--relay-stroke); background:var(--relay-panel); color:var(--relay-ink-2); font-size:12.5px; }
.ticket-list__filter > span { flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.ticket-list__error { display:flex; flex-direction:column; align-items:flex-start; gap:8px; padding:12px 16px; }
.ticket-list__rows { flex:1; min-height:0; overflow-y:auto; scrollbar-width:thin; scrollbar-color:var(--relay-stroke-strong) transparent; }
.ticket-none { display:grid; place-content:center; justify-items:center; gap:6px; color:var(--relay-ink-3); font-size:13.5px; text-align:center; }
.ticket-none strong { color:var(--relay-ink); font-size:15px; }
@media (max-width:1099px) { .ticket-page.is-split { grid-template-columns:220px minmax(0,1fr); } .ticket-list { border-right:0; } }
@media (max-width:768px) {
  .ticket-list { flex:1; }
  .ticket-list__head { align-self:flex-end; min-height:28px; margin:-32px 16px 0 0; padding:0; }
  .ticket-list__head > :is(h2,small) { display:none; }
  .ticket-list__filters { padding:6px 16px 10px; }
}
</style>
