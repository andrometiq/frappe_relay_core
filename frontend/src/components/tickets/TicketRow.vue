<script setup>
import { computed } from 'vue'
import { Avatar, Button } from '@relay/ui'
import UserAvatar from '../UserAvatar.vue'
import TicketTags from './TicketTags.vue'
import { linkedTitle } from '../../services/linkedTitle'
import { recordTitle } from '../../services/recordTitle'
import { customerNames } from '../../services/ticketPanel'
import { rowTime } from '../../services/ticketList'
import { ticketLink } from '../../services/ticketRefs'
import { dateTime } from '../relativeTime'

// One ticket of the list. The whole row is the link to it; "Take it" lies above that link.
const props = defineProps({ row: { type: Object, required: true }, settings: { type: Object, required: true }, now: Number, busy: Boolean })
const emit = defineEmits(['open', 'take'])
const me = window.frappe?.session?.user || ''
const customer = computed(() => customerNames(props.row.contact_title, props.row.business_title))
const type = computed(() => props.settings.types.find(row => row.name === props.row.ticket_type)?.label || props.row.ticket_type)
const time = computed(() => rowTime(props.row, props.settings, props.now))
const owner = computed(() => props.row.assigned_to === me ? 'You' : linkedTitle('User', props.row.assigned_to, 'Colleague'))
// A click with a key held opens a tab of its own, as on every link.
function open(event) {
  if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
  event.preventDefault()
  emit('open', props.row)
}
</script>

<template>
  <li class="ticket-row">
    <Avatar :label="row.contact_title || row.business_title || ''" />
    <div class="ticket-row__main">
      <a class="ticket-row__link" :href="ticketLink(row.name, true).href" :data-ticket="row.name" @click="open">{{ recordTitle(row, 'Ticket') }}</a>
      <span class="ticket-row__customer"><span>{{ customer || 'No customer' }}</span><TicketTags :tags="row.tags" /></span>
    </div>
    <span class="ticket-row__type" :title="type">{{ type }}</span>
    <span class="ticket-row__owner">
      <template v-if="row.assigned_to"><UserAvatar :user="row.assigned_to" :label="linkedTitle('User', row.assigned_to, '')" size="sm" /><span>{{ owner }}</span></template>
      <Button v-else-if="row.can_take" label="Take it" variant="outline" class="ticket-row__take hit-zone" :aria-label="'Take it: ' + recordTitle(row, 'Ticket')" :disabled="busy" @click="emit('take', row)" />
      <span v-else class="ticket-row__none">No owner</span>
    </span>
    <time class="ticket-row__time" :class="{ 'is-late': time?.late }" :datetime="row.waiting_since || row.creation" :title="'Opened ' + dateTime(row.creation)">{{ time?.label }}</time>
  </li>
</template>

<style scoped>
.ticket-row { position:relative; display:grid; grid-template-columns:36px minmax(0,1fr) var(--ticket-type) var(--ticket-owner) var(--ticket-time); gap:0 12px; align-items:center; min-height:82px; padding:12px 0; border-bottom:1px solid var(--relay-stroke); color:var(--relay-ink); font-size:14px; }
.ticket-row:hover { background:var(--relay-panel); }
.ticket-row > :deep(.relay-avatar) { width:36px; height:36px; font-size:13px; }
.ticket-row__main { display:flex; flex-direction:column; min-width:0; }
.ticket-row__link { overflow:hidden; color:var(--relay-ink); font-size:15px; font-weight:600; line-height:22px; text-decoration:none; text-overflow:ellipsis; white-space:nowrap; }
.ticket-row__link::after { content:""; position:absolute; inset:0; }
.ticket-row__link:focus-visible { outline:0; }
.ticket-row__link:focus-visible::after { outline:2px solid var(--relay-accent); outline-offset:-2px; border-radius:6px; }
.ticket-row__customer { display:flex; align-items:center; gap:8px; min-width:0; color:var(--relay-ink-3); font-size:13px; line-height:20px; }
.ticket-row__customer > span:first-child, .ticket-row__type, .ticket-row__owner > span:last-child { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.ticket-row__type { color:var(--relay-ink-3); }
.ticket-row__owner { display:flex; align-items:center; gap:8px; min-width:0; }
.ticket-row__owner :deep(.relay-avatar) { width:24px; height:24px; font-size:9.5px; }
.ticket-row__owner :deep(.relay-avatar[data-status]::after) { display:none; }
.ticket-row__none { color:var(--relay-ink-3); }
.ticket-row__take { position:relative; z-index:1; height:28px; min-height:28px; padding:0 10px; }
.ticket-row__time { text-align:right; white-space:nowrap; font-variant-numeric:tabular-nums; }
.ticket-row__time.is-late { color:var(--relay-red); font-weight:600; }
@media (max-width:1100px) { .ticket-row__customer { flex-wrap:wrap; gap:2px 8px; } .ticket-row__customer > span:first-child { max-width:100%; } .ticket-row__customer :deep(.ticket-tags) { max-width:100%; } }
@media (max-width:768px) {
  .ticket-row { grid-template-columns:36px minmax(0,1fr) auto; gap:8px 12px; padding:14px 0; }
  .ticket-row > :deep(.relay-avatar) { align-self:start; }
  .ticket-list .ticket-row .ticket-row__main a.ticket-row__link[data-ticket] { min-height:0 !important; white-space:normal; display:-webkit-box; -webkit-box-orient:vertical; -webkit-line-clamp:2; }
  .ticket-row__time { grid-area:1 / 3; align-self:start; line-height:22px; }
  .ticket-row__type { grid-area:2 / 2; font-size:13px; }
  .ticket-row__owner { grid-area:2 / 3; justify-content:flex-end; max-width:150px; font-size:13px; }
  .ticket-row__take { height:36px; min-height:36px; }
}
</style>
