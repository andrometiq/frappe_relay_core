<script setup>
import { useLoadMore } from '../composables/useLoadMore'
import { useDebouncedSearch } from '../composables/useDebouncedSearch'
import { recordTitle } from '../services/recordTitle'
import { linkedTitle } from '../services/linkedTitle'
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Badge, Button, ErrorMessage, FeatherIcon, TextInput, toast } from '@relay/ui'
import { useMobileLayout } from '../composables/useMobileLayout'
import UserAvatar from './UserAvatar.vue'
import TicketSettings from './TicketSettings.vue'
import TicketDashboard from './tickets/TicketDashboard.vue'
import TicketPanel from './tickets/TicketPanel.vue'
import NewTicketDialog from './tickets/NewTicketDialog.vue'
import { useTicketSettings } from '../composables/useTicketSettings'
import { defaultDashboardRange, emptyTicketFilters, filterValues, isClosed, pickerOptions, readTicketRoute, statusLook, ticketRoute, ticketViewFilters, ticketViewKey, ticketViews } from '../services/ticketSettings'
import { windowLabel } from '../services/ticketDashboard'
import { coreApi } from '../services/coreApi'
import { businessTypeOptions } from '../services/ticketForm'
import { customerCell, ticketAge } from '../services/ticketPanel'
import { useRealtimeRefresh } from '../composables/useRealtimeRefresh'
import LoadingRows from './LoadingRows.vue'
import { dateTime, listTime, relativeTime } from './relativeTime'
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
const isMobile = useMobileLayout()
const mobileFiltersOpen = ref(false)
const mobileSearchOpen = ref(false)
const mobileSearchBox = ref(null)
const statusOptions = computed(() => pickerOptions(settings.value.statuses, 'All statuses'))
const ticketTypeOptions = computed(() => pickerOptions(settings.value.types, 'All ticket types'))
const ticketTypeLabel = name => settings.value.types.find(row => row.name === name)?.label || name || ''
const look = ticket => statusLook(settings.value, ticket)

// Multi-level Business Group filter options (loaded lazily when a Business Type is selected).
const groupLevels = ref([])
const groupPath = ref([])
let groupGeneration = 0

async function loadGroupLevels(doctype, path = []) {
  const req = ++groupGeneration
  if (!doctype) { groupLevels.value = []; return }
  const loaded = []
  try {
    for (let depth = 0; depth <= path.length; depth += 1) {
      const prefix = path.slice(0, depth)
      const res = await coreApi('business_groups.directory', {
        doctype,
        ...(prefix.length ? { path: JSON.stringify(prefix) } : {}),
      })
      if (req !== groupGeneration) return
      if (!res?.field || !res?.items?.length) break
      loaded.push({ field: res.field, items: res.items })
      if (!path[depth]) break
    }
    if (req === groupGeneration) groupLevels.value = loaded
  } catch {
    if (req === groupGeneration) groupLevels.value = []
  }
}

function parseGroupPath(raw) {
  if (!raw) return []
  try {
    const parsed = JSON.parse(raw)
    return Array.isArray(parsed) ? parsed.filter(v => typeof v === 'string') : []
  } catch {
    return String(raw).split('>').map(s => s.trim()).filter(Boolean)
  }
}

function pickBusinessType(business_type) {
  groupPath.value = []
  const { group, group_path, unlinked, ...rest } = filters.value
  filters.value = { ...rest, ...(business_type ? { business_type } : {}) }
  if (!business_type) delete filters.value.business_type
}

function pickGroupLevel(depth, value) {
  const next = value ? [...groupPath.value.slice(0, depth), value] : groupPath.value.slice(0, depth)
  groupPath.value = next
  const { group, group_path, ...rest } = filters.value
  if (!next.length) {
    filters.value = { ...rest }
    return
  }
  filters.value = {
    ...rest,
    group: next[0],
    ...(next.length > 1 ? { group_path: JSON.stringify(next) } : {}),
  }
}

watch(() => [filters.value.business_type, filters.value.group, filters.value.group_path], ([doctype, group, rawPath]) => {
  if (!doctype) {
    groupPath.value = []
    groupLevels.value = []
    return
  }
  const parsed = parseGroupPath(rawPath)
  const resolved = parsed.length ? parsed : (group ? [group] : [])
  if (JSON.stringify(resolved) !== JSON.stringify(groupPath.value)) groupPath.value = resolved
  loadGroupLevels(doctype, resolved)
})

function rowGroupChip(row) {
  const fields = page.value.group_fields || []
  const values = row.group_values
  if (!values || typeof values !== 'object') return ''
  const ordered = fields.length
    ? fields.map(f => values[f.fieldname]).filter(Boolean)
    : Object.values(values).filter(Boolean)
  return ordered.join(' › ')
}

function rowChannelBadge(row) {
  const raw = String(row.channel_provider || row.provider || row.channel || '').toLowerCase()
  if (!raw) return null
  if (raw.includes('whatsapp') || raw === 'wa') return { label: 'WA', title: 'WhatsApp', tone: 'wa' }
  if (raw.includes('email') || raw.includes('mail')) return { label: 'Email', title: 'Email', tone: 'email' }
  if (raw.includes('telegram') || raw === 'tg') return { label: 'TG', title: 'Telegram', tone: 'tg' }
  return null
}

// List rows with their customer column, group chip, and age; an open ticket older than two days shows its age in red.
const rows = computed(() => {
  const path = groupPath.value
  const fields = page.value.group_fields || []
  return page.value.items
    .filter(row => {
      if (path.length <= 1 || !fields.length) return true
      return path.every((val, idx) => !fields[idx] || !val || row.group_values?.[fields[idx].fieldname] === val)
    })
    .map(row => {
      const age = ticketAge(row.creation)
      return {
        ...row,
        customer: customerCell(row, typeLabel),
        groupChip: rowGroupChip(row),
        ticketTypeLabel: row.ticket_type ? ticketTypeLabel(row.ticket_type) : '',
        channelBadge: rowChannelBadge(row),
        age: age.label,
        stale: age.stale && !isClosed(settings.value, row),
      }
    })
})

const hasFilters = computed(() => Object.entries(filters.value).some(([key, value]) => ['assigned_to', 'ticket_type', 'group'].includes(key) || Boolean(value)))
// The dashboard numbers count the views and stat cards; they refresh with ticket events.
const counts = ref(null)
// The dashboard's range metrics, read for the range in the URL while the dashboard shows, and its to-do board.
const range = ref(defaultDashboardRange()), metrics = ref(null), todo = ref(null)
const sections = computed(() => ticketViews(counts.value, settings.value, me, typeOptions.value))
const queueTabs = computed(() => sections.value[0]?.items || [])
const activeView = computed(() => ticketViewKey(sections.value, filters.value))
const activeItem = computed(() => sections.value.flatMap(section => section.items).find(item => item.key === activeView.value))
const heading = computed(() => activeItem.value ? (activeItem.value.key.startsWith('type:') ? 'Open · ' + activeItem.value.label : activeItem.value.label) : 'Filtered tickets')
const stats = computed(() => {
  const totals = counts.value?.totals
  if (!totals) return []
  const oldest = counts.value.oldest_open
  return [
    { label: 'Open', value: totals.open, hint: totals.assigned + ' with an owner', filters: { state: 'Open' } },
    { label: 'Unassigned', value: totals.unassigned, hint: 'Needs an owner', filters: { state: 'Open', assigned_to: '' } },
    { label: 'Resolved today', value: totals.resolved_today, hint: 'Closed since midnight', filters: { resolved_today: 1 } },
    { label: 'Oldest open', value: oldest ? relativeTime(oldest.creation).replace(' ago', '') : '—', hint: oldest ? recordTitle(oldest, 'Ticket') : 'No open tickets', ticket: oldest },
  ]
})
// Dashboard filters that have no control of their own on the list.
const filterLabel = computed(() => {
  if (activeView.value) return ''
  const { state, reply, tags, assigned, resolved_today, assigned_to, ticket_type, exclude_assignees, unlinked, mine, business_type, group,
    created_after, created_before, resolved_after, resolved_before } = filters.value
  const overdue = created_before && !created_after
  return [resolved_today && 'Resolved today', resolved_after && 'Resolved ' + windowLabel(resolved_after, resolved_before),
    !resolved_today && !resolved_after && !overdue && state && state + ' tickets', reply && (reply === 'needed' ? 'Waiting for our answer' : 'Waiting for the customer'), overdue && 'Open since before ' + dateTime(created_before), Number(mine) && 'Assigned to me',
    business_type && 'Business type: ' + typeLabel(business_type), group !== undefined && 'Group: ' + (group || 'Not set'), assigned && 'With an owner',
    exclude_assignees && 'Other assignees', assigned_to === '' ? 'Unassigned' : assigned_to && 'Assigned to: ' + linkedTitle('User', assigned_to),
    ticket_type !== undefined && 'Type: ' + (filterValues(ticket_type).map(name => ticketTypeLabel(name) || 'No type').join(', ') || 'No type'), tags && 'Tags: ' + filterValues(tags).join(', '), unlinked && 'Not linked to a business record',
    created_after && 'Created ' + windowLabel(created_after, created_before)].filter(Boolean).join(' · ')
})
const activeMobileFilterCount = computed(() => {
  let count = 0
  if (filters.value.business_type) count += 1
  if (groupPath.value.length || filters.value.group !== undefined) count += 1
  if (filters.value.ticket_status) count += 1
  if (filters.value.ticket_type !== undefined && filters.value.ticket_type !== '') count += 1
  return count
})
const mobileExtraFilterLabel = computed(() => {
  if (!isMobile.value) return ''
  const parts = []
  if (filters.value.ticket_status) {
    parts.push('Status: ' + (settings.value.statuses.find(r => r.name === filters.value.ticket_status)?.label || filters.value.ticket_status))
  }
  if (filters.value.query) parts.push(`Search: “${filters.value.query}”`)
  return parts.join(' · ')
})
const activeFilterBanner = computed(() => {
  if (filterLabel.value && mobileExtraFilterLabel.value) return `${filterLabel.value} · ${mobileExtraFilterLabel.value}`
  return filterLabel.value || mobileExtraFilterLabel.value
})
function pickTicketType(ticket_type) {
  const { ticket_type: _prev, ...rest } = filters.value
  filters.value = ticket_type ? { ...rest, ticket_type } : rest
}
function toggleMobileSearch() {
  mobileSearchOpen.value = !mobileSearchOpen.value
  if (mobileSearchOpen.value) {
    nextTick(() => mobileSearchBox.value?.querySelector('input')?.focus())
  }
}
const resetFilters = () => { groupPath.value = []; mobileSearchOpen.value = false; filters.value = emptyTicketFilters() }
watch([selected, view], () => { mobileFiltersOpen.value = false })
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
    if (request === detailGeneration && selected.value?.name === name) {
      const listMatch = page.value.items.find(row => row.name === name)
      selected.value = listMatch?.group_values ? { ...ticket, group_values: listMatch.group_values } : ticket
    }
  } catch (e) {
    if (request === detailGeneration) { close(); error.value = e.message }
  } finally { if (request === detailGeneration) detailBusy.value = false }
}
async function load(cursor = {}) {
  const request = ++generation; listBusy.value = true; error.value = ''
  try {
    const { group_path, ...apiFilters } = filters.value
    const [result] = await Promise.all([
      coreApi('tickets.directory', { ...apiFilters, ...cursor }),
      selected.value ? detail(selected.value.name) : Promise.resolve(),
    ])
    if (request === generation) page.value = { ...result, items: cursor.after ? [...page.value.items, ...result.items] : result.items }
  } catch (e) { if (request === generation) error.value = e.message }
  finally { if (request === generation) listBusy.value = false }
}
const setFilter = values => { filters.value = { ...filters.value, ...values } }
function pickStatus(ticket_status) {
  const { state, resolved_today, ...rest } = filters.value
  filters.value = { ...rest, ticket_status }
}
function pickView(item) {
  view.value = 'tickets'
  filters.value = ticketViewFilters(item, filters.value)
}
function openStat(stat) {
  if (stat.ticket) select(stat.ticket)
  else if (stat.filters) { view.value = 'tickets'; filters.value = { ...emptyTicketFilters(), ...stat.filters } }
}
function dismiss() { ++detailGeneration; selected.value = null; detailBusy.value = false; saveError.value = '' }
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
  assign: values => values.user ? 'Assigned to ' + linkedTitle('User', values.user) : 'Owner removed',
}
async function update(method, values = {}) {
  const name = selected.value.name
  saving.value = true; saveError.value = ''
  try {
    await coreApi('tickets.' + method, { name, ...values }, true)
    if (selected.value?.name === name) await load()
    toast(updated[method](values))
  } catch (e) {
    if (selected.value?.name === name) saveError.value = e.message
    else error.value = e.message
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
useRealtimeRefresh(['Relay Ticket'], ['tickets'], refreshView)
const ticketSentinel = useLoadMore({ loading: busy, hasMore: () => page.value.next, error, load: () => load(page.value.next) })
</script>

<template>
  <section class="tickets-shell" :class="{ 'has-detail': Boolean(selected), 'is-settings': view === 'settings' }" aria-label="Tickets workspace">
    <!-- Compact Workspace Header -->
    <header class="tickets-header">
      <div class="tickets-header__left">
        <h1 class="tickets-header__title">Tickets</h1>
        <div class="tickets-subtabs" role="tablist" aria-label="Tickets view">
          <button type="button" role="tab" class="tickets-subtab hit-zone" :class="{ active: view === 'tickets' }" :aria-selected="view === 'tickets'" @click="view = 'tickets'">
            Queue
          </button>
          <button type="button" role="tab" class="tickets-subtab hit-zone" :class="{ active: view === 'dashboard' }" :aria-selected="view === 'dashboard'" @click="view = 'dashboard'">
            Dashboard
          </button>
        </div>
      </div>

      <div class="tickets-header__right">
        <template v-if="view === 'tickets'">
          <select v-if="typeOptions.length" class="tickets-select tickets-desktop-filter" aria-label="Business type" :value="filters.business_type || ''" @change="pickBusinessType($event.target.value)">
            <option value="">All business types</option>
            <option v-for="opt in typeOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
          </select>

          <select v-for="(lvl, depth) in groupLevels" :key="lvl.field + '-' + depth" class="tickets-select tickets-desktop-filter"
            :aria-label="'Filter by ' + lvl.field" :value="groupPath[depth] || ''"
            @change="pickGroupLevel(depth, $event.target.value)">
            <option value="">All {{ lvl.field.replaceAll('_', ' ') }}</option>
            <option v-for="item in lvl.items" :key="item.value" :value="item.value">
              {{ item.label || item.value || 'Not set' }}
            </option>
          </select>

          <div class="tickets-search tickets-desktop-filter">
            <TextInput v-model="filters.query" type="search" placeholder="Search tickets…" aria-label="Search tickets" maxlength="80">
              <template #prefix><FeatherIcon name="search" :size="14" /></template>
            </TextInput>
          </div>

          <button type="button" class="tickets-mobile-icon-btn hit-zone" :class="{ active: mobileSearchOpen || Boolean(filters.query) }"
            :aria-pressed="mobileSearchOpen || Boolean(filters.query)" aria-label="Search tickets" title="Search tickets" @click="toggleMobileSearch">
            <FeatherIcon name="search" :size="16" />
          </button>

          <button type="button" class="tickets-mobile-icon-btn hit-zone" :class="{ active: activeMobileFilterCount > 0 }"
            :aria-expanded="mobileFiltersOpen" aria-label="Filter tickets" title="Filter tickets" @click="mobileFiltersOpen = true">
            <FeatherIcon name="filter" :size="16" />
            <span v-if="activeMobileFilterCount" class="tickets-filter-badge" aria-hidden="true">{{ activeMobileFilterCount }}</span>
          </button>
        </template>

        <Button v-if="settings.can_manage" class="tickets-settings-btn hit-zone" :variant="view === 'settings' ? 'solid' : 'outline'" icon="settings"
          aria-label="Ticket settings" title="Ticket statuses and types"
          @click="view = view === 'settings' ? 'tickets' : 'settings'" />
        <Button v-if="typeOptions.length" class="tickets-new-btn hit-zone" variant="solid" icon-left="plus" :label="isMobile ? 'New' : 'New Ticket'" @click="creating = true" />
      </div>
    </header>

    <!-- Collapsible Mobile Search Bar (shown only when toggled) -->
    <div v-if="isMobile && view === 'tickets' && mobileSearchOpen && !selected" ref="mobileSearchBox" class="tickets-mobile-search">
      <TextInput v-model="filters.query" type="search" placeholder="Search tickets…" aria-label="Search tickets" maxlength="80">
        <template #prefix><FeatherIcon name="search" :size="14" /></template>
      </TextInput>
      <button type="button" class="tickets-mobile-search__close hit-zone" aria-label="Close search" @click="mobileSearchOpen = false">
        <FeatherIcon name="x" :size="15" />
      </button>
    </div>

    <!-- Ticket Settings Subview -->
    <div v-if="view === 'settings' && settings.can_manage" class="tickets-subview">
      <div class="tickets-subview__bar">
        <Button class="tickets-subview__back hit-zone" variant="ghost" icon-left="chevron-left" label="Back to queue" @click="view = 'tickets'" />
        <h2>Ticket statuses &amp; types</h2>
      </div>
      <div class="tickets-settings-scroll"><TicketSettings /></div>
    </div>

    <!-- Ticket Dashboard Subview -->
    <div v-else-if="view === 'dashboard'" class="tickets-dashboard-body" :class="{ 'has-detail': selected }">
      <div class="tickets-dashboard-scroll">
        <ErrorMessage :message="error" />
        <TicketDashboard v-model:range="range" :settings="settings" :counts="counts" :metrics="metrics" :todo="todo" @open="select" />
      </div>
      <TicketPanel v-if="selected" :embedded="isMobile" :ticket="selected" :settings="settings" :group-fields="page.group_fields || []" :error="saveError" :busy="busy" :ai-enabled="aiEnabled" @update="update" @close="close" @refresh="detail(selected.name)" />
    </div>

    <!-- Calm Linear/Intercom-Style Split-View Queue -->
    <div v-else class="tickets-split" :class="selected ? 'mobile-ticket-detail' : 'mobile-ticket-list'">
      <!-- Left Scannable Ticket List Column -->
      <aside class="tickets-list-col" aria-label="Ticket queue">
        <div class="tickets-filter-bar" role="tablist" aria-label="Ticket queue filters">
          <button v-for="tab in queueTabs" :key="tab.key" type="button" role="tab"
            class="tickets-pill hit-zone" :class="{ active: activeView === tab.key }" :aria-selected="activeView === tab.key"
            @click="pickView(tab)">
            <span>{{ tab.key === 'all' ? 'All' : tab.key === 'mine' ? 'Mine' : tab.key === 'mentions' ? 'Mentions' : tab.label }}</span>
            <span v-if="tab.count != null" class="tickets-pill__count">{{ tab.count }}</span>
          </button>
        </div>

        <div class="tickets-list-controls">
          <select class="tickets-select tickets-select--compact" aria-label="Filter by status" :value="filters.ticket_status" @change="pickStatus($event.target.value)">
            <option v-for="option in statusOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
          </select>
          <span v-if="rows.length" class="tickets-list-count">{{ rows.length }} shown</span>
        </div>

        <div v-if="activeFilterBanner" class="tickets-active-filter">
          <span class="tickets-active-filter__text" :title="activeFilterBanner">{{ activeFilterBanner }}</span>
          <button type="button" class="tickets-active-filter__clear hit-zone" @click="resetFilters">Clear</button>
        </div>

        <div v-if="error" class="tickets-list-feedback"><ErrorMessage :message="error" /></div>

        <div class="tickets-list-scroll">
          <LoadingRows v-if="listBusy && !rows.length" label="Loading tickets…" />

          <button v-for="row in rows" :key="row.name" type="button" class="ticket-row"
            :class="{ active: selected?.name === row.name }" :aria-current="selected?.name === row.name ? 'true' : undefined"
            @click="select(row)">
            <div class="ticket-row__top">
              <span class="ticket-row__id">{{ row.name }}</span>
              <span class="ticket-row__top-right">
                <Badge :label="look(row).label" :theme="look(row).theme" />
                <span class="ticket-row__age" :class="{ 'is-stale': row.stale }" :title="dateTime(row.creation)">{{ row.age }}</span>
              </span>
            </div>

            <div class="ticket-row__subject" :title="recordTitle(row, 'Ticket')">{{ recordTitle(row, 'Ticket') }}</div>

            <div class="ticket-row__record">
              <span class="ticket-row__customer" :title="row.customer.name || 'Unlinked'">{{ row.customer.name || 'No linked contact' }}</span>
              <span v-if="row.groupChip" class="ticket-row__group" :title="row.groupChip">{{ row.groupChip }}</span>
            </div>

            <div class="ticket-row__bottom">
              <span v-if="row.channelBadge" class="ticket-row__ch" :class="'is-' + row.channelBadge.tone" :title="row.channelBadge.title">{{ row.channelBadge.label }}</span>
              <span v-if="row.ticketTypeLabel" class="ticket-row__type" :title="row.ticketTypeLabel">{{ row.ticketTypeLabel }}</span>
              <span class="ticket-row__owner" :class="{ 'is-unassigned': !row.assigned_to }">
                <UserAvatar v-if="row.assigned_to" :user="row.assigned_to" :label="linkedTitle('User', row.assigned_to)" size="sm" />
                <span>{{ linkedTitle('User', row.assigned_to, 'Unassigned') }}</span>
              </span>
              <span class="ticket-row__updated" :title="dateTime(row.modified || row.creation)">{{ listTime(row.modified || row.creation) }}</span>
            </div>
          </button>

          <div v-if="!listBusy && !error && !rows.length" class="tickets-empty-list">
            <FeatherIcon name="inbox" :size="24" />
            <strong>No tickets match</strong>
            <p>{{ hasFilters ? 'Try switching tabs or clearing your active filters.' : 'Tickets will appear here as soon as they are created.' }}</p>
            <Button v-if="hasFilters" label="Reset filters" variant="outline" size="xs" @click="resetFilters" />
          </div>

          <div v-if="page.next" ref="ticketSentinel" class="h-px" aria-hidden="true" />
        </div>
      </aside>

      <!-- Right Split Detail Pane -->
      <main class="tickets-detail-col" aria-label="Ticket details">
        <TicketPanel v-if="selected" embedded :ticket="selected" :settings="settings" :group-fields="page.group_fields || []"
          :error="saveError" :busy="busy" :ai-enabled="aiEnabled"
          @update="update" @close="close" @refresh="detail(selected.name)" />

        <div v-else class="tickets-detail-empty">
          <div class="tickets-detail-empty__icon"><FeatherIcon name="ticket" :size="24" /></div>
          <h3>Select a ticket</h3>
          <p>Inspect conversation evidence, AI handoff status, linked records, and reply directly on the customer's channel.</p>
          <div class="tickets-detail-empty__actions">
            <Button v-if="rows.length" variant="solid" label="Open latest ticket" @click="select(rows[0])" />
            <Button v-if="typeOptions.length" variant="outline" icon-left="plus" label="New Ticket" @click="creating = true" />
          </div>
        </div>
      </main>
    </div>

    <NewTicketDialog v-model="creating" :business-types="typeOptions" @created="created" />

    <!-- Mobile Filters Bottom Sheet -->
    <Teleport to=".v1-shell" defer>
      <Transition name="relay-fade">
        <button v-if="mobileFiltersOpen && isMobile" type="button" class="mobile-sheet-backdrop" aria-label="Close ticket filters" @click="mobileFiltersOpen = false" />
      </Transition>
      <Transition name="relay-sheet">
        <div v-if="mobileFiltersOpen && isMobile" class="mobile-sheet tickets-filter-sheet" role="dialog" aria-modal="true" aria-label="Filter tickets" @keydown.esc="mobileFiltersOpen = false">
          <span class="mobile-sheet-handle" aria-hidden="true" />
          <div class="tickets-sheet__head">
            <h3>Filter tickets</h3>
            <button v-if="hasFilters" type="button" class="tickets-sheet__clear hit-zone" @click="resetFilters">Clear all</button>
          </div>

          <div class="tickets-sheet__fields">
            <div class="tickets-sheet__field">
              <label for="mobile-tkt-search">Search</label>
              <TextInput id="mobile-tkt-search" v-model="filters.query" type="search" placeholder="Search tickets…" maxlength="80">
                <template #prefix><FeatherIcon name="search" :size="14" /></template>
              </TextInput>
            </div>

            <div class="tickets-sheet__field">
              <label for="mobile-tkt-status">Status</label>
              <select id="mobile-tkt-status" class="tickets-select tickets-sheet__select" :value="filters.ticket_status" @change="pickStatus($event.target.value)">
                <option v-for="option in statusOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
              </select>
            </div>

            <div v-if="settings.types.length" class="tickets-sheet__field">
              <label for="mobile-tkt-type">Ticket type</label>
              <select id="mobile-tkt-type" class="tickets-select tickets-sheet__select" :value="filters.ticket_type || ''" @change="pickTicketType($event.target.value)">
                <option v-for="option in ticketTypeOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
              </select>
            </div>

            <div v-if="typeOptions.length" class="tickets-sheet__field">
              <label for="mobile-tkt-biz">Business type</label>
              <select id="mobile-tkt-biz" class="tickets-select tickets-sheet__select" :value="filters.business_type || ''" @change="pickBusinessType($event.target.value)">
                <option value="">All business types</option>
                <option v-for="opt in typeOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
              </select>
            </div>

            <div v-for="(lvl, depth) in groupLevels" :key="'mob-' + lvl.field + '-' + depth" class="tickets-sheet__field">
              <label :for="'mobile-tkt-grp-' + depth">{{ lvl.field.replaceAll('_', ' ') }}</label>
              <select :id="'mobile-tkt-grp-' + depth" class="tickets-select tickets-sheet__select" :value="groupPath[depth] || ''"
                @change="pickGroupLevel(depth, $event.target.value)">
                <option value="">All {{ lvl.field.replaceAll('_', ' ') }}</option>
                <option v-for="item in lvl.items" :key="item.value" :value="item.value">
                  {{ item.label || item.value || 'Not set' }}
                </option>
              </select>
            </div>
          </div>

          <div class="tickets-sheet__foot">
            <span class="tickets-sheet__count">{{ rows.length }} shown</span>
            <Button variant="solid" label="Done" @click="mobileFiltersOpen = false" />
          </div>
        </div>
      </Transition>
    </Teleport>
  </section>
</template>

<style scoped>
.tickets-shell { display:flex; flex-direction:column; flex:1 1 0%; min-width:0; min-height:0; height:100%; overflow:hidden; background:var(--relay-layer); color:var(--relay-ink); }

.tickets-header { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:10px 14px; min-height:54px; padding:8px 18px; border-bottom:1px solid var(--relay-stroke); background:var(--relay-layer); flex-shrink:0; }
.tickets-header__left { display:flex; align-items:center; gap:12px; min-width:0; }
.tickets-header__title { font-size:16px; font-weight:700; color:var(--relay-ink); letter-spacing:-0.01em; }
.tickets-header__right { display:flex; align-items:center; flex-wrap:wrap; gap:8px; margin-left:auto; min-width:0; }

.tickets-subtabs { display:inline-flex; align-items:center; gap:2px; padding:3px; border-radius:8px; background:var(--surface-gray-2); }
.tickets-subtab { height:26px; padding:0 11px; border-radius:6px; font-size:12.5px; font-weight:500; color:var(--relay-ink-3); white-space:nowrap; transition:background-color .12s ease, color .12s ease; }
.tickets-subtab:hover { color:var(--relay-ink); }
.tickets-subtab.active { background:var(--relay-layer); color:var(--relay-ink); font-weight:600; box-shadow:0 1px 2px rgba(0,0,0,.06); }

.tickets-select { height:32px; max-width:190px; padding:0 26px 0 9px; border:1px solid var(--relay-stroke); border-radius:7px; background-color:var(--relay-layer); color:var(--relay-ink); font-size:12.5px; cursor:pointer; appearance:none; -webkit-appearance:none; background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='13' height='13' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E"); background-repeat:no-repeat; background-position:right 8px center; background-size:13px 13px; }
.tickets-select:focus-visible { outline:2px solid var(--relay-accent); outline-offset:1px; }
.tickets-select--compact { height:28px; font-size:12px; flex:1; max-width:none; }
.tickets-search { width:210px; max-width:100%; }
.tickets-search :deep(.relay-input-shell) { min-height:32px; background:var(--relay-panel); }
.tickets-search :deep(.relay-input) { min-height:30px; font-size:12.5px; }

.tickets-subview { display:flex; flex-direction:column; flex:1 1 0%; min-height:0; overflow:hidden; }
.tickets-subview__bar { display:flex; align-items:center; gap:10px; padding:10px 18px; border-bottom:1px solid var(--relay-stroke); background:var(--relay-panel); }
.tickets-subview__bar h2 { font-size:14px; font-weight:600; color:var(--relay-ink); }
.tickets-settings-scroll { flex:1 1 0%; overflow-y:auto; padding:18px; }

.tickets-dashboard-body { display:flex; flex:1 1 0%; min-height:0; overflow:hidden; }
.tickets-dashboard-scroll { flex:1 1 0%; min-width:0; overflow-y:auto; padding:16px 20px; display:flex; flex-direction:column; gap:12px; }
.tickets-dashboard-body.has-detail > :deep(.side-panel) { width:440px; flex-shrink:0; }

/* Split View */
.tickets-split { display:flex; flex:1 1 0%; min-height:0; overflow:hidden; }
.tickets-list-col { width:360px; flex-shrink:0; display:flex; flex-direction:column; min-height:0; border-right:1px solid var(--relay-stroke); background:var(--relay-panel); overflow:hidden; }
.tickets-filter-bar { display:flex; align-items:center; flex-wrap:wrap; gap:5px; padding:9px 10px; border-bottom:1px solid var(--relay-stroke); flex-shrink:0; }
.tickets-pill { display:inline-flex; align-items:center; gap:4px; height:26px; padding:0 8px; border-radius:7px; border:1px solid var(--relay-stroke); background:var(--relay-layer); color:var(--relay-ink-2); font-size:11.5px; font-weight:500; white-space:nowrap; flex-shrink:0; transition:background-color .12s ease, border-color .12s ease, color .12s ease; }
.tickets-pill:hover { background:var(--relay-hover); color:var(--relay-ink); }
.tickets-pill.active { background:var(--relay-accent); border-color:var(--relay-accent); color:var(--relay-accent-ink); }
.tickets-pill__count { font-size:10.5px; opacity:.8; font-variant-numeric:tabular-nums; }

.tickets-list-controls { display:flex; align-items:center; gap:8px; padding:7px 10px; border-bottom:1px solid var(--relay-stroke); background:var(--relay-layer); flex-shrink:0; }
.tickets-list-count { font-size:11.5px; color:var(--relay-ink-soft); white-space:nowrap; font-variant-numeric:tabular-nums; }

.tickets-active-filter { display:flex; align-items:center; justify-content:space-between; gap:8px; padding:6px 10px; border-bottom:1px solid var(--outline-blue-1); background:var(--surface-blue-1); color:var(--relay-accent-text); font-size:11.5px; flex-shrink:0; }
.tickets-active-filter__text { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.tickets-active-filter__clear { font-weight:600; color:var(--relay-accent-text); white-space:nowrap; flex-shrink:0; }
.tickets-active-filter__clear:hover { text-decoration:underline; }

.tickets-list-feedback { padding:8px 10px; }
.tickets-list-scroll { flex:1 1 0%; min-height:0; overflow-y:auto; }

.ticket-row { display:flex; flex-direction:column; gap:5px; width:100%; padding:11px 13px; border-bottom:1px solid var(--relay-stroke); text-align:left; background:transparent; transition:background-color .12s ease; }
.ticket-row:hover { background:var(--relay-hover); }
.ticket-row.active { background:var(--relay-accent-soft); box-shadow:inset 3px 0 0 var(--relay-accent); }
.ticket-row__top { display:flex; align-items:center; justify-content:space-between; gap:8px; }
.ticket-row__id { font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; font-size:11.5px; font-weight:600; color:var(--relay-ink-soft); }
.ticket-row__top-right { display:inline-flex; align-items:center; gap:6px; flex-shrink:0; }
.ticket-row__age { font-size:11px; color:var(--relay-ink-soft); font-variant-numeric:tabular-nums; white-space:nowrap; }
.ticket-row__age.is-stale { color:var(--relay-red); font-weight:600; }

.ticket-row__subject { font-size:13px; font-weight:600; color:var(--relay-ink); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.tickets-mobile-icon-btn { display:none; position:relative; align-items:center; justify-content:center; width:32px; height:32px; border:1px solid var(--relay-stroke); border-radius:7px; background:var(--relay-layer); color:var(--relay-ink-2); flex-shrink:0; }
.tickets-mobile-icon-btn.active { border-color:var(--relay-accent); background:var(--relay-accent-soft); color:var(--relay-accent-text); }
.tickets-filter-badge { position:absolute; top:-4px; right:-4px; min-width:15px; height:15px; padding:0 4px; border-radius:999px; background:var(--relay-accent); color:var(--relay-accent-ink); font-size:10px; font-weight:700; line-height:15px; text-align:center; pointer-events:none; }
.tickets-mobile-search { display:flex; align-items:center; gap:6px; padding:6px 12px; border-bottom:1px solid var(--relay-stroke); background:var(--relay-panel); flex-shrink:0; }
.tickets-mobile-search > :first-child { flex:1; min-width:0; }
.tickets-mobile-search :deep(.relay-input-shell) { min-height:34px; height:34px; background:var(--relay-layer); }
.tickets-mobile-search :deep(.relay-input) { min-height:32px; font-size:13px; }
.tickets-mobile-search__close { display:inline-flex; align-items:center; justify-content:center; width:30px; height:30px; border-radius:6px; color:var(--relay-ink-3); flex-shrink:0; }

.ticket-row__record { display:flex; align-items:center; justify-content:space-between; gap:8px; min-width:0; }
.ticket-row__customer { font-size:12px; color:var(--relay-ink-2); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; min-width:0; }
.ticket-row__group { display:inline-block; max-width:165px; padding:2px 7px; border-radius:999px; background:var(--surface-gray-2); color:var(--relay-ink-3); font-size:10.5px; font-weight:500; line-height:1.3; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; flex-shrink:0; }

.ticket-row__bottom { display:flex; align-items:center; gap:6px; min-width:0; margin-top:1px; }
.ticket-row__ch { display:inline-flex; align-items:center; height:18px; padding:0 6px; border-radius:999px; font-size:10px; font-weight:700; white-space:nowrap; flex-shrink:0; }
.ticket-row__ch.is-wa { background:var(--surface-green-1); color:var(--relay-whatsapp); }
.ticket-row__ch.is-email { background:var(--surface-blue-1); color:var(--relay-accent-text); }
.ticket-row__ch.is-tg { background:color-mix(in srgb, var(--relay-telegram) 14%, transparent); color:var(--relay-telegram); }
.ticket-row__type { display:inline-block; max-width:140px; font-size:11px; line-height:1.35; color:var(--relay-ink-3); padding:1px 6px; border-radius:4px; background:var(--surface-gray-2); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; flex-shrink:0; }
.ticket-row__owner { display:inline-flex; align-items:center; gap:5px; font-size:11.5px; color:var(--relay-ink-3); min-width:0; overflow:visible; }
.ticket-row__owner > span { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; min-width:0; }
.ticket-row__owner :deep(.relay-avatar) { width:18px; height:18px; font-size:9px; flex-shrink:0; }
.ticket-row__owner :deep(.relay-avatar[data-status]::after) { width:6px; height:6px; min-width:6px; min-height:6px; right:-1px; bottom:-1px; border-width:1.5px; }
.ticket-row__owner.is-unassigned { color:var(--relay-ink-soft); }
.ticket-row__updated { margin-left:auto; font-size:11px; color:var(--relay-ink-soft); white-space:nowrap; flex-shrink:0; }

.tickets-empty-list { display:flex; flex-direction:column; align-items:center; text-align:center; gap:8px; padding:42px 20px; color:var(--relay-ink-soft); }
.tickets-empty-list strong { font-size:13.5px; color:var(--relay-ink); }
.tickets-empty-list p { font-size:12.5px; max-width:240px; }

.tickets-detail-col { flex:1 1 0%; min-width:0; min-height:0; display:flex; flex-direction:column; background:var(--relay-layer); overflow:hidden; }
.tickets-detail-empty { flex:1 1 0%; display:flex; flex-direction:column; align-items:center; justify-content:center; text-align:center; gap:10px; padding:32px 24px; color:var(--relay-ink-soft); }
.tickets-detail-empty__icon { display:grid; place-items:center; width:48px; height:48px; border-radius:12px; border:1px solid var(--relay-stroke); background:var(--relay-panel); color:var(--relay-ink-3); }
.tickets-detail-empty h3 { font-size:15px; font-weight:600; color:var(--relay-ink); }
.tickets-detail-empty p { font-size:13px; max-width:340px; line-height:1.5; }
.tickets-detail-empty__actions { display:flex; flex-wrap:wrap; gap:8px; margin-top:4px; }

@media (max-width: 1024px) {
  .tickets-list-col { width:310px; }
}
@media (max-width: 820px) {
  .tickets-shell.has-detail > .tickets-header,
  .tickets-shell.is-settings > .tickets-header { display:none; }
  .tickets-header { flex-wrap:nowrap; gap:6px; min-height:46px; padding:6px 12px; }
  .tickets-header__left { gap:6px; flex-shrink:0; }
  .tickets-header__title { display:none; }
  .tickets-subtabs { padding:2px; }
  .tickets-subtab { height:28px; padding:0 10px; font-size:12.5px; }
  .tickets-header__right { flex-wrap:nowrap; gap:5px; }
  .tickets-desktop-filter { display:none !important; }
  .tickets-mobile-icon-btn { display:inline-flex; }
  .tickets-settings-btn { width:32px; height:32px; padding:0; }
  .tickets-new-btn { height:32px; padding:0 10px; font-size:12.5px; }
  .tickets-filter-bar { flex-wrap:nowrap; overflow-x:auto; scrollbar-width:none; padding:6px 12px; gap:6px; -webkit-overflow-scrolling:touch; }
  .tickets-filter-bar::-webkit-scrollbar { display:none; }
  .tickets-pill { height:30px; padding:0 10px; font-size:12px; white-space:nowrap; flex-shrink:0; }
  .tickets-list-controls { display:none; }
  .tickets-active-filter { min-height:34px; padding:5px 12px; font-size:12px; }
  .tickets-active-filter__clear { height:24px; padding:0 4px; font-size:12px; }
  .tickets-list-col { width:100%; border-right:0; }
  .tickets-split.mobile-ticket-list .tickets-detail-col { display:none; }
  .tickets-split.mobile-ticket-detail .tickets-list-col { display:none; }
  .tickets-dashboard-scroll { padding:12px; }
  .tickets-dashboard-body.has-detail > .tickets-dashboard-scroll { display:none; }
  .tickets-dashboard-body.has-detail > :deep(.side-panel),
  .tickets-dashboard-body.has-detail > :deep(.ticket-detail) { width:100%; flex:1 1 0%; }
  .tickets-subview__bar { padding:8px 12px; gap:8px; }
  .tickets-subview__back { height:32px; padding:0 8px; }
  .tickets-settings-scroll { padding:12px; }
}
</style>

<style>
.tickets-filter-sheet { gap:12px; padding:8px 16px calc(14px + env(safe-area-inset-bottom)); }
.tickets-filter-sheet .mobile-sheet-handle { flex:none; }
.tickets-sheet__head { display:flex; align-items:center; justify-content:space-between; gap:8px; }
.tickets-sheet__head h3 { margin:0; font-size:15px; font-weight:600; color:var(--relay-ink); }
.tickets-sheet__clear { height:26px; padding:0 6px; color:var(--relay-accent-text); font-size:12.5px; font-weight:600; }
.tickets-sheet__fields { display:flex; flex-direction:column; gap:10px; }
.tickets-sheet__field { display:flex; flex-direction:column; gap:4px; }
.tickets-sheet__field > label { font-size:11.5px; font-weight:600; color:var(--relay-ink-soft); text-transform:capitalize; }
.tickets-sheet__select { width:100%; max-width:none; height:40px; padding:0 28px 0 10px; border:1px solid var(--relay-stroke); border-radius:8px; background-color:var(--relay-layer); color:var(--relay-ink); font-size:13.5px; appearance:none; -webkit-appearance:none; background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='13' height='13' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E"); background-repeat:no-repeat; background-position:right 10px center; background-size:13px 13px; }
.tickets-sheet__foot { display:flex; align-items:center; justify-content:space-between; gap:12px; padding-top:8px; border-top:1px solid var(--relay-stroke); }
.tickets-sheet__count { font-size:12.5px; color:var(--relay-ink-soft); font-variant-numeric:tabular-nums; }
</style>
