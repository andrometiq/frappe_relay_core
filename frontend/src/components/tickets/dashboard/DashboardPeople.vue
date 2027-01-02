<script setup>
import { computed } from 'vue'
import UserAvatar from '../../UserAvatar.vue'
import { linkedTitle } from '../../../services/linkedTitle'
import { recordTitle } from '../../../services/recordTitle'
import { duration, personRoutes } from '../../../services/ticketDashboard'
import { relativeTime } from '../../relativeTime'

// One row per person: open work, overdue and oldest ticket, and how they resolve and first answer in the range.
const props = defineProps({ people: Array, range: Object })
const emit = defineEmits(['open'])
const rows = computed(() => props.people.map(person => ({ ...person, label: person.user ? linkedTitle('User', person.user, person.user) : 'Unassigned',
  routes: personRoutes(person, props.range) })))
</script>

<template>
  <section class="workflow-card ticket-panel dashboard-people" aria-label="People">
    <h3>People</h3>
    <p v-if="!rows.length" class="dashboard-empty">No tickets in this range.</p>
    <table v-else class="dashboard-table">
      <thead><tr><th>Person</th><th>Open</th><th>Open &gt; 2 days</th><th>Oldest</th><th>Resolved</th><th>Avg resolution</th><th>First response</th></tr></thead>
      <tbody>
        <tr v-for="row in rows" :key="row.user">
          <td class="dashboard-person" data-label="Person">
            <a class="hit-zone" :href="row.routes.open" :aria-label="`Show ${row.label}'s open tickets`"><UserAvatar v-if="row.user" :user="row.user" :label="row.label" size="sm" /><span>{{ row.label }}</span></a>
          </td>
          <td data-label="Open"><a :href="row.routes.open" class="hit-zone" :aria-label="`${row.open} open tickets of ${row.label}`">{{ row.open }}</a></td>
          <td data-label="Open > 2 days"><a :href="row.routes.overdue" class="hit-zone" :class="{ 'dashboard-alert': row.overdue }" :aria-label="`${row.overdue} tickets of ${row.label} open more than 2 days`">{{ row.overdue }}</a></td>
          <td data-label="Oldest">
            <button v-if="row.oldest_open" type="button" class="dashboard-link hit-zone" :title="recordTitle(row.oldest_open, 'Ticket')" @click="emit('open', row.oldest_open)">{{ relativeTime(row.oldest_open.creation) }}</button>
            <span v-else class="dashboard-muted">—</span>
          </td>
          <td data-label="Resolved"><a :href="row.routes.resolved" class="hit-zone" :aria-label="`${row.resolved} tickets resolved by ${row.label}`">{{ row.resolved }}</a></td>
          <td data-label="Avg resolution"><a :href="row.routes.resolved" class="hit-zone" :aria-label="`Average resolution ${duration(row.resolution_avg)}`">{{ duration(row.resolution_avg) }}</a></td>
          <td data-label="First response">
            <span>{{ duration(row.first_response.avg) }}</span>
            <small v-if="row.first_response.waiting" class="dashboard-muted"> · {{ row.first_response.waiting }} waiting</small>
          </td>
        </tr>
      </tbody>
    </table>
  </section>
</template>

<style scoped>
.dashboard-people h3 { font-size: 13px; font-weight: 600; color: var(--ink-gray-8); }
.dashboard-empty, .dashboard-muted { font-size: 13px; color: var(--ink-gray-6); }
.dashboard-table { width: 100%; border-collapse: collapse; font-size: 13px; font-variant-numeric: tabular-nums; }
.dashboard-table th { padding: 6px 8px; border-bottom: 1px solid var(--outline-gray-2); color: var(--ink-gray-6); font-size: 12px; font-weight: 500; text-align: right; white-space: nowrap; }
.dashboard-table td { padding: 6px 8px; border-bottom: 1px solid var(--outline-gray-1); text-align: right; white-space: nowrap; }
.dashboard-table th:first-child, .dashboard-table td:first-child { text-align: left; }
.dashboard-table a, .dashboard-link { display: inline-flex; align-items: center; color: var(--ink-gray-9); border-radius: 4px; }
.dashboard-table a:hover, .dashboard-link:hover { text-decoration: underline; }
.dashboard-person a { display: inline-flex; align-items: center; gap: 8px; max-width: 260px; }
.dashboard-person span { overflow: hidden; text-overflow: ellipsis; }
.dashboard-alert { color: var(--ink-red-4, #c0392b) !important; font-weight: 600; }
:is(.dashboard-table a, .dashboard-link):focus-visible { outline: 2px solid var(--relay-accent); outline-offset: 2px; }
@media (max-width: 900px) {
  .dashboard-table thead { display: none; }
  .dashboard-table, .dashboard-table tbody { display: block; }
  .dashboard-table tr { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px 12px; padding: 10px 0; border-bottom: 1px solid var(--outline-gray-2); }
  .dashboard-table td { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 2px 0; border: 0; white-space: normal; }
  .dashboard-table td::before { content: attr(data-label); color: var(--ink-gray-6); font-size: 12px; }
  .dashboard-table td.dashboard-person { grid-column: 1 / -1; }
  .dashboard-table td.dashboard-person::before { content: none; }
  .dashboard-person a { max-width: 100%; }
}
</style>
