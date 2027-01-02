<script>
import { defineAsyncComponent } from 'vue'
const AiReplyDialog = defineAsyncComponent(() => import('../messages/AiReplyDialog.vue'))
</script>

<script setup>
import { computed, ref, watch } from 'vue'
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
import { aiReplyAction, linkedRecords, nextStep, ticketAiReplyStore, ticketChannel, ticketGroupBreadcrumb } from '../../services/ticketPanel'
import { isClosed, pickerOptions, statusLook } from '../../services/ticketSettings'
import { useMobileLayout } from '../../composables/useMobileLayout'
import { dateTime } from '../relativeTime'

// Ticket detail view: supports both full-height Split-View embedded mode and SidePanel drawer mode.
const props = defineProps({
  ticket: Object,
  settings: Object,
  busy: Boolean,
  aiEnabled: Boolean,
  error: String,
  embedded: Boolean,
  groupFields: { type: Array, default: () => [] },
})
const emit = defineEmits(['update', 'close', 'refresh'])

const contactLinks = ref([])
const responseChat = ref(null)
const responding = ref(false)
const aiReplying = ref(false)
const discussion = ref(null)
const activeTab = ref('conversation')
const isMobile = useMobileLayout()
const aiReply = ticketAiReplyStore(coreApi)
let channelGeneration = 0

const aiAction = computed(() => aiReplyAction({
  ticket: props.ticket,
  aiEnabled: props.aiEnabled,
  availability: aiReply.availability.value,
  error: aiReply.error.value,
}))
const title = computed(() => recordTitle(props.ticket, 'Ticket'))
const statusOptions = computed(() => pickerOptions(props.settings.statuses))
const look = computed(() => statusLook(props.settings, props.ticket))
const closed = computed(() => isClosed(props.settings, props.ticket))
const firstOpenStatus = computed(() => props.settings.statuses.find(row => row.state === 'Open')?.name || '')
const records = computed(() => linkedRecords(props.ticket, contactLinks.value))
const aiShown = computed(() => Boolean(props.aiEnabled && props.ticket.conversation_key && props.ticket.company))
// What an AI or a colleague wrote as needed; the summary may be empty, or older than this.
const need = computed(() => props.ticket.need && props.ticket.need !== props.ticket.brief ? props.ticket.need : '')
const step = computed(() => nextStep(props.settings, props.ticket, aiShown.value))
const customer = computed(() => props.ticket.contact_title || linkedTitle('Relay Contact', props.ticket.contact, 'Contact'))
const chatHref = computed(() => props.ticket.messages?.length ? '#/messages?message=' + encodeURIComponent(props.ticket.messages[0].message) : '')
const staffTookOver = computed(() => props.ticket.ai_disabled && props.ticket.ownership_actor && props.ticket.ownership_actor !== 'Administrator')
const channelMeta = computed(() => ticketChannel(props.ticket, responseChat.value))
const groupBreadcrumb = computed(() => ticketGroupBreadcrumb(props.ticket, props.groupFields))
const ticketTypeLabel = computed(() => props.settings.types.find(row => row.name === props.ticket.ticket_type)?.label || props.ticket.ticket_type || '')
const ownerField = computed(() => ({
  label: '',
  placeholder: linkedTitle('User', props.ticket.assigned_to, 'Unassigned — search…'),
  readOnly: props.busy,
  search: async (query, signal) => distinctPeople(await coreApi(...colleagueRequest(props.ticket.contact, query), false, { signal })),
}))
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

// Detect the ticket's exact channel provider (WhatsApp / Email / Telegram) for channel-matched reply controls.
watch(() => [props.ticket.name, props.ticket.messages?.length, props.ticket.can_edit], async ([name, count, canEdit]) => {
  const req = ++channelGeneration
  responseChat.value = null
  if (!name || !count || !canEdit) return
  try {
    const info = await coreApi('ticket_responses.options', { name })
    if (req === channelGeneration) responseChat.value = info
  } catch {
    if (req === channelGeneration) responseChat.value = null
  }
}, { immediate: true })

watch(() => props.ticket.name, () => { activeTab.value = 'conversation' })

watch(() => [props.ticket.name, props.ticket.contact, props.ticket.can_edit, props.aiEnabled],
  () => aiReply.check(props.ticket, props.aiEnabled), { immediate: true })

function responseSent() {
  discussion.value?.load()
  emit('refresh')
}

function aiSent() {
  toast('Sent to the AI. It replies in the chat.')
  discussion.value?.load()
  emit('refresh')
}
</script>

<template>
  <component :is="embedded ? 'section' : SidePanel" :title="title" label="Ticket"
    :class="embedded ? 'ticket-detail' : 'ticket-panel'" :aria-label="embedded ? `Ticket ${ticket.name}` : undefined"
    @close="emit('close')">
    <template v-if="!embedded" #title>
      <div class="ticket-panel__heading">
        <h2 :title="title">{{ title }}</h2>
        <p>{{ ticket.name }} · {{ ticketTypeLabel || 'No type' }}</p>
      </div>
    </template>
    <template v-if="!embedded" #actions>
      <Badge :label="look.label" :theme="look.theme" />
    </template>

    <!-- Split-View Header -->
    <header v-if="embedded" class="ticket-detail__header">
      <div class="ticket-detail__header-top">
        <button type="button" class="ticket-detail__back hit-zone" aria-label="Back to ticket queue" @click="emit('close')">
          <FeatherIcon name="arrow-left" :size="18" />
        </button>
        <div class="ticket-detail__eyebrow">
          <span class="ticket-detail__id">{{ ticket.name }}</span>
          <span v-if="channelMeta.badge" class="ticket-channel-badge" :class="'is-' + channelMeta.tone">
            <FeatherIcon :name="channelMeta.icon" :size="11" />
            <span>{{ channelMeta.badge }}</span>
          </span>
          <Badge v-if="ticketTypeLabel" class="ticket-detail__type-badge" :label="ticketTypeLabel" theme="gray" />
          <span v-if="groupBreadcrumb" class="ticket-detail__crumb" :title="groupBreadcrumb">{{ groupBreadcrumb }}</span>
        </div>
      </div>

      <div class="ticket-detail__header-actions">
        <a v-if="chatHref" class="relay-button relay-button--outline ticket-detail__chat-link hit-zone" :href="chatHref" aria-label="Open chat" title="Open chat">
          <FeatherIcon name="message-circle" :size="15" />
          <span class="relay-button__label">Open chat</span>
        </a>
        <Button v-if="ticket.can_edit && !closed" class="ticket-detail__resolve hit-zone" label="Resolve" variant="solid" theme="blue" icon-left="check"
          :disabled="busy" @click="emit('update', 'close_and_release')" />
        <Button v-else-if="ticket.can_edit && closed && firstOpenStatus" class="ticket-detail__resolve hit-zone" label="Reopen" variant="outline" icon-left="rotate-ccw"
          :disabled="busy" @click="emit('update', 'update_status', { status: firstOpenStatus })" />
        <Badge v-else :label="look.label" :theme="look.theme" />
      </div>

      <h2 class="ticket-detail__subject" :title="title">{{ title }}</h2>
      <div v-if="isMobile && (ticketTypeLabel || groupBreadcrumb)" class="ticket-detail__mobile-sub">
        <Badge v-if="ticketTypeLabel" class="ticket-detail__mobile-type" :label="ticketTypeLabel" theme="gray" />
        <span v-if="groupBreadcrumb" class="ticket-detail__mobile-crumb" :title="groupBreadcrumb">{{ groupBreadcrumb }}</span>
      </div>
    </header>

    <!-- Embedded Scrollable Content Wrapper (display: contents on desktop; unified scroll area on mobile) -->
    <div :class="embedded ? 'ticket-detail__content' : 'ticket-panel__content'">
      <!-- Inline Metadata Control Strip (Embedded Split-View) -->
      <div v-if="embedded" class="ticket-detail__meta-strip" :aria-busy="busy">
        <div class="ticket-meta-field">
          <label>Status</label>
          <FormControl v-if="ticket.can_edit" type="select" :model-value="ticket.ticket_status" aria-label="Status"
            :options="statusOptions" :disabled="busy"
            @update:model-value="status => status !== ticket.ticket_status && emit('update', 'update_status', { status })" />
          <Badge v-else :label="look.label" :theme="look.theme" />
        </div>
        <div class="ticket-meta-field">
          <label>Assignee</label>
          <div v-if="ticket.can_assign && (ticket.contact || !ticket.messages?.length)" class="ticket-assignee-edit">
            <ChoiceField :model-value="''" :field="ownerField" @update:model-value="user => user && emit('update', 'assign', { user })" />
            <button v-if="ticket.assigned_to" type="button" class="ticket-unassign-btn hit-zone" title="Unassign" aria-label="Remove assignee"
              :disabled="busy" @click="emit('update', 'assign', { user: '' })">
              <FeatherIcon name="x" :size="13" />
            </button>
          </div>
          <span v-else class="ticket-assignee" :class="{ 'ticket-unassigned': !ticket.assigned_to }">
            <UserAvatar v-if="ticket.assigned_to" :user="ticket.assigned_to" :label="linkedTitle('User', ticket.assigned_to)" size="sm" />
            <span>{{ linkedTitle('User', ticket.assigned_to, 'Unassigned') }}</span>
          </span>
        </div>
        <div class="ticket-meta-field ticket-meta-field--customer">
          <label>Customer &amp; Record</label>
          <div class="ticket-meta-customer">
            <Avatar :label="ticket.contact ? customer : ''" size="sm" />
            <div class="ticket-meta-customer__text">
              <b :title="ticket.contact ? customer : 'No contact'">{{ ticket.contact ? customer : 'No contact' }}</b>
              <small v-if="ticket.business_name" :title="`${ticket.business_doctype} · ${linkedTitle(ticket.business_doctype, ticket.business_name)}`">
                {{ ticket.business_doctype }} · {{ linkedTitle(ticket.business_doctype, ticket.business_name) }}
              </small>
              <small v-else>Unlinked</small>
            </div>
          </div>
        </div>
      </div>

      <!-- AI Handoff Banner (only when AI summary/handoff state or linked drafts exist) -->
      <div v-if="embedded && (aiShown || ticket.linked_drafts?.length)" class="ticket-handoff-bar">
        <div v-if="aiShown" class="ticket-panel__ai">
          <span class="ticket-handoff-label"><FeatherIcon name="sparkles" :size="14" /><strong>AI Handoff</strong></span>
          <Badge :label="ticket.ai_disabled ? (staffTookOver ? 'Staff took over' : 'AI stopped') : 'AI active'" :theme="ticket.ai_disabled ? 'gray' : 'green'" />
          <Button v-if="ticket.can_take_over && !staffTookOver" class="hit-zone" variant="outline" size="xs" label="Take over" :disabled="busy" @click="emit('update', 'claim')" />
          <Button v-if="ticket.can_resume" class="hit-zone" variant="outline" size="xs" label="Resume AI" :disabled="busy" @click="emit('update', 'resume_ai')" />
          <small v-if="staffTookOver">{{ linkedTitle('User', ticket.ownership_actor, 'Staff') }} took over · {{ dateTime(ticket.ownership_at) }}</small>
        </div>
        <div v-if="ticket.linked_drafts?.length" class="ticket-draft-links">
          <a v-for="draft in ticket.linked_drafts" :key="draft.doctype + ':' + draft.name" class="ticket-draft-link hit-zone" :href="deskRoute(draft.doctype, draft.name)">
            <FeatherIcon name="file-text" :size="13" />
            <span>Review {{ draft.doctype }} · {{ linkedTitle(draft.doctype, draft.name) }} ({{ ['Draft', 'Submitted', 'Cancelled'][draft.docstatus] }})</span>
          </a>
        </div>
      </div>

      <!-- Embedded Section Tabs -->
      <div v-if="embedded" class="ticket-detail__tabs" role="tablist" aria-label="Ticket detail sections">
        <button type="button" role="tab" class="ticket-detail__tab hit-zone" :aria-selected="activeTab === 'conversation'" @click="activeTab = 'conversation'">
          <span>Conversation &amp; Notes</span>
          <span v-if="ticket.messages?.length" class="ticket-tab-count">{{ ticket.messages.length }}</span>
        </button>
        <button type="button" role="tab" class="ticket-detail__tab hit-zone" :aria-selected="activeTab === 'records'" @click="activeTab = 'records'">
          <span>Linked Records &amp; Info</span>
          <span v-if="records.length" class="ticket-tab-count">{{ records.length }}</span>
        </button>
      </div>

      <!-- Main Scrollable Body -->
      <div :class="embedded ? 'ticket-detail__body' : 'ticket-panel__body'" :aria-busy="busy">
      <ErrorMessage v-if="error" :message="error" />

      <!-- Non-embedded drawer layout header controls -->
      <template v-if="!embedded">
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
      </template>

      <!-- Conversation & Notes Tab (or full body when drawer) -->
      <template v-if="!embedded || activeTab === 'conversation'">
        <section v-if="ticket.brief || need || step || (!embedded && aiShown)" class="ticket-panel__summary" aria-label="Summary">
          <h3 v-if="ticket.brief"><FeatherIcon name="sparkles" :size="13" />Summary</h3>
          <p v-if="ticket.brief" class="ticket-panel__brief">{{ ticket.brief }}</p>
          <p v-if="need" class="ticket-panel__step"><b>Needed</b><span>{{ need }}</span></p>
          <p v-if="step" class="ticket-panel__step"><b>Next step</b><span>{{ step }}</span></p>
          <div v-if="!embedded && aiShown" class="ticket-panel__ai">
            <Badge :label="ticket.ai_disabled ? (staffTookOver ? 'Staff took over' : 'AI stopped') : 'AI active'" :theme="ticket.ai_disabled ? 'gray' : 'green'" />
            <Button v-if="ticket.can_take_over && !staffTookOver" variant="outline" size="xs" label="Take over" :disabled="busy" @click="emit('update', 'claim')" />
            <Button v-if="ticket.can_resume" variant="outline" size="xs" label="Resume AI" :disabled="busy" @click="emit('update', 'resume_ai')" />
            <small v-if="staffTookOver">{{ linkedTitle('User', ticket.ownership_actor, 'Staff') }} took over · {{ dateTime(ticket.ownership_at) }}</small>
          </div>
          <template v-if="!embedded">
            <a v-for="draft in ticket.linked_drafts" :key="draft.doctype + ':' + draft.name" class="v1-link" :href="deskRoute(draft.doctype, draft.name)">
              Review {{ draft.doctype }} · {{ linkedTitle(draft.doctype, draft.name) }} · {{ ['Draft', 'Submitted', 'Cancelled'][draft.docstatus] }}
            </a>
          </template>
        </section>

        <section v-if="ticket.messages?.length" class="ticket-evidence" aria-label="Conversation evidence">
          <div class="ticket-section-head">
            <h3>Conversation Evidence</h3>
            <span class="ticket-section-meta">{{ ticket.messages.length }} {{ ticket.messages.length === 1 ? 'message' : 'messages' }}</span>
          </div>
          <ol class="ticket-panel__timeline">
            <li v-for="message in ticket.messages" :key="message.message" :class="message.direction === 'Incoming' ? 'is-in' : 'is-out'">
              <div class="ticket-bubble-meta">
                <span>{{ message.direction === 'Incoming' ? customer : 'Team Reply' }}</span>
                <time v-if="message.creation">{{ dateTime(message.creation) }}</time>
              </div>
              <a class="ticket-bubble" :href="'#/messages?message=' + encodeURIComponent(message.message)">
                {{ message.content || 'Attachment or message without text' }}
              </a>
            </li>
          </ol>
        </section>

        <TicketDiscussion v-if="ticket.messages" ref="discussion" :ticket="ticket" />
      </template>

      <!-- Linked Records & Audit Info (Tab 2 in embedded, or inline in drawer) -->
      <template v-if="!embedded || activeTab === 'records'">
        <section class="panel-field" aria-label="Linked records">
          <h3>Linked Business Records</h3>
          <p v-if="!records.length" class="ticket-panel__muted">No linked business records.</p>
          <div v-else class="ticket-records-grid">
            <a v-for="record in records" :key="record.doctype + ':' + record.name" class="ticket-panel__record" :href="deskRoute(record.doctype, record.name)">
              <span class="ticket-record-icon"><FeatherIcon name="link" :size="14" /></span>
              <span class="ticket-record-copy">
                <b>{{ linkedTitle(record.doctype, record.name) }}</b>
                <small>{{ record.doctype }} · {{ record.name }}</small>
              </span>
              <FeatherIcon name="external-link" :size="13" class="ticket-record-ext" />
            </a>
          </div>
        </section>

        <section v-if="embedded && ticket.linked_drafts?.length" class="panel-field" aria-label="Linked drafts">
          <h3>Linked Draft Documents</h3>
          <div class="ticket-records-grid">
            <a v-for="draft in ticket.linked_drafts" :key="draft.doctype + ':' + draft.name" class="ticket-panel__record" :href="deskRoute(draft.doctype, draft.name)">
              <span class="ticket-record-icon"><FeatherIcon name="file-text" :size="14" /></span>
              <span class="ticket-record-copy">
                <b>{{ linkedTitle(draft.doctype, draft.name) }}</b>
                <small>{{ draft.doctype }} · {{ ['Draft', 'Submitted', 'Cancelled'][draft.docstatus] }}</small>
              </span>
              <FeatherIcon name="external-link" :size="13" class="ticket-record-ext" />
            </a>
          </div>
        </section>

        <p class="ticket-panel__muted">
          Opened {{ dateTime(ticket.creation) }} by {{ linkedTitle('User', ticket.owner, ticket.owner || 'Unknown') }}
          <template v-if="ticket.mentions?.length"> · Mentioned <template v-for="(user, index) in ticket.mentions" :key="user">{{ index ? ', ' : '' }}{{ linkedTitle('User', user) }}</template></template>
        </p>
      </template>

      <TicketResponseDialog v-if="responding" v-model="responding" :ticket="ticket" @sent="responseSent" />
      <AiReplyDialog v-if="aiReplying" v-model="aiReplying" :contact="ticket.contact" :window-open="!!aiReply.availability.value?.window_open"
        :business-doctype="ticket.business_doctype" :business-name="ticket.business_name" :ticket="ticket.name" @sent="aiSent" />
      </div>
    </div>

    <!-- Embedded Action Footer -->
    <footer v-if="embedded && ticket.can_edit && (ticket.messages?.length || !closed)" class="ticket-detail__footer">
      <div class="ticket-detail__footer-left">
        <Button v-if="ticket.messages?.length" :label="channelMeta.label" :class="['ticket-reply-btn', 'is-' + channelMeta.tone]"
          variant="solid" :icon-left="channelMeta.icon" :disabled="busy" @click="responding = true" />
        <Button v-if="aiAction" class="ticket-ai-btn" :label="isMobile ? 'AI' : 'Reply with AI'" variant="outline" icon-left="sparkles" :disabled="busy || aiAction.disabled" :title="aiAction.title"
          :aria-label="aiAction.disabled ? aiAction.title : 'Reply with AI'" :aria-description="aiAction.disabled ? aiAction.title : undefined" @click="aiReplying = true" />
      </div>
      <Button v-if="!closed" class="ticket-detail__close-btn" label="Close ticket" variant="outline" icon-left="check" :disabled="busy" @click="emit('update', 'close_and_release')" />
    </footer>

    <!-- Drawer Action Footer -->
    <template v-if="!embedded && ticket.can_edit && (ticket.messages?.length || !closed)" #footer>
      <Button v-if="ticket.messages?.length" :label="channelMeta.label" :class="['ticket-reply-btn', 'is-' + channelMeta.tone]"
        variant="solid" :icon-left="channelMeta.icon" :disabled="busy" @click="responding = true" />
      <Button v-if="aiAction" label="Reply with AI" variant="outline" icon-left="sparkles" :disabled="busy || aiAction.disabled" :title="aiAction.title"
        :aria-description="aiAction.disabled ? aiAction.title : undefined" @click="aiReplying = true" />
      <Button v-if="!closed" label="Close ticket" variant="outline" icon-left="check" :disabled="busy" @click="emit('update', 'close_and_release')" />
    </template>
  </component>
</template>

<style scoped>
.ticket-detail { display:flex; flex-direction:column; flex:1 1 0%; min-width:0; min-height:0; height:100%; background:var(--relay-layer); overflow:hidden; }
.ticket-detail__content, .ticket-panel__content { display:contents; }
.ticket-detail__header { display:grid; grid-template-columns:minmax(0, 1fr) auto; align-items:center; gap:3px 12px; padding:12px 18px; border-bottom:1px solid var(--relay-stroke); background:var(--relay-layer); flex-shrink:0; }
.ticket-detail__header-top { grid-column:1; grid-row:1; display:flex; align-items:center; gap:8px; min-width:0; }
.ticket-detail__back { display:none; align-items:center; justify-content:center; width:32px; height:32px; border-radius:7px; color:var(--relay-ink-2); flex-shrink:0; }
.ticket-detail__back:hover { background:var(--relay-hover); color:var(--relay-ink); }
.ticket-detail__eyebrow { display:flex; align-items:center; flex-wrap:wrap; gap:6px; min-width:0; }
.ticket-detail__id { font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; font-size:11.5px; font-weight:600; color:var(--relay-ink-3); white-space:nowrap; }
.ticket-detail__crumb { display:inline-block; font-size:11.5px; color:var(--relay-ink-soft); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; max-width:260px; }
.ticket-detail__subject { grid-column:1; grid-row:2; margin:0; font-size:15px; font-weight:600; color:var(--relay-ink); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; min-width:0; }
.ticket-detail__mobile-sub { display:none; }
.ticket-detail__header-actions { grid-column:2; grid-row:1 / 3; display:flex; align-items:center; gap:8px; flex-shrink:0; }
.ticket-detail__chat-link { text-decoration:none; }

.ticket-channel-badge { display:inline-flex; align-items:center; gap:4px; height:20px; padding:0 7px; border-radius:999px; font-size:11px; font-weight:600; white-space:nowrap; }
.ticket-channel-badge.is-wa { background:var(--surface-green-1); color:var(--relay-whatsapp); }
.ticket-channel-badge.is-email { background:var(--surface-blue-1); color:var(--relay-accent-text); }
.ticket-channel-badge.is-tg { background:color-mix(in srgb, var(--relay-telegram) 14%, transparent); color:var(--relay-telegram); }
.ticket-channel-badge.is-default { background:var(--surface-gray-2); color:var(--relay-ink-2); }

.ticket-detail__meta-strip { display:grid; grid-template-columns:minmax(140px, 0.85fr) minmax(170px, 1fr) minmax(180px, 1.15fr); gap:12px; padding:10px 18px; border-bottom:1px solid var(--relay-stroke); background:var(--relay-panel); flex-shrink:0; align-items:end; }
.ticket-meta-field { display:flex; flex-direction:column; gap:4px; min-width:0; }
.ticket-meta-field > label { font-size:11px; font-weight:600; text-transform:uppercase; letter-spacing:.03em; color:var(--relay-ink-soft); }
.ticket-meta-field > :deep(.relay-badge),
.panel-field > :deep(.relay-badge) { align-self:flex-start; }
.ticket-meta-field :deep(.relay-select-label),
.ticket-panel__props :deep(.relay-select-label) { display:flex; align-items:center; }
.ticket-assignee-edit { display:flex; align-items:center; gap:4px; min-width:0; }
.ticket-assignee-edit > :first-child { flex:1; min-width:0; }
.ticket-unassign-btn { display:inline-flex; align-items:center; justify-content:center; width:28px; height:28px; border-radius:6px; border:1px solid var(--relay-stroke); color:var(--relay-ink-3); background:var(--relay-layer); flex-shrink:0; }
.ticket-unassign-btn:hover:not(:disabled) { background:var(--relay-hover); color:var(--relay-ink); }
.ticket-meta-customer { display:flex; align-items:center; gap:8px; min-width:0; min-height:32px; }
.ticket-meta-customer__text { display:flex; flex-direction:column; min-width:0; }
.ticket-meta-customer__text b { font-size:12.5px; font-weight:600; color:var(--relay-ink); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.ticket-meta-customer__text small { font-size:11.5px; color:var(--relay-ink-soft); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }

.ticket-handoff-bar { display:flex; flex-direction:column; gap:6px; padding:8px 18px; background:var(--surface-blue-1); border-bottom:1px solid var(--outline-blue-1); flex-shrink:0; }
.ticket-handoff-label { display:inline-flex; align-items:center; gap:5px; font-size:12px; color:var(--relay-accent-text); }
.ticket-draft-links { display:flex; flex-wrap:wrap; gap:8px; }
.ticket-draft-link { display:inline-flex; align-items:center; gap:5px; font-size:12px; font-weight:500; color:var(--relay-accent-text); text-decoration:none; }
.ticket-draft-link:hover { text-decoration:underline; }

.ticket-detail__tabs { display:flex; align-items:center; gap:4px; padding:0 18px; border-bottom:1px solid var(--relay-stroke); background:var(--relay-layer); flex-shrink:0; overflow-x:auto; scrollbar-width:none; }
.ticket-detail__tabs::-webkit-scrollbar { display:none; }
.ticket-detail__tab { display:inline-flex; align-items:center; gap:6px; height:36px; padding:0 10px; border-bottom:2px solid transparent; font-size:12.5px; font-weight:500; color:var(--relay-ink-3); white-space:nowrap; flex-shrink:0; transition:color .14s ease, border-color .14s ease; }
.ticket-detail__tab:hover { color:var(--relay-ink); }
.ticket-detail__tab[aria-selected=true] { color:var(--relay-accent-text); border-bottom-color:var(--relay-accent); font-weight:600; }
.ticket-tab-count { display:inline-flex; align-items:center; justify-content:center; min-width:18px; height:18px; padding:0 5px; border-radius:999px; background:var(--surface-gray-2); color:var(--relay-ink-2); font-size:11px; font-variant-numeric:tabular-nums; }

.ticket-detail__body { flex:1 1 0%; min-height:0; overflow-y:auto; padding:16px 18px 24px; display:flex; flex-direction:column; gap:16px; overflow-wrap:anywhere; }
.ticket-detail__footer { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:8px; padding:12px 18px; border-top:1px solid var(--relay-stroke); background:var(--relay-layer); flex-shrink:0; }
.ticket-detail__footer-left { display:flex; flex-wrap:wrap; align-items:center; gap:8px; }

.ticket-reply-btn.is-wa { background:#16a34a; border-color:#16a34a; color:#fff; }
.ticket-reply-btn.is-wa:hover:not(:disabled) { background:#15803d; border-color:#15803d; }
.ticket-reply-btn.is-email { background:#2563eb; border-color:#2563eb; color:#fff; }
.ticket-reply-btn.is-email:hover:not(:disabled) { background:#1d4ed8; border-color:#1d4ed8; }
.ticket-reply-btn.is-tg { background:#0284c7; border-color:#0284c7; color:#fff; }
.ticket-reply-btn.is-tg:hover:not(:disabled) { background:#0369a1; border-color:#0369a1; }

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

.ticket-evidence { display:flex; flex-direction:column; gap:10px; }
.ticket-section-head { display:flex; align-items:center; justify-content:space-between; gap:8px; }
.ticket-section-head h3 { font-size:12.5px; font-weight:600; color:var(--relay-ink-2); }
.ticket-section-meta { font-size:11.5px; color:var(--relay-ink-soft); }
.ticket-panel__timeline { display:flex; flex-direction:column; gap:10px; list-style:none; margin:0; padding:0; }
.ticket-panel__timeline li { display:flex; flex-direction:column; gap:3px; max-width:85%; }
.ticket-panel__timeline li.is-out { align-self:flex-end; align-items:flex-end; }
.ticket-bubble-meta { display:flex; align-items:center; gap:6px; font-size:11.5px; color:var(--relay-ink-soft); }
.ticket-bubble-meta span { font-weight:600; color:var(--relay-ink-3); }
.ticket-bubble { display:block; padding:9px 12px; border-radius:12px 12px 12px 4px; background:var(--relay-bubble-in); color:var(--relay-ink); font-size:13px; line-height:1.48; white-space:pre-wrap; text-decoration:none; border:1px solid transparent; transition:border-color .14s ease; }
.ticket-bubble:hover { border-color:var(--relay-stroke-strong); }
.ticket-panel__timeline li.is-out .ticket-bubble { border-radius:12px 12px 4px 12px; background:var(--relay-accent-soft); border-color:var(--outline-blue-1); }

.ticket-records-grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(220px, 1fr)); gap:8px; }
.ticket-panel__record { display:flex; align-items:center; gap:10px; min-height:46px; padding:8px 10px; border:1px solid var(--relay-stroke); border-radius:8px; background:var(--relay-panel); color:var(--relay-ink-3); text-decoration:none; transition:background-color .14s ease, border-color .14s ease; }
.ticket-panel__record:hover { background:var(--relay-hover); border-color:var(--relay-stroke-strong); }
.ticket-record-icon { display:grid; place-items:center; width:28px; height:28px; border-radius:6px; background:var(--surface-gray-2); color:var(--relay-ink-2); flex-shrink:0; }
.ticket-record-copy { display:flex; flex-direction:column; min-width:0; flex:1; }
.ticket-record-copy b { overflow:hidden; color:var(--relay-ink); font-size:13px; font-weight:500; text-overflow:ellipsis; white-space:nowrap; }
.ticket-record-copy small { color:var(--relay-ink-soft); font-size:11.5px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.ticket-record-ext { flex-shrink:0; color:var(--relay-ink-soft); }

.ticket-panel__muted { color:var(--relay-ink-soft); font-size:12.5px; }
.ticket-assignee { display:inline-flex; align-items:center; gap:6px; min-height:32px; font-size:13px; color:var(--relay-ink); }
.ticket-unassigned { color:var(--relay-ink-soft); }

@media (max-width: 960px) {
  .ticket-detail__meta-strip { grid-template-columns:repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 820px) {
  .ticket-detail { padding:0 !important; overflow:hidden !important; }
  .ticket-detail__header { grid-template-columns:minmax(0, 1fr) auto; gap:6px 8px; padding:calc(8px + env(safe-area-inset-top)) 12px 10px; }
  .ticket-detail__header-top { grid-column:1; grid-row:1; gap:6px; }
  .ticket-detail__back { display:inline-flex; width:32px; height:32px; margin-left:-4px; }
  .ticket-detail__eyebrow { flex-wrap:nowrap; gap:5px; overflow:hidden; }
  .ticket-detail__type-badge,
  .ticket-detail__crumb { display:none; }
  .ticket-detail__header-actions { grid-column:2; grid-row:1; gap:6px; }
  .ticket-detail__chat-link { width:32px; height:32px; padding:0; justify-content:center; }
  .ticket-detail__chat-link .relay-button__label { display:none; }
  .ticket-detail__resolve { height:30px; padding:0 10px; font-size:12.5px; }
  .ticket-detail__subject { grid-column:1 / -1; grid-row:2; font-size:15px; line-height:1.3; white-space:normal; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; }
  .ticket-detail__mobile-sub { grid-column:1 / -1; grid-row:3; display:flex; align-items:center; gap:6px; min-width:0; }
  .ticket-detail__mobile-type { flex-shrink:0; max-width:50%; overflow:hidden; }
  .ticket-detail__mobile-type :deep(.p-tag-label) { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  .ticket-detail__mobile-crumb { display:block; flex:1; min-width:0; font-size:11.5px; color:var(--relay-ink-soft); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }

  .ticket-detail__content { display:flex; flex-direction:column; flex:1 1 0%; min-height:0; overflow-y:auto; -webkit-overflow-scrolling:touch; }
  .ticket-detail__meta-strip { grid-template-columns:repeat(2, minmax(0, 1fr)); padding:10px 12px; gap:8px 10px; align-items:end; }
  .ticket-meta-field--customer { grid-column:1 / -1; }
  .ticket-meta-field > label { font-size:10.5px; }
  .ticket-unassign-btn { width:30px; height:30px; }
  .ticket-handoff-bar { padding:8px 12px; }
  .ticket-detail__tabs { padding:0 12px; gap:6px; }
  .ticket-detail__tab { height:38px; padding:0 4px; gap:4px; font-size:12.5px; }
  .ticket-detail__body { flex:0 0 auto; min-height:auto; overflow:visible; padding:12px 12px 20px; gap:14px; }
  .ticket-panel__timeline li { max-width:92%; }
  .ticket-detail__footer { flex-wrap:nowrap; gap:8px; padding:8px 12px calc(8px + env(safe-area-inset-bottom)); }
  .ticket-detail__footer-left { flex:1; min-width:0; flex-wrap:nowrap; gap:8px; }
  .ticket-reply-btn { flex:1; min-width:0; }
  .ticket-ai-btn { flex-shrink:0; }
  .ticket-detail__close-btn { display:none; }
}
@media (max-width: 390px) {
  .ticket-detail__tabs { padding:0 10px; gap:4px; }
  .ticket-detail__tab { padding:0 3px; font-size:12px; }
}
</style>
