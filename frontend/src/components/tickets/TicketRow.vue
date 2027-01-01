<script setup>
import { Badge } from '@relay/ui'
import UserAvatar from '../UserAvatar.vue'
import { linkedTitle } from '../../services/linkedTitle'
import { recordTitle } from '../../services/recordTitle'
import { dateTime } from '../relativeTime'

// One ticket of the list: what it is about, who it is for, and its state and owner.
defineProps({ row: { type: Object, required: true }, look: { type: Object, required: true }, active: Boolean })
const emit = defineEmits(['open'])
</script>

<template>
  <button type="button" class="ticket-row" :aria-current="active ? 'true' : undefined" :title="row.name" @click="emit('open', row)">
    <span class="ticket-row__line">
      <strong>{{ recordTitle(row, 'Ticket') }}</strong>
      <time :class="{ 'is-stale': row.stale }" :datetime="row.creation" :title="'Opened ' + dateTime(row.creation)">{{ row.age }}</time>
    </span>
    <span class="ticket-row__line">
      <span class="ticket-row__customer">{{ row.about }}</span>
      <span v-if="row.waiting" class="ticket-row__waiting" :class="{ 'is-late': row.waiting.late }" title="The customer waits for an answer">{{ row.waiting.label }}</span>
    </span>
    <span class="ticket-row__line">
      <Badge :label="look.label" :theme="look.theme" />
      <small>{{ row.ticket_type }}</small>
      <span class="ticket-row__owner"><UserAvatar v-if="row.assigned_to" :user="row.assigned_to" :label="linkedTitle('User', row.assigned_to)" size="sm" /><span>{{ linkedTitle('User', row.assigned_to, 'Unassigned') }}</span></span>
    </span>
  </button>
</template>

<style scoped>
.ticket-row { display:flex; flex-direction:column; gap:3px; width:100%; padding:11px 16px; border-bottom:1px solid var(--relay-stroke); text-align:left; transition:background-color var(--relay-fast) ease; }
.ticket-row:hover { background:var(--relay-hover); }
.ticket-row[aria-current] { background:var(--relay-accent-soft); }
.ticket-row:focus-visible { outline:2px solid var(--relay-accent); outline-offset:-2px; }
.ticket-row__line { display:flex; align-items:center; gap:8px; min-width:0; }
.ticket-row__line strong { flex:1; min-width:0; overflow:hidden; color:var(--relay-ink); font-size:13.5px; font-weight:600; line-height:20px; text-overflow:ellipsis; white-space:nowrap; }
.ticket-row__line time { flex:none; color:var(--relay-ink-3); font-size:12px; font-variant-numeric:tabular-nums; }
.ticket-row__line time.is-stale { color:var(--relay-red); font-weight:500; }
.ticket-row__customer { flex:1; min-width:0; overflow:hidden; color:var(--relay-ink-3); font-size:13px; line-height:20px; text-overflow:ellipsis; white-space:nowrap; }
.ticket-row__line:last-child { margin-top:4px; }
.ticket-row__waiting { flex:none; color:var(--relay-ink-2); font-size:12px; font-weight:500; }
.ticket-row__waiting.is-late { color:var(--relay-red); }
.ticket-row__line :deep(.relay-badge) { flex:none; }
.ticket-row__line small { flex:none; max-width:45%; overflow:hidden; color:var(--relay-ink-3); font-size:12px; text-overflow:ellipsis; white-space:nowrap; }
.ticket-row__owner { display:inline-flex; flex:0 1 auto; align-items:center; justify-content:flex-end; gap:6px; min-width:72px; margin-left:auto; color:var(--relay-ink-3); font-size:12px; }
.ticket-row__owner > span:last-child { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.ticket-row__owner :deep(.relay-avatar) { width:18px; height:18px; font-size:8.5px; }
.ticket-row__owner :deep(.relay-avatar[data-status]::after) { display:none; }
@media (max-width:768px) { .ticket-row__line strong { font-size:14.5px; } .ticket-row__customer { font-size:13.5px; } }
</style>
