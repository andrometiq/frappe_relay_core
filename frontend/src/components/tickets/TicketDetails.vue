<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { Button, FeatherIcon } from '@relay/ui'
import ChoiceField from '../fields/ChoiceField.vue'
import { coreApi } from '../../services/coreApi'
import { linkedTitle } from '../../services/linkedTitle'
import { linkedRecords } from '../../services/ticketPanel'
import { historyText } from '../../services/ticketThread'
import { statusLook } from '../../services/ticketSettings'
import { tagOptions } from '../../services/ticketList'
import { useMobileLayout } from '../../composables/useMobileLayout'
import { ticketLink } from '../../services/ticketRefs'
import NeedForm from './NeedForm.vue'
import SplitTicketDialog from './SplitTicketDialog.vue'
import TicketText from './TicketText.vue'
import { dateTime } from '../relativeTime'

// Everything about the ticket that the page leaves out: status, type and tags, what is needed, the customer, the AI, linked
// records, splitting and the history.
const props = defineProps({ ticket: { type: Object, required: true }, settings: { type: Object, required: true }, chat: Object, entries: { type: Array, default: () => [] }, customer: String, chatHref: String, aiShown: Boolean, busy: Boolean, change: { type: Function, required: true } })
const emit = defineEmits(['split'])
const contactLinks = ref([]), isMobile = useMobileLayout(), root = ref(null)
const records = computed(() => linkedRecords(props.ticket, contactLinks.value))
const staffTookOver = computed(() => props.ticket.ai_disabled && props.ticket.ownership_actor && props.ticket.ownership_actor !== 'Administrator')
const aiState = computed(() => !props.ticket.ai_disabled ? 'Answers the customer' : staffTookOver.value
  ? `Stopped. ${linkedTitle('User', props.ticket.ownership_actor, 'Staff')} took over, ${dateTime(props.ticket.ownership_at)}` : 'Stopped')
const deskRoute = (doctype, name) => '/app/' + encodeURIComponent(doctype.toLowerCase().replaceAll(' ', '-')) + '/' + encodeURIComponent(name)
const person = user => linkedTitle('User', user, 'Unknown')

const tags = computed(() => (props.ticket.tags || []).map(tag => tag.label))
const tagField = computed(() => ({ label: 'Tags', placeholder: 'Add a tag…', maxLength: 40, readOnly: props.busy, search: async query => tagOptions(props.settings.tags, query, tags.value, props.settings.can_create_tags) }))
const typeLabel = computed(() => props.settings.types.find(row => row.name === props.ticket.ticket_type)?.label || props.ticket.ticket_type || 'No type')
const editing = ref(false), splitting = ref(false)
watch(() => props.ticket.name, () => { editing.value = false })
async function saveNeed(values) { if (await props.change('need', values)) leaveNeed() }
async function leaveNeed() { editing.value = false; await nextTick(); root.value?.querySelector('.ticket-more__change')?.focus() }
const history = computed(() => (props.chat?.history || []).map(row => ({ text: historyText(row, props.settings), creation: row.creation })).reverse())

// The contact's linked business records; a contact the user cannot read shows none.
watch(() => props.ticket.contact_person, async person => {
  contactLinks.value = []
  if (!person) return
  try {
    const details = await coreApi('api.contact_details', { contact: person })
    if (person === props.ticket.contact_person) contactLinks.value = details.links
  } catch { contactLinks.value = [] }
}, { immediate: true })
</script>

<template>
  <div ref="root" class="ticket-more">
    <section aria-label="Status, type and tags">
      <template v-if="ticket.can_edit">
        <label>Status<select class="page-select" :value="ticket.ticket_status" :disabled="busy" @change="change('status', { status: $event.target.value })"><option v-for="row in settings.statuses" :key="row.name" :value="row.name">{{ row.label }}</option></select></label>
        <label v-if="settings.types.length">Type<select class="page-select" :value="ticket.ticket_type || ''" :disabled="busy" @change="change('type', { ticket_type: $event.target.value })"><option value="" :disabled="Boolean(ticket.ticket_type)">No type</option><option v-for="row in settings.types" :key="row.name" :value="row.name">{{ row.label }}</option></select></label>
        <ChoiceField class="ticket-more__tags" :field="tagField" :model-value="tags" multiple @update:model-value="value => change('tags', { tags: JSON.stringify(value) })" />
      </template>
      <dl v-else>
        <div><dt>Status</dt><dd>{{ statusLook(settings, ticket).label }}</dd></div>
        <div><dt>Type</dt><dd>{{ typeLabel }}</dd></div>
        <div v-if="tags.length"><dt>Tags</dt><dd>{{ tags.join(', ') }}</dd></div>
      </dl>
    </section>
    <section v-if="ticket.can_edit" aria-label="What is needed">
      <h3>What is needed</h3>
      <NeedForm v-if="editing" :ticket="ticket" :busy="busy" @save="saveNeed" @cancel="leaveNeed" />
      <template v-else><p v-if="ticket.need">{{ ticket.need }}</p><Button class="ticket-more__change" :label="ticket.need || ticket.facts?.length ? 'Change' : 'Write it'" variant="outline" :disabled="busy" @click="editing = true" /></template>
    </section>
    <section v-if="ticket.brief && ticket.need" aria-label="Summary"><h3>Summary</h3><p><TicketText :text="ticket.brief" /></p></section>
    <section v-if="ticket.contact" aria-label="Chat">
      <h3>Chat with {{ customer || 'the customer' }}</h3>
      <div class="ticket-more__actions">
        <a v-if="chatHref" class="relay-button relay-button--outline" :href="chatHref"><FeatherIcon name="message-circle" /><span class="relay-button__label">Open the full chat</span></a>
        <Button v-if="ticket.can_edit && entries.some(entry => entry.kind === 'message')" label="Split this ticket" icon-left="git-branch" variant="outline" :disabled="busy" @click="splitting = true" />
      </div>
      <template v-if="chat?.other_tickets?.length">
        <h3>Other open tickets of this customer</h3>
        <a v-for="row in chat.other_tickets" :key="row.name" class="ticket-record" v-bind="ticketLink(row.name, isMobile)"><FeatherIcon name="ticket" /><span><strong>{{ row.subject }}</strong><small>{{ row.name }}</small></span></a>
      </template>
    </section>
    <section v-if="aiShown" aria-label="AI in this chat">
      <h3>AI in this chat</h3>
      <div class="ticket-more__ai">
        <span>{{ aiState }}</span>
        <Button v-if="ticket.can_resume" variant="outline" label="Resume AI" :disabled="busy" @click="change('resume_ai')" />
        <Button v-else-if="ticket.can_take_over && !staffTookOver" variant="outline" label="Take over" :disabled="busy" @click="change('claim')" />
      </div>
    </section>
    <section v-if="records.length || ticket.linked_drafts?.length" aria-label="Linked records">
      <h3>Linked records</h3>
      <a v-for="draft in ticket.linked_drafts" :key="draft.doctype + ':' + draft.name" class="ticket-record" :href="deskRoute(draft.doctype, draft.name)">
        <FeatherIcon name="file-text" /><span><strong>{{ linkedTitle(draft.doctype, draft.name) }}</strong><small>{{ draft.doctype }} · {{ ['Draft', 'Submitted', 'Cancelled'][draft.docstatus] }}</small></span>
      </a>
      <a v-for="record in records" :key="record.doctype + ':' + record.name" class="ticket-record" :href="deskRoute(record.doctype, record.name)">
        <FeatherIcon name="link" /><span><strong>{{ linkedTitle(record.doctype, record.name) }}</strong><small>{{ record.doctype }}</small></span>
      </a>
    </section>
    <section aria-label="History">
      <h3>History</h3>
      <ul class="ticket-more__history">
        <li v-for="(row, index) in history" :key="index"><span>{{ row.text }}</span><time>{{ dateTime(row.creation) }}</time></li>
        <li><span>{{ person(ticket.owner) }} opened this ticket<template v-if="ticket.came_from">, from <a class="v1-link" v-bind="ticketLink(ticket.came_from, isMobile)">{{ ticket.came_from }}</a></template></span><time>{{ dateTime(ticket.creation) }}</time></li>
      </ul>
    </section>
    <SplitTicketDialog v-if="splitting" v-model="splitting" :ticket="ticket" :entries="entries" :types="settings.types" @created="row => emit('split', row)" />
  </div>
</template>

<style scoped>
section { display:flex; flex-direction:column; align-items:flex-start; gap:10px; padding:16px; border-bottom:1px solid var(--relay-stroke); color:var(--relay-ink); font-size:13px; line-height:20px; overflow-wrap:anywhere; }
section:last-of-type { border-bottom:0; }
h3, label, dt, .ticket-more__tags :deep(label) { color:var(--relay-ink-3); font-size:12px; font-weight:600; }
section p { white-space:pre-wrap; }
label { display:flex; flex-direction:column; gap:6px; width:100%; }
label .page-select { width:100%; max-width:none; height:32px; font-weight:400; }
.ticket-more__tags { width:100%; }
.ticket-more__actions { display:flex; flex-wrap:wrap; gap:8px; }
.ticket-more__actions a { text-decoration:none; }
.ticket-record { display:flex; align-items:center; gap:10px; width:calc(100% + 16px); min-height:40px; min-width:0; margin:-4px -8px; padding:2px 8px; border-radius:6px; color:var(--relay-ink-3); text-decoration:none; }
.ticket-record > :deep(svg) { flex:none; }
.ticket-record > span { display:flex; flex:1; flex-direction:column; min-width:0; }
.ticket-record strong { color:var(--relay-ink); font-weight:500; line-height:18px; }
.ticket-record small { font-size:12px; }
.ticket-record:hover { background:var(--relay-hover); }
.ticket-record:focus-visible { outline:2px solid var(--relay-accent); outline-offset:-2px; }
.ticket-more__ai { display:flex; align-items:center; gap:10px; width:100%; }
.ticket-more__ai > span { flex:1; min-width:0; }
.ticket-more__history { display:flex; flex-direction:column; gap:8px; width:100%; }
.ticket-more__history li { display:flex; justify-content:space-between; gap:12px; }
.ticket-more__history time { flex:none; color:var(--relay-ink-3); font-size:12px; }
.ticket-more__history a { min-height:0; }
dl { display:flex; flex-direction:column; gap:8px; width:100%; margin:0; }
dl > div { display:flex; justify-content:space-between; gap:16px; }
dd { margin:0; text-align:right; }
@media (max-width:768px) { label .page-select { height:44px; font-size:16px; } }
</style>
