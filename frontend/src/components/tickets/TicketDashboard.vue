<script setup>
import { computed } from 'vue'
import { Users } from '@lucide/vue'
import { Badge } from '@relay/ui'
import UserAvatar from '../UserAvatar.vue'
import LoadingRows from '../LoadingRows.vue'
import DashboardTodo from './dashboard/DashboardTodo.vue'
import DashboardPeople from './dashboard/DashboardPeople.vue'
import DashboardGroups from './dashboard/DashboardGroups.vue'
import DashboardMessages from './dashboard/DashboardMessages.vue'
import { linkedTitle } from '../../services/linkedTitle'
import { recordTitle } from '../../services/recordTitle'
import { assigneeChartRows, chartRows, statusLook, ticketFilterRoute } from '../../services/ticketSettings'
import { RANGE_OPTIONS, duration, rangeFilters } from '../../services/ticketDashboard'
import { relativeTime } from '../relativeTime'

// tickets.dashboard gives the sidebar counts, the open-work cards and charts; ticket_dashboard.todo gives the to-do board and
// ticket_dashboard.metrics the range sections.
const props = defineProps({ settings: Object, counts: Object, metrics: Object, todo: Object })
const range = defineModel('range', { type: Object, required: true })
const emit = defineEmits(['open'])
const counts = computed(() => props.counts)
const person = user => user ? linkedTitle('User', user, user) : 'Unassigned'
const typeLabel = type => props.settings.types.find(row => row.name === type)?.label || type || 'No type'
// The server's date bounds a custom range; the browser's stands in until the first figures arrive.
const today = computed(() => props.metrics?.range.today || new Date().toLocaleDateString('en-CA'))
const kpis = computed(() => {
  const totals = counts.value.totals
  return [
    { label: 'Open', value: totals.open, filters: { state: 'Open' } },
    { label: 'Assigned', hint: 'Open tickets with an owner', value: totals.assigned, filters: { state: 'Open', assigned: 1 } },
    { label: 'Unassigned', value: totals.unassigned, filters: { state: 'Open', assigned_to: '' } },
    { label: 'Resolved today', value: totals.resolved_today, filters: { resolved_today: 1 } },
  ]
})
// Figures of the chosen range: created and resolved tickets, and how fast owners answer and resolve.
const rangeKpis = computed(() => {
  if (!props.metrics) return []
  const { totals } = props.metrics
  const windows = rangeFilters(props.metrics.range)
  return [
    { label: 'Created', value: totals.created, filters: windows.created },
    { label: 'Resolved', value: totals.resolved, filters: windows.resolved },
    // Tickets whose current assignment began in the range; no ticket list has that filter, so it opens none.
    { label: 'Avg first response', value: duration(totals.first_response_avg), hint: totals.first_response_waiting + ' waiting for a first reply' },
    { label: 'Avg resolution', value: duration(totals.resolution_avg), hint: 'From creation to closed', filters: windows.resolved },
  ]
})
const oldest = computed(() => counts.value.oldest_open)
const assignees = computed(() => assigneeChartRows(counts.value.assignees, person))
const statuses = computed(() => {
  const order = props.settings.statuses.map(row => row.name)
  const rows = [...counts.value.statuses].sort((a, b) => order.indexOf(a.ticket_status) - order.indexOf(b.ticket_status))
  return chartRows(rows, 'ticket_status', status => statusLook(props.settings, { ticket_status: status }).label)
    .map(row => ({ ...row, theme: statusLook(props.settings, { ticket_status: row.key }).theme, filters: { ticket_status: row.key } }))
})
const ticketTypes = computed(() => chartRows(counts.value.ticket_types || [], 'ticket_type', typeLabel)
  .map(row => ({ ...row, filters: { state: 'Open', ticket_type: row.key } })))
const businessTypes = computed(() => chartRows(counts.value.business_types, 'business_doctype', type => type || 'Not linked')
  .map(row => ({ ...row, filters: row.key ? { state: 'Open', business_type: row.key } : { state: 'Open', unlinked: 1 } })))
const panels = computed(() => [
  { key: 'assignees', title: 'Open tickets by assignee', rows: assignees.value, avatars: true },
  { key: 'statuses', title: 'Tickets by status', rows: statuses.value },
  { key: 'types', title: 'Open tickets by ticket type', rows: ticketTypes.value },
  { key: 'business', title: 'Open tickets by business type', rows: businessTypes.value },
])
const pickPeriod = period => { range.value = period === 'custom' ? { period, start: range.value.start || today.value, end: range.value.end || today.value } : { period, start: '', end: '' } }
const pickDate = (key, value) => { range.value = { ...range.value, [key]: value } }
</script>

<template>
  <div class="ticket-dashboard">
    <LoadingRows v-if="!counts" label="Loading dashboard…" />
    <template v-if="counts">
      <LoadingRows v-if="!todo" class="ticket-todo-loading" :count="2" label="Loading to-do board…" />
      <DashboardTodo v-else class="ticket-panel--todo" :todo="todo" @open="ticket => emit('open', ticket)" />
      <div class="ticket-range" role="group" aria-label="Date range">
        <button v-for="[value, label] in RANGE_OPTIONS" :key="value" type="button" class="ticket-range__option hit-zone" :aria-pressed="range.period === value" @click="pickPeriod(value)">{{ label }}</button>
        <template v-if="range.period === 'custom'">
          <input class="ticket-range__date" type="date" aria-label="From" :max="range.end || today" :value="range.start" @change="pickDate('start', $event.target.value)">
          <input class="ticket-range__date" type="date" aria-label="To" :min="range.start" :max="today" :value="range.end" @change="pickDate('end', $event.target.value)">
        </template>
      </div>
      <div class="ticket-kpis">
        <a v-for="kpi in kpis" :key="kpi.label" class="ticket-kpi" :href="ticketFilterRoute(kpi.filters)" :title="kpi.hint" :aria-label="`${kpi.label}: ${kpi.value}. Show these tickets`">
          <span>{{ kpi.label }}</span><strong>{{ kpi.value }}</strong>
        </a>
        <button v-if="oldest" type="button" class="ticket-kpi" :title="recordTitle(oldest, 'Ticket')" :aria-label="`Oldest open ticket, opened ${relativeTime(oldest.creation)}. Open it`" @click="emit('open', oldest)">
          <span>Oldest open</span><strong>{{ relativeTime(oldest.creation).replace(' ago', '') }}</strong>
        </button>
        <div v-else class="ticket-kpi"><span>Oldest open</span><strong>—</strong></div>
      </div>
      <LoadingRows v-if="!metrics" class="ticket-range-loading" :count="2" label="Loading range figures…" />
      <div v-else class="ticket-kpis ticket-kpis--range">
        <template v-for="kpi in rangeKpis" :key="kpi.label">
          <a v-if="kpi.filters" class="ticket-kpi" :href="ticketFilterRoute(kpi.filters)" :title="kpi.hint" :aria-label="`${kpi.label}: ${kpi.value}. Show these tickets`">
            <span>{{ kpi.label }}</span><strong>{{ kpi.value }}</strong><small v-if="kpi.hint">{{ kpi.hint }}</small>
          </a>
          <div v-else class="ticket-kpi" :title="kpi.hint"><span>{{ kpi.label }}</span><strong>{{ kpi.value }}</strong><small>{{ kpi.hint }}</small></div>
        </template>
      </div>
      <section v-for="panel in panels" :key="panel.key" :class="['workflow-card', 'ticket-panel', 'ticket-panel--' + panel.key]" :aria-label="panel.title">
        <h3>{{ panel.title }}</h3>
        <p v-if="!panel.rows.length" class="ticket-panel__empty">No open tickets.</p>
        <ul v-else>
          <li v-for="row in panel.rows" :key="row.key">
            <a class="ticket-bar" :href="ticketFilterRoute(row.filters)" :title="(row.title || row.label) + ': ' + row.tickets" :aria-label="`Show ${row.tickets} tickets: ${row.label}`">
              <span class="ticket-bar__label">
                <span v-if="panel.avatars && row.key === 'others'" class="ticket-bar__group" aria-hidden="true"><Users :stroke-width="1.7" /></span>
                <UserAvatar v-else-if="panel.avatars" :user="row.key" :label="row.key ? row.label : ''" size="sm" />
                <Badge v-else-if="row.theme" :label="row.label" :theme="row.theme" />
                <span v-if="!row.theme">{{ row.label }}</span>
              </span>
              <span class="ticket-bar__track"><span class="ticket-bar__fill" :style="{ width: row.width + '%' }" /></span>
              <span class="ticket-bar__value">{{ row.tickets }}</span>
            </a>
          </li>
        </ul>
      </section>
      <template v-if="metrics">
        <DashboardPeople class="ticket-panel--people" :people="metrics.people" :range="metrics.range" @open="ticket => emit('open', ticket)" />
        <DashboardGroups class="ticket-panel--groups" :groups="metrics.groups" :range="metrics.range" :type-label="typeLabel" />
        <DashboardMessages class="ticket-panel--messages" :messages="metrics.messages" />
      </template>
      <section class="workflow-card ticket-panel ticket-panel--recent" aria-label="Recent open tickets">
        <h3>Recent open tickets</h3>
        <p v-if="!counts.recent.length" class="ticket-panel__empty">No open tickets.</p>
        <ul v-else>
          <li v-for="ticket in counts.recent" :key="ticket.name">
            <button type="button" class="ticket-recent" :title="recordTitle(ticket, 'Ticket')" @click="emit('open', ticket)">
              <span class="ticket-recent__title"><strong>{{ recordTitle(ticket, 'Ticket') }}</strong><small>{{ ticket.name }} · {{ person(ticket.assigned_to) }}</small></span>
              <small class="ticket-recent__time">{{ relativeTime(ticket.creation) }}</small>
            </button>
          </li>
        </ul>
      </section>
    </template>
  </div>
</template>

<style scoped>
.ticket-dashboard { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); grid-template-areas: 'todo todo' 'range range' 'kpis kpis' 'rangekpis rangekpis' 'assignees statuses' 'types business' 'people people' 'groups groups' 'messages messages' 'recent recent'; gap: 12px; align-items: start; }
.ticket-dashboard > :deep(.relay-error), .ticket-dashboard > .loading-rows { grid-column: 1 / -1; }
.ticket-range { grid-area: range; display: inline-flex; flex-wrap: wrap; align-items: center; gap: 4px; }
.ticket-range__option { display: inline-flex; align-items: center; justify-content: center; height: 28px; padding: 0 12px; border-radius: 999px; color: var(--relay-ink-3); font-size: 12.5px; font-weight: 500; white-space: nowrap; }
.ticket-range__option:hover { color: var(--relay-ink); background: var(--relay-hover); }
.ticket-range__option[aria-pressed=true] { background: var(--relay-ink); color: var(--relay-layer); }
.ticket-range__date { height: 28px; padding: 0 8px; border: 1px solid var(--outline-gray-2); border-radius: 6px; background: var(--surface-white); color: var(--ink-gray-8); font-size: 13px; }
.ticket-kpis { grid-area: kpis; display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 12px; }
.ticket-kpis--range, .ticket-range-loading { grid-area: rangekpis; grid-template-columns: repeat(4, minmax(0, 1fr)); }
.ticket-dashboard .ticket-kpis .ticket-kpi { display: flex; align-items: stretch; min-height: 0; flex-direction: column; gap: 2px; min-width: 0; padding: 12px 14px; border: 1px solid var(--outline-gray-2); border-radius: 8px; background: var(--surface-white); text-align: left; }
a.ticket-kpi:hover, button.ticket-kpi:hover { background: var(--surface-gray-1); }
.ticket-kpi span, .ticket-kpi small { font-size: 12px; color: var(--ink-gray-6); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ticket-kpi strong { font-size: 22px; line-height: 28px; font-weight: 600; color: var(--ink-gray-9); font-variant-numeric: tabular-nums; }
.ticket-panel { padding: 16px; gap: 10px; min-width: 0; }
.ticket-panel--assignees { grid-area: assignees; }
.ticket-panel--statuses { grid-area: statuses; }
.ticket-panel--types { grid-area: types; }
.ticket-panel--business { grid-area: business; }
.ticket-panel--todo, .ticket-todo-loading { grid-area: todo; }
.ticket-panel--people { grid-area: people; }
.ticket-panel--groups { grid-area: groups; }
.ticket-panel--messages { grid-area: messages; }
.ticket-panel--recent { grid-area: recent; }
.ticket-panel h3 { font-size: 13px; font-weight: 600; color: var(--ink-gray-8); }
.ticket-panel ul { display: flex; flex-direction: column; gap: 2px; }
.ticket-panel__empty { font-size: 13px; color: var(--ink-gray-6); }
.ticket-dashboard .ticket-panel a.ticket-bar { display: grid; grid-template-columns: minmax(0, 45%) minmax(40px, 1fr) 40px; align-items: center; gap: 10px; min-height: 36px; padding: 0 6px; border-radius: 6px; font-size: 13px; }
.ticket-bar__label { display: flex; align-items: center; gap: 8px; min-width: 0; color: var(--ink-gray-8); }
.ticket-bar__label > span:last-child { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ticket-bar__track { height: 8px; border-radius: 4px; background: var(--surface-gray-4); overflow: hidden; }
.ticket-bar__group { display: inline-flex; flex: none; align-items: center; justify-content: center; width: 28px; height: 28px; border: 1px solid var(--outline-gray-2); border-radius: 50%; background: var(--surface-gray-3); color: var(--ink-gray-7); }
.ticket-bar__group svg { width: 60%; height: 60%; }
.ticket-bar__fill { display: block; height: 100%; min-width: 4px; border-radius: 4px; background: var(--relay-accent); }
.ticket-bar__value { text-align: right; color: var(--ink-gray-7); font-variant-numeric: tabular-nums; }
.ticket-recent { display: flex; align-items: center; gap: 12px; width: 100%; min-height: 44px; padding: 4px 6px; border-radius: 6px; text-align: left; }
.ticket-recent__title { display: flex; flex-direction: column; min-width: 0; flex: 1; }
.ticket-recent__title strong, .ticket-recent__title small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ticket-recent__title strong { font-size: 13px; font-weight: 500; color: var(--ink-gray-9); }
.ticket-recent__title small, .ticket-recent__time { font-size: 12px; color: var(--ink-gray-6); }
.ticket-recent__time { flex: none; }
:is(.ticket-bar, .ticket-recent):hover { background: var(--surface-gray-2); }
:is(.ticket-kpi, .ticket-bar, .ticket-recent, .ticket-range__option):focus-visible { outline: 2px solid var(--relay-accent); outline-offset: 2px; }
@media (max-width: 900px) {
  .ticket-dashboard { grid-template-columns: minmax(0, 1fr); grid-template-areas: 'todo' 'range' 'kpis' 'rangekpis' 'assignees' 'statuses' 'types' 'business' 'people' 'groups' 'messages' 'recent'; }
  .ticket-kpis, .ticket-kpis--range { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .ticket-kpis > :last-child { grid-column: 1 / -1; }
  .ticket-kpis--range > :last-child { grid-column: auto; }
  .ticket-dashboard .ticket-panel a.ticket-bar { grid-template-columns: minmax(0, 1fr) 40px; grid-template-areas: 'label value' 'track track'; row-gap: 6px; padding: 6px; }
  .ticket-bar__label { grid-area: label; }
  .ticket-bar__track { grid-area: track; }
  .ticket-bar__value { grid-area: value; }
}
@media (max-width: 820px) {
  .ticket-panel { padding: 12px; }
  .ticket-range { gap: 4px; padding: 3px; border-radius: 9px; background: var(--surface-gray-2); width: fit-content; max-width: 100%; }
  .ticket-range__option { height: 28px; padding: 0 10px; border-radius: 7px; font-size: 12px; }
}
</style>
