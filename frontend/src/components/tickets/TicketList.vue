<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { Button, Dropdown, ErrorMessage, FeatherIcon, TextInput } from '@relay/ui'
import LoadingRows from '../LoadingRows.vue'
import TicketFilters from './TicketFilters.vue'
import TicketRow from './TicketRow.vue'
import { linkedTitle } from '../../services/linkedTitle'
import { TICKET_TABS, activeTab, filterChips } from '../../services/ticketList'
import { statusLook } from '../../services/ticketSettings'

// The ticket list over the full width: tabs, the chosen filters and the rows. `slot` is the end of a longer list.
const props = defineProps({ items: { type: Array, default: () => [] }, settings: { type: Object, required: true }, counts: Object, filters: { type: Object, required: true }, businessTypes: { type: Array, default: () => [] }, busy: Boolean, saving: Boolean, error: String })
const emit = defineEmits(['open', 'take', 'tab', 'pick', 'filter', 'replace', 'view', 'create', 'retry'])
const me = window.frappe?.session?.user || ''
const root = ref(null), filterButton = ref(null), filtering = ref(false)
const tab = computed(() => activeTab(props.filters))
const tabs = computed(() => TICKET_TABS.map(row => ({ ...row, number: props.counts ? row.count(props.counts, me) : null })))
const businessLabel = name => props.businessTypes.find(row => row.value === name)?.label || name
const chips = computed(() => filterChips(props.filters, { type: name => props.settings.types.find(row => row.name === name)?.label || name, tag: label => label,
  person: user => user === me ? 'You' : linkedTitle('User', user, 'Colleague'), status: name => statusLook(props.settings, { ticket_status: name }).label, business: businessLabel }))
const timeTitle = computed(() => ['waiting', 'done'].includes(tab.value?.key) ? 'Last change' : 'Waiting since')
const menu = computed(() => [
  { label: 'All open tickets', icon: 'list', onClick: () => emit('replace', { state: 'Open' }) },
  { label: 'Mentions me', icon: 'at-sign', onClick: () => emit('replace', { state: 'Open', mentioned: 1 }) },
  { label: 'Dashboard', icon: 'chart-column', onClick: () => emit('view', 'dashboard') },
  ...(props.settings.can_manage ? [{ label: 'Statuses and types', icon: 'settings', onClick: () => emit('view', 'settings') }] : []),
])
// The waiting times go on while the list stands.
const now = ref(Date.now())
let clock
onMounted(() => { clock = setInterval(() => { now.value = Date.now() }, 60000) })
onBeforeUnmount(() => clearInterval(clock))
// The arrow keys walk the list; Enter opens the focused ticket.
function walk(event, step) {
  const links = [...event.currentTarget.querySelectorAll('.ticket-row__link')]
  links[links.indexOf(document.activeElement) + step]?.focus()
}
async function removeChip(chip) {
  emit('pick', chip.patch)
  await nextTick()
  filterButton.value?.$el.focus()
}
// Back from a ticket, the keyboard goes on at its row.
function focusRow(name) { root.value?.querySelector(`[data-ticket="${name}"]`)?.focus({ preventScroll: true }) }
defineExpose({ focusRow })
</script>

<template>
  <main ref="root" class="ticket-list" aria-label="Tickets">
    <header class="ticket-list__head">
      <h1>Tickets</h1>
      <TextInput :model-value="filters.query" class="ticket-list__search" type="search" placeholder="Search" aria-label="Search tickets" maxlength="80" @update:model-value="query => emit('filter', { query })"><template #prefix><FeatherIcon name="search" /></template></TextInput>
      <Button v-if="businessTypes.length" class="ticket-list__new" variant="solid" icon-left="plus" label="New ticket" @click="emit('create')" />
    </header>
    <div class="ticket-list__bar">
      <nav class="ticket-list__tabs" aria-label="Ticket lists">
        <button v-for="row in tabs" :key="row.key" type="button" :aria-current="tab?.key === row.key ? 'page' : undefined" @click="emit('tab', row)">{{ row.label }}<b v-if="row.number">{{ row.number }}</b></button>
      </nav>
      <div class="ticket-list__tools">
        <Button ref="filterButton" label="Filter" icon-left="filter" variant="ghost" class="hit-zone" aria-haspopup="dialog" :aria-expanded="filtering" @click="filtering = !filtering" />
        <Dropdown :options="menu" touch-targets><Button icon="more-horizontal" variant="ghost" class="hit-zone" aria-label="Ticket menu" title="More" /></Dropdown>
      </div>
    </div>
    <ul v-if="chips.length" class="ticket-list__chips" aria-label="Chosen filters">
      <li v-for="chip in chips" :key="chip.key"><span>{{ chip.label }}</span><button type="button" class="hit-zone" :aria-label="'Remove filter ' + chip.label" @click="removeChip(chip)"><FeatherIcon name="x" :size="14" /></button></li>
    </ul>
    <div v-if="error" class="ticket-list__error"><ErrorMessage :message="error" /><Button label="Try again" variant="outline" :disabled="busy" @click="emit('retry')" /></div>
    <LoadingRows v-if="busy && !items.length" label="Loading tickets…" :count="6" />
    <template v-if="items.length">
      <div class="ticket-list__columns" aria-hidden="true"><span>Ticket</span><span>Type</span><span>Owner</span><span>{{ timeTitle }}</span></div>
      <ul class="ticket-list__rows" :aria-busy="busy" @keydown.down.prevent="walk($event, 1)" @keydown.up.prevent="walk($event, -1)">
        <TicketRow v-for="row in items" :key="row.name" :row="row" :settings="settings" :now="now" :busy="saving" @open="emit('open', row)" @take="emit('take', row)" />
      </ul>
    </template>
    <div v-else-if="!busy && !error" class="page-empty">
      <strong>{{ tab?.key === 'answer' && !filters.query && !chips.length ? 'Nobody is waiting' : 'No tickets here' }}</strong>
      <Button v-if="chips.length && tab" label="Remove the filters" variant="outline" @click="emit('replace', { ...tab.filters, query: filters.query })" />
      <Button v-else-if="filters.query && tab" label="Search in all tickets" variant="outline" @click="emit('replace', { query: filters.query })" />
    </div>
    <slot />
    <TicketFilters v-model:open="filtering" :anchor="filterButton?.$el" :filters="filters" :own="Boolean(tab?.own)" :settings="settings" :business-types="businessTypes" @pick="values => emit('pick', values)" />
  </main>
</template>

<style scoped>
.ticket-list { --ticket-type:150px; --ticket-owner:190px; --ticket-time:110px; display:flex; flex-direction:column; min-width:0; min-height:0; padding:28px 56px; overflow-y:auto; scrollbar-width:thin; scrollbar-color:var(--relay-stroke-strong) transparent; }
.ticket-list > * { flex:none; }
.ticket-list__head { display:flex; align-items:center; gap:12px; }
.ticket-list__head h1 { flex:1; min-width:0; color:var(--relay-ink); font-size:24px; font-weight:600; line-height:32px; }
.ticket-list__search { width:260px; }
.ticket-list__search.relay-input-shell, .ticket-list__search :deep(.relay-input-shell) { min-height:36px; border-radius:8px; }
.ticket-list__new { height:36px; padding:0 14px; border-radius:8px; font-size:14px; }
.ticket-list__bar { display:flex; align-items:flex-end; gap:16px; margin-top:20px; border-bottom:1px solid var(--relay-stroke); }
.ticket-list__tabs { display:flex; flex:1; gap:28px; min-width:0; overflow-x:auto; scrollbar-width:none; }
.ticket-list__tabs button { position:relative; flex:none; height:44px; color:var(--relay-ink-3); font-size:14px; font-weight:500; white-space:nowrap; }
.ticket-list__tabs b { margin-left:8px; color:var(--relay-accent-text); font-weight:600; font-variant-numeric:tabular-nums; }
.ticket-list__tabs button:hover, .ticket-list__tabs [aria-current] { color:var(--relay-ink); }
.ticket-list__tabs [aria-current]::after { content:""; position:absolute; inset:auto 0 0; height:2px; background:var(--relay-accent); }
.ticket-list__tabs button:focus-visible { outline:2px solid var(--relay-accent); outline-offset:-2px; border-radius:6px; }
.ticket-list__tools { display:flex; flex:none; gap:2px; align-self:center; }
.ticket-list__chips { display:flex; flex-wrap:wrap; gap:8px; padding-top:12px; }
.ticket-list__chips li { display:inline-flex; align-items:center; gap:4px; max-width:100%; height:28px; padding:0 4px 0 10px; border-radius:14px; background:var(--relay-accent-soft); color:var(--relay-accent-text); font-size:13px; }
.ticket-list__chips span { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.ticket-list__chips button { display:grid; flex:none; place-items:center; width:20px; height:20px; border-radius:50%; }
.ticket-list__chips button:hover { background:var(--relay-hover); }
.ticket-list__chips button:focus-visible { outline:2px solid var(--relay-accent); }
.ticket-list__error { display:flex; align-items:center; gap:12px; padding:16px 0; }
.ticket-list__columns { display:grid; grid-template-columns:minmax(0,1fr) var(--ticket-type) var(--ticket-owner) var(--ticket-time); gap:0 12px; align-items:center; height:36px; border-bottom:1px solid var(--relay-stroke); color:var(--relay-ink-3); font-size:12px; font-weight:500; }
.ticket-list__columns > :last-child { text-align:right; }
@media (max-width:1100px) { .ticket-list { --ticket-type:120px; --ticket-owner:150px; --ticket-time:80px; padding-inline:28px; } .ticket-list__tabs { gap:20px; } }
/* A phone has the search, the filter, the menu and "New ticket" on one line, and the tabs under it. */
@media (max-width:768px) {
  .ticket-list { display:grid; grid-template-columns:minmax(0,1fr) auto auto; grid-auto-rows:max-content; align-content:start; align-items:center; gap:0 4px; padding:8px 16px 24px; }
  .ticket-list__head, .ticket-list__bar { display:contents; }
  .ticket-list > :not(.ticket-list__head,.ticket-list__bar) { grid-column:1 / -1; }
  .ticket-list__head h1, .ticket-list__columns { display:none; }
  .ticket-list__search { width:auto; }
  .ticket-list__tools { grid-area:1 / 2; }
  .ticket-list__tools > :first-child, .ticket-list__new { width:44px; padding:0; }
  .ticket-list__new { grid-area:1 / 3; }
  :is(.ticket-list__tools,.ticket-list__head) :deep(.relay-button__label) { position:absolute; width:1px; height:1px; overflow:hidden; clip-path:inset(50%); }
  .ticket-list__tabs { grid-column:1 / -1; gap:22px; margin:4px -16px 0; padding:0 16px; border-bottom:1px solid var(--relay-stroke); }
}
</style>
