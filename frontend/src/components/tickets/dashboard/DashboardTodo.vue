<script setup>
import { computed } from 'vue'
import { Badge } from '@relay/ui'
import UserAvatar from '../../UserAvatar.vue'
import { linkedTitle } from '../../../services/linkedTitle'
import { recordTitle } from '../../../services/recordTitle'
import { todoRoutes } from '../../../services/ticketDashboard'
import { ticketColour } from '../../../services/ticketSettings'
import { relativeTime } from '../../relativeTime'

// The to-do board: one card per ticket type with its open, overdue and oldest ticket and today's new and closed tickets,
// the user's own queue, and for managers the queue of every assignee. Overdue is open longer than the server's cutoff.
const props = defineProps({ todo: Object })
const emit = defineEmits(['open'])
const age = value => relativeTime(value).replace(' ago', '')
const cards = computed(() => props.todo.types.map(type => ({ ...type, theme: ticketColour(type), routes: todoRoutes({ ticket_type: type.ticket_type }, props.todo) })))
const mine = computed(() => todoRoutes({ mine: 1 }, props.todo))
const assignees = computed(() => props.todo.assignees.map(row => ({ ...row, label: row.user ? linkedTitle('User', row.user, row.user) : 'Unassigned',
  routes: todoRoutes({ assigned_to: row.user }, props.todo) })))
const overdueLabel = computed(() => `Open > ${props.todo.overdue_hours} h`)
</script>

<template>
  <section class="workflow-card ticket-panel dashboard-todo" aria-label="To do">
    <h3>To do</h3>
    <p v-if="!cards.length" class="dashboard-empty">No ticket types yet.</p>
    <div v-else class="dashboard-todo__cards">
      <article v-for="card in cards" :key="card.ticket_type" class="dashboard-todo__card" :class="{ 'dashboard-todo__card--overdue': card.overdue }">
        <a class="dashboard-todo__open" :href="card.routes.open" :aria-label="`${card.open} open ${card.label} tickets. Show them`">
          <Badge :label="card.label" :theme="card.theme" />
          <strong>{{ card.open }}</strong>
          <small v-if="card.oldest_open" :title="recordTitle(card.oldest_open, 'Ticket')">oldest {{ age(card.oldest_open.creation) }}</small>
          <small v-else>no open tickets</small>
        </a>
        <a class="dashboard-todo__overdue" :class="{ 'dashboard-alert': card.overdue }" :href="card.routes.overdue" :title="overdueLabel" :aria-label="`${card.overdue} ${card.label} tickets open more than ${todo.overdue_hours} hours. Show them`">
          <strong>{{ card.overdue }}</strong><span>overdue</span>
        </a>
        <p class="dashboard-todo__today">
          <a class="hit-zone" :href="card.routes.created" :aria-label="`${card.created_today} ${card.label} tickets created today`">{{ card.created_today }} new</a>
          <span aria-hidden="true">·</span>
          <a class="hit-zone" :href="card.routes.closed" :aria-label="`${card.closed_today} ${card.label} tickets closed today`">{{ card.closed_today }} closed</a>
          <span>today</span>
        </p>
      </article>
    </div>
    <div class="dashboard-todo__queue">
      <a class="dashboard-todo__mine" :href="mine.open" :aria-label="`${todo.mine.open} open tickets assigned to me. Show them`"><span>My open</span><strong>{{ todo.mine.open }}</strong></a>
      <a class="dashboard-todo__mine" :class="{ 'dashboard-alert': todo.mine.overdue }" :href="mine.overdue" :title="overdueLabel" :aria-label="`${todo.mine.overdue} of my tickets open more than ${todo.overdue_hours} hours. Show them`"><span>My overdue</span><strong>{{ todo.mine.overdue }}</strong></a>
      <button v-if="todo.mine.oldest_open" type="button" class="dashboard-todo__mine" :title="recordTitle(todo.mine.oldest_open, 'Ticket')" :aria-label="`My oldest open ticket, opened ${relativeTime(todo.mine.oldest_open.creation)}. Open it`" @click="emit('open', todo.mine.oldest_open)">
        <span>My oldest</span><strong>{{ age(todo.mine.oldest_open.creation) }}</strong>
      </button>
    </div>
    <table v-if="todo.manager && assignees.length" class="dashboard-table" aria-label="Queue per assignee">
      <thead><tr><th>Person</th><th>Open</th><th>{{ overdueLabel }}</th><th>Oldest</th></tr></thead>
      <tbody>
        <tr v-for="row in assignees" :key="row.user">
          <td class="dashboard-person" data-label="Person">
            <a class="hit-zone" :href="row.routes.open" :aria-label="`Show ${row.label}'s open tickets`"><UserAvatar v-if="row.user" :user="row.user" :label="row.label" size="sm" /><span>{{ row.label }}</span></a>
          </td>
          <td data-label="Open"><a class="hit-zone" :href="row.routes.open" :aria-label="`${row.open} open tickets of ${row.label}`">{{ row.open }}</a></td>
          <td :data-label="overdueLabel"><a class="hit-zone" :href="row.routes.overdue" :class="{ 'dashboard-alert': row.overdue }" :aria-label="`${row.overdue} tickets of ${row.label} open more than ${todo.overdue_hours} hours`">{{ row.overdue }}</a></td>
          <td data-label="Oldest">
            <button v-if="row.oldest_open" type="button" class="dashboard-link hit-zone" :title="recordTitle(row.oldest_open, 'Ticket')" @click="emit('open', row.oldest_open)">{{ relativeTime(row.oldest_open.creation) }}</button>
            <span v-else class="dashboard-muted">—</span>
          </td>
        </tr>
      </tbody>
    </table>
  </section>
</template>

<style scoped>
.dashboard-todo h3 { font-size: 13px; font-weight: 600; color: var(--ink-gray-8); }
.dashboard-empty, .dashboard-muted { font-size: 13px; color: var(--ink-gray-6); }
.dashboard-todo__cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(180px, 1fr)); gap: 10px; }
.dashboard-todo__card { display: grid; grid-template-columns: minmax(0, 1fr) auto; grid-template-areas: 'open overdue' 'today today'; gap: 4px 10px; padding: 10px 12px; border: 1px solid var(--outline-gray-2); border-radius: 8px; background: var(--surface-white); }
.dashboard-todo__card--overdue { border-color: var(--outline-red-1, #f3c3bf); }
.dashboard-todo__open { grid-area: open; display: flex; flex-direction: column; align-items: flex-start; gap: 4px; min-width: 0; border-radius: 6px; }
.dashboard-todo__open > * { max-width: 100%; }
.dashboard-todo__open :deep(.relay-badge) { max-width: 100%; overflow: hidden; }
.dashboard-todo__open :deep(.relay-badge > span) { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.dashboard-todo__open strong, .dashboard-todo__mine strong { font-size: 22px; line-height: 28px; font-weight: 600; color: var(--ink-gray-9); font-variant-numeric: tabular-nums; }
.dashboard-todo__open small, .dashboard-todo__mine span, .dashboard-todo__overdue span { font-size: 12px; color: var(--ink-gray-6); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.dashboard-todo__overdue { grid-area: overdue; display: flex; flex-direction: column; align-items: flex-end; justify-content: flex-start; padding: 2px 4px; border-radius: 6px; color: var(--ink-gray-6); }
.dashboard-todo__overdue strong { font-size: 18px; line-height: 28px; font-weight: 600; font-variant-numeric: tabular-nums; }
.dashboard-todo__today { grid-area: today; display: flex; flex-wrap: wrap; align-items: center; gap: 4px; font-size: 12px; color: var(--ink-gray-6); }
.dashboard-todo__today a { display: inline-flex; align-items: center; color: var(--ink-gray-8); white-space: nowrap; }
.dashboard-todo__queue { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
.dashboard-todo .dashboard-todo__mine { display: flex; flex-direction: column; gap: 2px; min-width: 0; padding: 10px 12px; border: 1px solid var(--outline-gray-2); border-radius: 8px; background: var(--surface-white); text-align: left; }
.dashboard-alert, .dashboard-alert strong { color: var(--ink-red-4, #c0392b) !important; font-weight: 600; }
:is(.dashboard-todo__open, .dashboard-todo__overdue, .dashboard-todo__mine, .dashboard-todo__today a):hover { background: var(--surface-gray-1); }
.dashboard-todo__today a:hover { text-decoration: underline; }
.dashboard-table { width: 100%; border-collapse: collapse; font-size: 13px; font-variant-numeric: tabular-nums; }
.dashboard-table th { padding: 6px 8px; border-bottom: 1px solid var(--outline-gray-2); color: var(--ink-gray-6); font-size: 12px; font-weight: 500; text-align: right; white-space: nowrap; }
.dashboard-table td { padding: 6px 8px; border-bottom: 1px solid var(--outline-gray-1); text-align: right; white-space: nowrap; }
.dashboard-table th:first-child, .dashboard-table td:first-child { text-align: left; }
.dashboard-table a, .dashboard-link { display: inline-flex; align-items: center; color: var(--ink-gray-9); border-radius: 4px; }
.dashboard-table a:hover, .dashboard-link:hover { text-decoration: underline; }
.dashboard-person a { display: inline-flex; align-items: center; gap: 8px; max-width: 260px; }
.dashboard-person span { overflow: hidden; text-overflow: ellipsis; }
:is(.dashboard-todo a, .dashboard-todo button):focus-visible { outline: 2px solid var(--relay-accent); outline-offset: 2px; }
@media (max-width: 900px) {
  .dashboard-todo__cards { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .dashboard-todo__queue { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .dashboard-table thead { display: none; }
  .dashboard-table, .dashboard-table tbody { display: block; }
  .dashboard-table tr { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px 12px; padding: 10px 0; border-bottom: 1px solid var(--outline-gray-2); }
  .dashboard-table td { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 2px 0; border: 0; white-space: normal; }
  .dashboard-table td::before { content: attr(data-label); color: var(--ink-gray-6); font-size: 12px; }
  .dashboard-table td.dashboard-person { grid-column: 1 / -1; }
  .dashboard-table td.dashboard-person::before { content: none; }
  .dashboard-person a { max-width: 100%; }
}
@media (max-width: 520px) {
  .dashboard-todo__cards { grid-template-columns: 1fr; }
}
</style>
