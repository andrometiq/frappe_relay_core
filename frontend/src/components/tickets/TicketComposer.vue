<script setup>
import { computed, defineAsyncComponent, nextTick, ref, watch } from 'vue'
import { Button, ErrorMessage, FeatherIcon, toast } from '@relay/ui'
import ComposerTabs from '../messages/ComposerTabs.vue'
import TemplateFields from '../messages/TemplateFields.vue'
import MentionText from './MentionText.vue'
import { coreApi } from '../../services/coreApi'
import { stableSubmission } from '../../services/submission'
import { useApprovedTemplates } from '../../composables/useApprovedTemplates'
import { useMobileLayout } from '../../composables/useMobileLayout'
import { useNoteTickets } from '../../composables/useNoteTickets'
import { useStoredDraft } from '../../composables/useStoredDraft'
import { templateParameterDescriptors } from '../../services/templateParameters'
import { colleagueRequest, mentionedUsers } from '../../services/ticketForm'
import { aiReplyAction, ticketAiReplyStore } from '../../services/ticketPanel'
import { closedWindow, isDone, responseBlocked, responseData, responseNotice } from '../../services/ticketResponse'

// Writes on an open ticket without a dialog: a reply on the ticket's own chat and channel, an internal note, or an approved
// template. Mount it once per ticket; drafts are kept per ticket.
const props = defineProps({ ticket: { type: Object, required: true }, customer: String, newest: String, notes: { type: Object, required: true }, aiEnabled: Boolean, aiReplying: Boolean, busy: Boolean })
const emit = defineEmits(['sent', 'noted', 'take-over'])
const AiReplyDialog = defineAsyncComponent(() => import('../messages/AiReplyDialog.vue'))
const isMobile = useMobileLayout()
const { error: noteError, sending: noting, add: addNote } = props.notes
const canReply = computed(() => Boolean(props.ticket.can_edit && props.ticket.messages?.length))
const mode = ref(canReply.value ? 'reply' : 'note'), box = ref(null)
const chat = ref(null), loadError = ref(''), text = ref(''), templateId = ref(''), parameters = ref({})
const sending = ref(false), error = ref(''), notice = ref(''), pending = ref(null)
const note = ref(''), picked = ref(new Map())

const noteMode = computed(() => mode.value === 'note')
const kind = computed(() => mode.value === 'template' ? 'template' : 'text')
const canTemplate = computed(() => Boolean(chat.value?.kinds.includes('template')))
const shut = computed(() => closedWindow(chat.value)), windowClosed = computed(() => Boolean(shut.value))
// An email has paragraphs, so Enter writes a new line there and Ctrl or ⌘ with Enter sends.
const email = computed(() => chat.value?.provider === 'Email')
const searchTickets = useNoteTickets(() => ({ ticket: props.ticket.name }))
const { templates, busy: templatesBusy, error: templatesError, load: loadTemplates } = useApprovedTemplates(
  () => mode.value === 'template' && canTemplate.value ? chat.value.channel : '', templateId)
const template = computed(() => templates.value.find(row => row.id === templateId.value))
const descriptors = computed(() => templateParameterDescriptors(template.value))
const templateLabel = computed(() => template.value ? template.value.name + ' · ' + template.value.language : '')
const locked = computed(() => sending.value || Boolean(pending.value))
const blocked = computed(() => pending.value ? '' : responseBlocked({ chat: chat.value, kind: kind.value, text: text.value, template: template.value }))
watch(templateId, () => { parameters.value = {} }, { flush: 'sync' })

// An unsettled send is kept with the draft, so coming back checks that send and never repeats it.
useStoredDraft(() => JSON.stringify(['ticket', document.getElementById('app')?.dataset.user, props.ticket.name]),
  () => ({ text: text.value, note: note.value, picked: [...picked.value], pending: pending.value }),
  saved => { text.value = saved.text; note.value = saved.note; picked.value = new Map(saved.picked); pending.value = saved.pending })
if (pending.value && canReply.value) notice.value = responseNotice(pending.value)

const aiReply = ticketAiReplyStore(coreApi), aiOpen = ref(false)
const aiAction = computed(() => aiReplyAction({ ticket: props.ticket, aiEnabled: props.aiEnabled, availability: aiReply.availability.value, error: aiReply.error.value }))

let reads = 0
async function loadChat() {
  const read = ++reads
  loadError.value = ''
  try {
    const result = await coreApi('ticket_responses.options', { name: props.ticket.name })
    if (read === reads) chat.value = result
  } catch (e) { if (read === reads) loadError.value = e.message }
}
// A new customer message can open the reply window again.
watch(() => canReply.value ? props.newest || props.ticket.messages.at(-1).message : '', newest => { if (newest) loadChat() }, { immediate: true })
watch(() => [props.ticket.contact, props.ticket.can_edit, props.aiEnabled, props.ticket.messages?.length], () => aiReply.check(props.ticket, props.aiEnabled), { immediate: true })

const colleagues = (query, signal) => coreApi(...colleagueRequest(props.ticket.contact, query, true), false, { signal })
function grow() {
  const node = box.value?.querySelector('textarea')
  if (!node) return
  node.style.height = 'auto'
  node.style.height = Math.min(node.scrollHeight, 150) + 'px'
}
watch([text, note, mode, windowClosed], () => nextTick(grow), { immediate: true })
async function write(next) {
  mode.value = next
  await nextTick()
  box.value?.querySelector('textarea, input')?.focus()
}
async function send() {
  if (sending.value || blocked.value) return
  sending.value = true; error.value = ''
  const submit = values => coreApi('ticket_responses.send', values, true)
  try {
    let values = pending.value?.values
    const result = values ? await submit(values) : await stableSubmission('relay-ticket-response', { name: props.ticket.name, kind: kind.value,
      data: responseData({ kind: kind.value, text: text.value, template: template.value, descriptors: descriptors.value, parameters: parameters.value }) }, key => {
      values = { name: props.ticket.name, kind: kind.value, request_key: key, data: responseData({ kind: kind.value, text: text.value, template: template.value, descriptors: descriptors.value, parameters: parameters.value }) }
      return submit(values)
    })
    if (isDone(result)) {
      toast(result.status === 'Queued' ? 'Reply queued for sending' : 'Reply sent')
      startOver()
      emit('sent')
      return
    }
    pending.value = result.status === 'Rejected' ? null : { status: result.status, error: result.error, values }
    notice.value = responseNotice(result)
  } catch (e) { error.value = e.message }
  finally { sending.value = false }
}
function startOver() {
  text.value = ''; templateId.value = ''; pending.value = null; notice.value = ''; error.value = ''
  mode.value = 'reply'
}
async function saveNote() {
  if (!await addNote(note.value, mentionedUsers(note.value, picked.value))) return
  note.value = ''; picked.value = new Map()
  toast('Note added')
  emit('noted')
}
// Enter sends as in the inbox; an open list has already used the key.
function keydown(event) {
  if (email.value && !noteMode.value && !event.ctrlKey && !event.metaKey) return
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229 || event.defaultPrevented || event.target.tagName !== 'TEXTAREA') return
  event.preventDefault()
  if (event.repeat) return
  if (noteMode.value) saveNote()
  else if (mode.value === 'reply') send()
}
function aiSent() {
  toast('Sent to the AI. It replies in the chat.')
  emit('sent')
}
</script>

<template>
  <form ref="box" class="ticket-composer composer-dock" :class="{ 'is-note': noteMode }" :aria-label="noteMode ? 'Internal note' : 'Reply to customer'" @submit.prevent="noteMode ? saveNote() : send()" @keydown="keydown">
    <ComposerTabs v-if="canReply" :mode="mode" :template="canTemplate" :disabled="sending || noting" @mode="write" @template="write('template')" />
    <template v-if="noteMode">
      <p class="composer-note-hint"><FeatherIcon name="lock" :size="13" />Only your team sees this note<template v-if="ticket.can_edit">. Type @ for a colleague,</template><template v-else>. Type</template> # for a ticket.</p>
      <div class="ticket-note">
        <ErrorMessage v-if="noteError" :message="noteError" />
        <MentionText :id="'ticket-note-' + ticket.name" v-model="note" v-model:picked="picked" label="Internal note" :rows="1" :mentions="ticket.can_edit" :search="colleagues" :tickets="searchTickets" :readonly="noting" placeholder="Write an internal note…" />
        <Button type="submit" class="ticket-note__add" icon-left="lock" label="Add note" variant="solid" :loading="noting" :disabled="!note.trim()" />
      </div>
    </template>
    <template v-else>
      <p v-if="aiReplying" class="ticket-composer__bar"><FeatherIcon name="sparkles" :size="14" /><span>Relay AI is answering this customer.</span><Button label="Take over" variant="outline" size="xs" class="hit-zone" :disabled="busy" @click="emit('take-over')" /></p>
      <div v-if="loadError" class="composer-error" role="alert"><span>{{ loadError }}</span><Button label="Try again" variant="ghost" @click="loadChat" /></div>
      <p v-if="error" class="composer-error" role="alert">{{ error }}</p>
      <div v-if="notice" class="composer-error" role="status"><span>{{ notice }}</span><Button v-if="pending" label="Write a new reply" variant="ghost" :disabled="sending" @click="startOver" /></div>
      <div v-if="mode === 'template'" class="ticket-composer__template">
        <TemplateFields v-model:template-id="templateId" :templates="templates" :busy="templatesBusy" :error="templatesError" :template-label="templateLabel"
          :parameters="parameters" :channel="chat?.channel" :disabled="locked" @retry="loadTemplates()" />
      </div>
      <div v-else-if="windowClosed && !pending" class="composer-writing composer-closed">
        <div class="composer-closed-copy" role="status"><strong><FeatherIcon name="clock" :size="16" />{{ shut.title }}</strong><p>{{ shut.text }}</p></div>
        <Button v-if="shut.template" label="Choose template" icon-left="file-text" variant="solid" @click="write('template')" />
      </div>
      <div v-else class="composer-writing">
        <textarea v-model="text" class="chat-draft" rows="1" maxlength="4096" aria-label="Reply" :placeholder="'Reply to ' + (customer || 'the customer') + '…'" :readonly="locked" />
      </div>
      <div class="composer-toolbar">
        <Button v-if="aiAction" label="Reply with AI" icon-left="sparkles" variant="ghost" class="hit-zone" :disabled="busy || aiAction.disabled" :title="aiAction.title" :aria-description="aiAction.disabled ? aiAction.title : undefined" @click="aiOpen = true" />
        <span v-if="chat" class="ticket-composer__channel" :title="chat.provider + ' · ' + chat.label">{{ chat.provider }} · {{ chat.label }}</span>
        <Button v-if="mode === 'template' || !windowClosed || pending" type="submit" class="composer-send hit-zone" :class="{ 'is-check': pending }" :label="pending ? 'Check delivery' : isMobile ? '' : 'Send'" :icon="pending ? 'refresh-cw' : 'send'" variant="solid"
          :aria-label="pending ? 'Check delivery' : 'Send'" :title="blocked || (pending ? 'Check delivery' : mode === 'template' ? 'Send' : email ? 'Send · Ctrl + Enter' : 'Send · Enter')" :loading="sending" :disabled="Boolean(blocked)" />
      </div>
    </template>
    <AiReplyDialog v-if="aiOpen" v-model="aiOpen" :contact="ticket.contact" :window-open="!!aiReply.availability.value?.window_open"
      :business-doctype="ticket.business_doctype" :business-name="ticket.business_name" :ticket="ticket.name" @sent="aiSent" />
  </form>
</template>

<style scoped>
.ticket-composer__bar { display:flex; align-items:center; gap:8px; padding:8px 14px; border-bottom:1px solid var(--relay-stroke); background:var(--relay-accent-soft); color:var(--relay-accent-text); font-size:12.5px; }
.ticket-composer__bar > span { flex:1; min-width:0; }
.ticket-composer > .composer-error { margin:8px 12px 0; }
.ticket-composer__template { display:flex; flex-direction:column; gap:10px; padding:12px 14px 4px; }
.ticket-composer__channel { min-width:0; margin:0 8px 0 auto; overflow:hidden; color:var(--relay-ink-3); font-size:12px; text-overflow:ellipsis; white-space:nowrap; }
.composer-toolbar > .ticket-composer__channel + .composer-send { margin-left:0 !important; }
.ticket-note { display:flex; flex-wrap:wrap; align-items:flex-end; gap:8px; }
.ticket-note > :deep(.relay-error) { flex-basis:100%; }
.ticket-note > :deep(.mention-text) { flex:1 1 200px; min-width:0; }
.ticket-note :deep(textarea) { display:block; min-height:36px; max-height:150px; padding:7px 2px; border:0; background:transparent; font-size:14px; line-height:22px; resize:none; }
.ticket-note :deep(textarea:focus-visible) { outline:0; }
.ticket-note__add.relay-button, .ticket-note__add.relay-button:hover:not(:disabled) { border-color:var(--relay-note-ink); background:var(--relay-note-ink); color:var(--relay-note-on-solid); }
@media (max-width:768px) {
  .ticket-note :deep(textarea) { font-size:16px; }
  .composer-toolbar .composer-send.is-check { width:auto !important; padding:0 12px !important; border-radius:18px !important; }
}
</style>
