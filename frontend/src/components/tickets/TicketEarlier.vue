<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { Button, FeatherIcon } from '@relay/ui'
import TicketMessage from './TicketMessage.vue'
import TicketText from './TicketText.vue'
import { useMobileLayout } from '../../composables/useMobileLayout'
import { shortName } from '../../services/ticketPanel'
import { ticketLink } from '../../services/ticketRefs'
import { earlierLabel, entryTime, fileLabel } from '../../services/ticketThread'
import { dateTime } from '../relativeTime'

// The earlier messages and the notes behind one line. Opened, each is one short row; a click shows all of it.
const props = defineProps({ ticket: String, entries: { type: Array, default: () => [] }, snapshots: Map, more: Boolean, chatHref: String, editable: Boolean, busy: Boolean, people: Array })
const emit = defineEmits(['show', 'belongs'])
const open = defineModel('open', { type: Boolean, default: false })
const me = window.frappe?.session?.user || ''
const isMobile = useMobileLayout()
const opened = ref(new Set()), root = ref(null)
watch(() => props.ticket, () => { opened.value = new Set() })
const who = entry => entry.user === me && me ? 'You' : shortName(entry.author)
const short = entry => entry.text || fileLabel(entry, props.snapshots.get(entry.key)) || 'Message'
const label = computed(() => earlierLabel(props.entries, props.more))
watch(() => [open.value, props.entries], ([value]) => { if (value) emit('show', props.entries) }, { immediate: true })
function toggle(entry) {
  const next = new Set(opened.value)
  next.has(entry.key) ? next.delete(entry.key) : next.add(entry.key)
  opened.value = next
}
// A new note is the last row; show it.
async function reveal() { open.value = true; await nextTick(); root.value?.querySelector('.ticket-entry:last-child')?.scrollIntoView({ block: 'nearest' }) }
defineExpose({ reveal })
</script>

<template>
  <section ref="root" class="ticket-earlier" :class="{ 'is-open': open && entries.length }" aria-label="Earlier messages and notes">
    <div class="ticket-earlier__head">
      <button v-if="entries.length" type="button" class="ticket-earlier__fold hit-zone" :aria-expanded="open" @click="open = !open"><FeatherIcon name="chevron-down" :size="18" /><span>{{ label }}</span></button>
      <a class="v1-link ticket-earlier__number hit-zone" v-bind="ticketLink(ticket, isMobile)" title="Link to this ticket">{{ ticket }}</a>
    </div>
    <ul v-if="open && entries.length">
      <li v-if="more"><a class="v1-link" :href="chatHref">Older messages are in the chat</a></li>
      <li v-for="entry in entries" :key="entry.key" class="ticket-entry" :class="{ 'is-note': entry.kind === 'note', 'is-open': opened.has(entry.key) }">
        <button type="button" class="ticket-entry__toggle" :aria-expanded="opened.has(entry.key)" :aria-label="(entry.kind === 'note' ? 'Note from ' : 'Message from ') + who(entry) + ', ' + dateTime(entry.creation)" @click="toggle(entry)" />
        <strong>{{ who(entry) }}<template v-if="entry.kind === 'note'">, note</template></strong>
        <div v-if="opened.has(entry.key)" class="ticket-entry__whole">
          <p v-if="entry.kind === 'note'"><TicketText :text="entry.text" :people="people" /></p>
          <TicketMessage v-else :entry="entry" :snapshot="snapshots.get(entry.key)" open />
          <Button v-if="entry.unmatched && editable" label="Belongs to this ticket" variant="outline" size="xs" class="hit-zone" :disabled="busy" @click="emit('belongs', entry)" />
        </div>
        <span v-else class="ticket-entry__short"><TicketText v-if="entry.kind === 'note'" :text="entry.text" :people="people" short /><template v-else>{{ short(entry) }}</template></span>
        <span v-if="entry.failed" class="ticket-entry__failed">Not delivered</span>
        <time :datetime="entry.creation" :title="dateTime(entry.creation)">{{ entryTime(entry.creation).short }}</time>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.ticket-earlier { border-block:1px solid var(--relay-stroke); color:var(--relay-ink-3); font-size:14px; }
.ticket-earlier.is-open { border-bottom-color:transparent; }
.ticket-earlier__head { display:flex; align-items:center; justify-content:space-between; gap:16px; min-height:50px; }
.ticket-earlier__fold { display:inline-flex; align-items:center; gap:8px; min-width:0; border-radius:4px; font-weight:500; text-align:left; }
.ticket-earlier__fold:hover { color:var(--relay-ink); }
.ticket-earlier__fold > :deep(svg) { flex:none; transition:transform var(--relay-fast) ease; }
.ticket-earlier__fold[aria-expanded=true] > :deep(svg) { transform:rotate(180deg); }
.ticket-earlier__number { flex:none; margin-left:auto; font-size:14px; }
.ticket-entry { position:relative; display:flex; gap:12px; align-items:center; min-height:42px; border-bottom:1px solid var(--relay-stroke); color:var(--relay-ink); line-height:20px; }
.ticket-entry.is-open { align-items:start; padding:11px 0; }
.ticket-entry__toggle { position:absolute; inset:0; border-radius:6px; }
.ticket-entry__toggle:hover { background:color-mix(in srgb,var(--relay-ink) 3%,transparent); }
.ticket-entry__toggle:focus-visible, .ticket-earlier__fold:focus-visible { outline:2px solid var(--relay-accent); outline-offset:-1px; }
.ticket-entry > :not(.ticket-entry__toggle) { position:relative; pointer-events:none; }
.ticket-entry :deep(:is(a,button,video,audio,img)) { pointer-events:auto; }
.ticket-entry > strong { flex:none; width:98px; overflow:hidden; font-weight:600; text-overflow:ellipsis; white-space:nowrap; }
.ticket-entry__short { flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.ticket-entry__whole { display:flex; flex:1; flex-direction:column; align-items:flex-start; gap:8px; min-width:0; }
.ticket-entry .ticket-entry__whole { pointer-events:auto; }
.ticket-entry__whole p { overflow-wrap:anywhere; white-space:pre-wrap; }
.ticket-entry time { flex:none; min-width:46px; color:var(--relay-ink-3); font-size:13px; text-align:right; white-space:nowrap; }
.ticket-entry__failed { flex:none; color:var(--relay-red); font-size:12px; font-weight:500; }
.ticket-entry.is-note { margin:0 -10px; padding-inline:10px; border-bottom-color:transparent; border-radius:8px; background:var(--relay-note-bg); }
@media (max-width:768px) { .ticket-entry { gap:10px; } .ticket-entry > strong { width:72px; } .ticket-entry.is-note > strong { white-space:normal; } }
</style>
