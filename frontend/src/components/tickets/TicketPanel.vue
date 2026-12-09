<script setup>
import { computed, defineAsyncComponent, ref, watch } from 'vue'
import { Avatar, Badge, Button, ErrorMessage, FeatherIcon, FormControl, toast } from '@relay/ui'
import UserAvatar from '../UserAvatar.vue'
import ChoiceField from '../fields/ChoiceField.vue'
import SidePanel from '../shell/SidePanel.vue'
import TicketDiscussion from '../TicketDiscussion.vue'
import TicketResponseDialog from './TicketResponseDialog.vue'
import { coreApi } from '../../services/coreApi'
import { linkedTitle } from '../../services/linkedTitle'
import { recordTitle } from '../../services/recordTitle'
import { colleagueRequest, distinctPeople } from '../../services/ticketForm'
import { aiReplyAction, linkedRecords, nextStep, ticketAiReplyStore } from '../../services/ticketPanel'
import { isClosed, pickerOptions, statusLook } from '../../services/ticketSettings'
import { dateTime } from '../relativeTime'

// A ticket beside its list: its summary, the next step, the records and messages once, and the actions in the footer.
const props = defineProps({ ticket: Object, settings: Object, busy: Boolean, aiEnabled: Boolean, error: String })
const emit = defineEmits(['update', 'close', 'refresh'])
const AiReplyDialog = defineAsyncComponent(() => import('../messages/AiReplyDialog.vue'))
const contactLinks = ref([]), responding = ref(false), aiReplying = ref(false), discussion = ref(null)
const aiReply = ticketAiReplyStore(coreApi)
const aiAction = computed(() => aiReplyAction({ ticket: props.ticket, aiEnabled: props.aiEnabled,
  availability: aiReply.availability.value, error: aiReply.error.value }))
const title = computed(() => recordTitle(props.ticket, 'Ticket'))
const statusOptions = computed(() => pickerOptions(props.settings.statuses))
const look = computed(() => statusLook(props.settings, props.ticket))
const closed = computed(() => isClosed(props.settings, props.ticket))
const records = computed(() => linkedRecords(props.ticket, contactLinks.value))
const aiShown = computed(() => Boolean(props.aiEnabled && props.ticket.conversation_key && props.ticket.company))
const step = computed(() => nextStep(props.settings, props.ticket, aiShown.value))
const customer = computed(() => props.ticket.contact_title || linkedTitle('Relay Contact', props.ticket.contact, 'Contact'))
const chatHref = computed(() => props.ticket.messages?.length ? '#/messages?message=' + encodeURIComponent(props.ticket.messages[0].message) : '')
const staffTookOver = computed(() => props.ticket.ai_disabled && props.ticket.ownership_actor && props.ticket.ownership_actor !== 'Administrator')
const ownerField = computed(() => ({ label: '', placeholder: linkedTitle('User', props.ticket.assigned_to, 'Search colleagues…'), readOnly: props.busy,
  search: async (query, signal) => distinctPeople(await coreApi(...colleagueRequest(props.ticket.contact, query), false, { signal })) }))
const deskRoute = (doctype, name) => '/app/' + encodeURIComponent(doctype.toLowerCase().replaceAll(' ', '-')) + '/' + encodeURIComponent(name)

// The contact's linked business records; a contact the user cannot read shows none.
watch(() => props.ticket.contact_person, async person => {
  contactLinks.value = []
  if (!person) return
  try {
    const details = await coreApi('api.contact_details', { contact: person })
    if (person === props.ticket.contact_person) contactLinks.value = details.links
  } catch { contactLinks.value = [] }
}, { immediate: true })
watch(() => [props.ticket.name, props.ticket.contact, props.ticket.can_edit, props.aiEnabled],
  () => aiReply.check(props.ticket, props.aiEnabled), { immediate: true })
function aiSent() {
  toast('Sent to the AI. It replies in the chat.')
  discussion.value?.load()
  emit('refresh')
}
</script>

<template>
  <SidePanel :title="title" label="Ticket" class="ticket-panel" @close="emit('close')">
    <template #title>
      <div class="ticket-panel__heading">
        <h2 :title="title">{{ title }}</h2>
        <p>{{ ticket.name }} · {{ ticket.ticket_type || 'No type' }}</p>
      </div>
    </template>
    <template #actions><Badge :label="look.label" :theme="look.theme" /></template>

    <div class="ticket-panel__body" :aria-busy="busy">
      <ErrorMessage v-if="error" :message="error" />

      <div class="ticket-panel__customer">
        <Avatar :label="ticket.contact ? customer : ''" />
        <div class="ticket-panel__who">
          <b>{{ ticket.contact ? customer : 'No contact' }}</b>
          <small v-if="ticket.business_name">{{ ticket.business_doctype }} · {{ linkedTitle(ticket.business_doctype, ticket.business_name) }}</small>
          <small v-else>Not linked to a record</small>
        </div>
        <a v-if="chatHref" class="relay-button relay-button--outline" :href="chatHref"><FeatherIcon name="message-circle" /><span class="relay-button__label">Open chat</span></a>
      </div>

      <div class="ticket-panel__props">
        <div class="panel-field">
          <label>Status</label>
          <FormControl v-if="ticket.can_edit" type="select" :model-value="ticket.ticket_status" aria-label="Status" :options="statusOptions" :disabled="busy" @update:model-value="status => status !== ticket.ticket_status && emit('update', 'update_status', { status })" />
          <Badge v-else :label="look.label" :theme="look.theme" />
        </div>
        <div class="panel-field">
          <label>Assigned to</label>
          <ChoiceField v-if="ticket.can_assign && (ticket.contact || !ticket.messages?.length)" :model-value="''" :field="ownerField" @update:model-value="user => user && emit('update', 'assign', { user })" />
          <span v-else class="ticket-assignee" :class="{ 'ticket-unassigned': !ticket.assigned_to }"><UserAvatar v-if="ticket.assigned_to" :user="ticket.assigned_to" :label="linkedTitle('User', ticket.assigned_to)" size="sm" />{{ linkedTitle('User', ticket.assigned_to, 'Unassigned') }}</span>
        </div>
      </div>

      <section v-if="ticket.brief || step || aiShown" class="ticket-panel__summary" aria-label="Summary">
        <h3 v-if="ticket.brief"><FeatherIcon name="sparkles" />Summary</h3>
        <p v-if="ticket.brief" class="ticket-panel__brief">{{ ticket.brief }}</p>
        <p v-if="step" class="ticket-panel__step"><b>Next step</b>{{ step }}</p>
        <div v-if="aiShown" class="ticket-panel__ai">
          <Badge :label="ticket.ai_disabled ? (staffTookOver ? 'Staff took over' : 'AI stopped') : 'AI active'" :theme="ticket.ai_disabled ? 'gray' : 'green'" />
          <Button v-if="ticket.can_take_over && !staffTookOver" variant="outline" size="xs" label="Take over" :disabled="busy" @click="emit('update', 'claim')" />
          <Button v-if="ticket.can_resume" variant="outline" size="xs" label="Resume AI" :disabled="busy" @click="emit('update', 'resume_ai')" />
          <small v-if="staffTookOver">{{ linkedTitle('User', ticket.ownership_actor, 'Staff') }} took over · {{ dateTime(ticket.ownership_at) }}</small>
        </div>
        <a v-for="draft in ticket.linked_drafts" :key="draft.doctype + ':' + draft.name" class="v1-link" :href="deskRoute(draft.doctype, draft.name)">
          Review {{ draft.doctype }} · {{ linkedTitle(draft.doctype, draft.name) }} · {{ ['Draft', 'Submitted', 'Cancelled'][draft.docstatus] }}
        </a>
      </section>

      <section class="panel-field" aria-label="Linked records">
        <h3>Linked records</h3>
        <p v-if="!records.length" class="ticket-panel__muted">None</p>
        <a v-for="record in records" :key="record.doctype + ':' + record.name" class="ticket-panel__record" :href="deskRoute(record.doctype, record.name)">
          <FeatherIcon name="link" /><span><b>{{ linkedTitle(record.doctype, record.name) }}</b><small>{{ record.doctype }}</small></span>
        </a>
      </section>

      <section v-if="ticket.messages?.length" class="panel-field" aria-label="Linked messages">
        <h3>Messages · {{ ticket.messages.length }}</h3>
        <ol class="ticket-panel__timeline">
          <li v-for="message in ticket.messages" :key="message.message" :class="message.direction === 'Incoming' ? 'is-in' : 'is-out'">
            <a :href="'#/messages?message=' + encodeURIComponent(message.message)">{{ message.content || 'Attachment or message without text' }}</a>
            <small>{{ message.direction === 'Incoming' ? customer : 'Reply' }}<template v-if="message.creation"> · {{ dateTime(message.creation) }}</template></small>
          </li>
        </ol>
      </section>

      <p class="ticket-panel__muted">
        Opened {{ dateTime(ticket.creation) }} by {{ linkedTitle('User', ticket.owner, ticket.owner || 'Unknown') }}
        <template v-if="ticket.mentions?.length"> · Mentioned <template v-for="(user, index) in ticket.mentions" :key="user">{{ index ? ', ' : '' }}{{ linkedTitle('User', user) }}</template></template>
      </p>

      <TicketDiscussion v-if="ticket.messages" ref="discussion" :ticket="ticket" />
      <TicketResponseDialog v-if="responding" v-model="responding" :ticket="ticket" />
      <AiReplyDialog v-if="aiReplying" v-model="aiReplying" :contact="ticket.contact" :window-open="!!aiReply.availability.value?.window_open"
        :business-doctype="ticket.business_doctype" :business-name="ticket.business_name" :ticket="ticket.name" @sent="aiSent" />
    </div>

    <template v-if="ticket.can_edit && (ticket.messages?.length || !closed)" #footer>
      <Button v-if="ticket.messages?.length" label="Reply on WhatsApp" variant="solid" icon-left="message-circle" :disabled="busy" @click="responding = true" />
      <Button v-if="aiAction" label="Reply with AI" variant="outline" icon-left="sparkles" :disabled="busy || aiAction.disabled" :title="aiAction.title"
        :aria-description="aiAction.disabled ? aiAction.title : undefined" @click="aiReplying = true" />
      <Button v-if="!closed" label="Close ticket" variant="outline" icon-left="check" :disabled="busy" @click="emit('update', 'close_and_release')" />
    </template>
  </SidePanel>
</template>

<style scoped>
.ticket-panel__heading { flex:1; min-width:0; }
.ticket-panel__heading p { color:var(--relay-ink-soft); font-size:12px; }
.ticket-panel__body { display:flex; flex-direction:column; gap:16px; overflow-wrap:anywhere; }
.ticket-panel__customer { display:flex; align-items:center; gap:10px; }
.ticket-panel__who { flex:1; min-width:0; display:flex; flex-direction:column; }
.ticket-panel__who b { overflow:hidden; font-weight:600; text-overflow:ellipsis; white-space:nowrap; }
.ticket-panel__who small { overflow:hidden; color:var(--relay-ink-soft); font-size:12px; text-overflow:ellipsis; white-space:nowrap; }
.ticket-panel__customer a { flex:none; text-decoration:none; }
.ticket-panel__props { display:grid; grid-template-columns:repeat(2, minmax(0, 1fr)); gap:12px; }
.ticket-panel__summary { display:flex; flex-direction:column; gap:8px; padding:12px 14px; border:1px solid var(--outline-blue-1); border-radius:10px; background:var(--surface-blue-1); }
.ticket-panel__summary h3 { display:flex; align-items:center; gap:6px; color:var(--relay-accent-text); font-size:12px; font-weight:600; }
.ticket-panel__brief { white-space:pre-wrap; color:var(--relay-ink); font-size:13.5px; line-height:1.5; }
.ticket-panel__step { display:flex; gap:8px; padding:8px 10px; border-radius:8px; background:var(--relay-layer); color:var(--relay-ink-2); font-size:13px; }
.ticket-panel__step b { flex:none; color:var(--relay-ink); font-weight:600; }
.ticket-panel__ai { display:flex; flex-wrap:wrap; align-items:center; gap:8px; }
.ticket-panel__ai small { color:var(--relay-ink-3); font-size:12px; }
.ticket-panel__record { display:flex; align-items:center; gap:10px; min-height:40px; padding:6px 10px; border:1px solid var(--relay-stroke); border-radius:8px; color:var(--relay-ink-3); text-decoration:none; }
.ticket-panel__record:hover { background:var(--relay-hover); }
.ticket-panel__record span { display:flex; flex-direction:column; min-width:0; }
.ticket-panel__record b { overflow:hidden; color:var(--relay-ink); font-weight:500; text-overflow:ellipsis; white-space:nowrap; }
.ticket-panel__record small { color:var(--relay-ink-soft); font-size:12px; }
.ticket-panel__timeline { display:flex; flex-direction:column; gap:10px; max-height:320px; overflow:auto; }
.ticket-panel__timeline li { display:flex; flex-direction:column; gap:3px; max-width:88%; }
.ticket-panel__timeline li.is-out { align-self:flex-end; align-items:flex-end; }
.ticket-panel__timeline a { display:block; padding:8px 12px; border-radius:12px 12px 12px 4px; background:var(--relay-bubble-in); color:var(--relay-ink); font-size:13px; line-height:1.45; white-space:pre-wrap; }
.ticket-panel__timeline li.is-out a { border-radius:12px 12px 4px 12px; background:var(--relay-accent-soft); }
.ticket-panel__timeline small { color:var(--relay-ink-soft); font-size:11.5px; }
.ticket-panel__muted { color:var(--relay-ink-soft); font-size:12.5px; }
.ticket-unassigned { color:var(--relay-ink-soft); }
</style>
