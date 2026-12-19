<script setup>
import { ref } from 'vue'
import { Badge } from '@relay/ui'
import { groupRoutes } from '../../../services/ticketDashboard'

// One card per business type: its groups' open and created tickets; a group opens to its ticket types. Types the user
// cannot browse come as one group that is not linked, since the ticket list refuses them.
const props = defineProps({ groups: Array, range: Object, typeLabel: Function })
const opened = ref(new Set())
const key = (group, row) => group.business_doctype + '\u0000' + row.value
function toggle(group, row) {
  const next = new Set(opened.value)
  next.has(key(group, row)) ? next.delete(key(group, row)) : next.add(key(group, row))
  opened.value = next
}
const routes = (group, row, kind) => groupRoutes(props.range, group.business_doctype, row?.value, kind?.ticket_type)
const tag = group => group.linked ? 'a' : 'span'
const link = (group, list, row, ticketType) => group.linked ? routes(group, row, ticketType)[list] : undefined
</script>

<template>
  <section class="workflow-card ticket-panel dashboard-groups" aria-label="Groups">
    <h3>Groups</h3>
    <p v-if="!groups.length" class="dashboard-empty">No open or new tickets in this range.</p>
    <article v-for="group in groups" :key="group.business_doctype ?? 'other'" class="dashboard-group">
      <header>
        <strong>{{ group.label }}</strong>
        <component :is="tag(group)" :href="link(group, 'open')" class="hit-zone" :aria-label="`${group.open} open ${group.label} tickets`">{{ group.open }} open</component>
        <component :is="tag(group)" :href="link(group, 'created')" class="hit-zone" :aria-label="`${group.created} ${group.label} tickets created in the range`">{{ group.created }} created</component>
      </header>
      <div v-if="group.types.length" class="dashboard-chips" role="list" :aria-label="group.label + ' by ticket type'">
        <component :is="tag(group)" v-for="kind in group.types" :key="kind.ticket_type" role="listitem" :href="link(group, 'open', undefined, kind)" class="hit-zone" :aria-label="`${kind.open} open ${typeLabel(kind.ticket_type)} tickets`">
          <Badge :label="`${typeLabel(kind.ticket_type)} · ${kind.open}`" theme="gray" />
        </component>
      </div>
      <ul v-if="group.rows.length" class="dashboard-group-rows" :aria-label="group.field_label">
        <li v-for="row in group.rows" :key="row.value">
          <button type="button" class="dashboard-disclosure hit-zone" :aria-expanded="opened.has(key(group, row))" :aria-label="`${opened.has(key(group, row)) ? 'Hide' : 'Show'} ticket types of ${row.label}`" @click="toggle(group, row)">{{ opened.has(key(group, row)) ? '▾' : '▸' }}</button>
          <span class="dashboard-group-label" :title="group.field_label + ': ' + row.label">{{ row.label }}</span>
          <a :href="routes(group, row).open" class="hit-zone" :aria-label="`${row.open} open tickets in ${row.label}`">{{ row.open }} open</a>
          <a :href="routes(group, row).created" class="hit-zone" :aria-label="`${row.created} tickets created in ${row.label}`">{{ row.created }} created</a>
          <div v-if="opened.has(key(group, row))" class="dashboard-chips">
            <a v-for="kind in row.types" :key="kind.ticket_type" :href="routes(group, row, kind).open" class="hit-zone" :aria-label="`${kind.open} open ${typeLabel(kind.ticket_type)} tickets in ${row.label}`">
              <Badge :label="`${typeLabel(kind.ticket_type)} · ${kind.open}`" theme="gray" />
            </a>
          </div>
        </li>
      </ul>
    </article>
  </section>
</template>

<style scoped>
.dashboard-groups h3 { font-size: 13px; font-weight: 600; color: var(--ink-gray-8); }
.dashboard-empty { font-size: 13px; color: var(--ink-gray-6); }
.dashboard-group { display: flex; flex-direction: column; gap: 8px; padding: 10px 0; border-top: 1px solid var(--outline-gray-1); }
.dashboard-group header { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px; font-size: 13px; }
.dashboard-group header strong { color: var(--ink-gray-9); font-weight: 600; }
.dashboard-group a { display: inline-flex; align-items: center; color: var(--ink-gray-8); border-radius: 4px; font-variant-numeric: tabular-nums; white-space: nowrap; }
.dashboard-group a:hover { text-decoration: underline; }
.dashboard-chips { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.dashboard-chips > * { display: inline-flex; align-items: center; max-width: 100%; }
.dashboard-group-rows { display: flex; flex-direction: column; gap: 2px; }
.dashboard-group-rows li { display: grid; grid-template-columns: 28px minmax(0, 1fr) auto auto; align-items: center; gap: 4px 8px; min-height: 32px; font-size: 13px; }
.dashboard-group-rows .dashboard-chips { grid-column: 2 / -1; padding-bottom: 6px; }
.dashboard-group-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--ink-gray-8); }
.dashboard-disclosure { display: inline-flex; align-items: center; justify-content: center; width: 24px; height: 24px; border-radius: 4px; color: var(--ink-gray-6); flex-shrink: 0; }
.dashboard-disclosure:hover { background: var(--surface-gray-2); }
:is(.dashboard-group a, .dashboard-disclosure):focus-visible { outline: 2px solid var(--relay-accent); outline-offset: 2px; }
</style>
