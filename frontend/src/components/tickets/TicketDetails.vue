<script setup>
import { computed, ref, watch } from 'vue'
import { Avatar, Button, FeatherIcon } from '@relay/ui'
import { coreApi } from '../../services/coreApi'
import { linkedTitle } from '../../services/linkedTitle'
import { linkedRecords } from '../../services/ticketPanel'
import { useMobileLayout } from '../../composables/useMobileLayout'
import { ticketLink } from '../../services/ticketRefs'
import TicketText from './TicketText.vue'
import { dateTime } from '../relativeTime'

// Everything about the ticket that is not the conversation: the customer, the summary, the AI and the linked records.
const props = defineProps({ ticket: { type: Object, required: true }, customer: String, chatHref: String, aiShown: Boolean, busy: Boolean })
const emit = defineEmits(['update'])
const contactLinks = ref([]), isMobile = useMobileLayout()
const records = computed(() => linkedRecords(props.ticket, contactLinks.value))
const staffTookOver = computed(() => props.ticket.ai_disabled && props.ticket.ownership_actor && props.ticket.ownership_actor !== 'Administrator')
const aiState = computed(() => !props.ticket.ai_disabled ? 'Replying to the customer' : staffTookOver.value
  ? `Stopped. ${linkedTitle('User', props.ticket.ownership_actor, 'Staff')} took over, ${dateTime(props.ticket.ownership_at)}` : 'Stopped')
const deskRoute = (doctype, name) => '/app/' + encodeURIComponent(doctype.toLowerCase().replaceAll(' ', '-')) + '/' + encodeURIComponent(name)
const person = user => linkedTitle('User', user, user || 'Unknown')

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
  <section aria-label="Customer">
    <h3>Customer</h3>
    <div class="ticket-customer">
      <Avatar :label="ticket.contact ? customer : ''" />
      <span><strong>{{ ticket.contact ? customer : 'No contact' }}</strong><small>{{ ticket.business_name ? linkedTitle(ticket.business_doctype, ticket.business_name) : 'Not linked to a record' }}</small></span>
    </div>
    <a v-if="chatHref" class="relay-button relay-button--outline" :href="chatHref"><FeatherIcon name="message-circle" /><span class="relay-button__label">Open chat</span></a>
  </section>
  <section v-if="ticket.brief" aria-label="Summary"><h3>Summary</h3><p class="ticket-brief"><TicketText :text="ticket.brief" /></p></section>
  <section v-if="aiShown" aria-label="AI in this chat">
    <h3>AI in this chat</h3>
    <div class="ticket-panel__ai">
      <span>{{ aiState }}</span>
      <Button v-if="ticket.can_resume" variant="outline" label="Resume AI" :disabled="busy" @click="emit('update', 'resume_ai')" />
      <Button v-else-if="ticket.can_take_over && !staffTookOver" variant="outline" label="Take over" :disabled="busy" @click="emit('update', 'claim')" />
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
  <section aria-label="About this ticket">
    <h3>About this ticket</h3>
    <dl>
      <div><dt>Number</dt><dd><a class="v1-link hit-zone" v-bind="ticketLink(ticket.name, isMobile)" title="Open in a new tab">{{ ticket.name }}</a></dd></div>
      <div><dt>Type</dt><dd>{{ ticket.ticket_type || 'No type' }}</dd></div>
      <div><dt>Opened</dt><dd>{{ dateTime(ticket.creation) }}</dd></div>
      <div><dt>Opened by</dt><dd>{{ person(ticket.owner) }}</dd></div>
      <div v-if="ticket.mentions?.length"><dt>Mentioned</dt><dd>{{ ticket.mentions.map(person).join(', ') }}</dd></div>
    </dl>
  </section>
</template>

<style scoped>
section { display:flex; flex-direction:column; align-items:flex-start; gap:8px; padding:14px 16px; border-bottom:1px solid var(--relay-stroke); overflow-wrap:anywhere; }
h3 { color:var(--relay-ink-3); font-size:12px; font-weight:600; }
a { text-decoration:none; }
.ticket-brief { color:var(--relay-ink); font-size:13px; line-height:1.55; white-space:pre-wrap; }
.ticket-customer, .ticket-record { display:flex; align-items:center; gap:10px; width:100%; min-width:0; }
.ticket-customer > span, .ticket-record > span { display:flex; flex:1; flex-direction:column; min-width:0; }
.ticket-customer strong, .ticket-record strong { color:var(--relay-ink); font-size:13px; font-weight:600; line-height:18px; }
.ticket-record strong { font-weight:500; }
small { color:var(--relay-ink-3); font-size:12px; }
.ticket-record { min-height:40px; margin:-2px -8px; padding:2px 8px; width:calc(100% + 16px); border-radius:6px; color:var(--relay-ink-3); }
.ticket-record:hover { background:var(--relay-hover); }
.ticket-record:focus-visible { outline:2px solid var(--relay-accent); outline-offset:-2px; }
.ticket-panel__ai { display:flex; align-items:center; gap:10px; width:100%; font-size:13px; }
.ticket-panel__ai > span { flex:1; min-width:0; color:var(--relay-ink-2); }
dl { display:flex; flex-direction:column; gap:6px; width:100%; margin:0; font-size:13px; }
dl > div { display:flex; justify-content:space-between; gap:16px; }
dt { flex:none; color:var(--relay-ink-3); }
dd a.v1-link { min-height:0; padding:0; }
dd { min-width:0; margin:0; color:var(--relay-ink); text-align:right; }
</style>
