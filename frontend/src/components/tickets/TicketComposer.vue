<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { Button, ErrorMessage, FeatherIcon, toast } from '@relay/ui'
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
import { onRealtime } from '../../services/realtime'
import { readBase64 } from '../../services/templateMedia'
import { addBelow, aiDraftAction, ticketDraftStore } from '../../services/ticketDraft'
import { closedWindow, fileAccept, fileChoice, isDone, responseBlocked, responseData, responseNotice } from '../../services/ticketResponse'

// The answer box of a ticket: an answer on the ticket's own chat and channel, with a file where the channel takes one, an
// internal note, or an approved template when the reply window is closed. Mount it once per ticket; drafts are kept per ticket.
const props = defineProps({ ticket: { type: Object, required: true }, customer: String, newest: String, notes: { type: Object, required: true }, capabilities: Object, aiEnabled: Boolean, aiReplying: Boolean, busy: Boolean })
const emit = defineEmits(['sent', 'noted', 'take-over'])
const isMobile = useMobileLayout()
const { error: noteError, sending: noting, add: addNote } = props.notes
const canReply = computed(() => Boolean(props.ticket.can_edit && props.ticket.messages?.length))
const mode = ref(canReply.value ? 'reply' : 'note'), box = ref(null)
const chat = ref(null), loadError = ref(''), text = ref(''), templateId = ref(''), parameters = ref({})
const sending = ref(false), error = ref(''), notice = ref(''), pending = ref(null)
const note = ref(''), picked = ref(new Map())
// Write it with AI: an empty box takes the draft; beside text that somebody typed it waits in `offer`.
const offer = ref(''), filled = ref(false)
const draft = ticketDraftStore(coreApi, props.ticket.name, { onText(written) {
  if (text.value.trim() || locked.value) { offer.value = written; return }
  text.value = written
  filled.value = true
} })
const { writing: aiWriting, error: aiError } = draft
const file = ref(null), filePicker = ref(null), uploading = ref(false)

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
const accept = computed(() => chat.value && !windowClosed.value ? fileAccept(props.capabilities, chat.value.provider) : null)
const blocked = computed(() => pending.value ? '' : responseBlocked({ chat: chat.value, kind: kind.value, text: text.value, template: template.value, file: file.value }))
watch(templateId, () => { parameters.value = {} }, { flush: 'sync' })

// An unsettled send is kept with the draft, so coming back checks that send and never repeats it.
useStoredDraft(() => JSON.stringify(['ticket', document.getElementById('app')?.dataset.user, props.ticket.name]),
  () => ({ text: text.value, note: note.value, picked: [...picked.value], pending: pending.value, file: file.value, aiWriting: aiWriting.value, offer: offer.value }),
  saved => { aiWriting.value = saved.aiWriting || ''; offer.value = saved.offer || ''; file.value = saved.file || null; text.value = saved.text; note.value = saved.note; picked.value = new Map(saved.picked); pending.value = saved.pending })
if (pending.value && canReply.value) notice.value = responseNotice(pending.value)

const aiAction = computed(() => aiDraftAction({ ticket: props.ticket, aiEnabled: props.aiEnabled, state: draft.state.value, error: draft.checkError.value }))
// The answer box shows text only in an open reply window.
const typing = computed(() => mode.value === 'reply' && (!windowClosed.value || Boolean(pending.value)))
function askDraft() { filled.value = false; draft.start(text.value.trim()) }
function putDraft(written) { text.value = written; offer.value = ''; focusEnd() }
const leave = onRealtime(draft.changed)
onBeforeUnmount(() => { leave(); draft.dispose() })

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
watch(() => [props.ticket.contact, props.ticket.can_edit, props.aiEnabled, props.ticket.messages?.length], () => { if (props.aiEnabled && props.ticket.can_edit && props.ticket.contact) draft.read() }, { immediate: true })

const colleagues = (query, signal) => coreApi(...colleagueRequest(props.ticket.contact, query, true), false, { signal })
function grow() {
  const node = box.value?.querySelector('textarea')
  if (!node) return
  node.style.height = 'auto'
  node.style.height = Math.min(node.scrollHeight, 150) + 'px'
}
watch([text, note, mode, windowClosed], () => nextTick(grow), { immediate: true })
async function focusEnd() {
  await nextTick()
  const node = box.value?.querySelector('.ticket-composer__text')
  node?.focus()
  node?.setSelectionRange(node.value.length, node.value.length)
}
async function write(next) {
  mode.value = next
  await nextTick()
  box.value?.querySelector('textarea, input')?.focus()
}
// The file is uploaded when it is chosen, so sending it is one step and a reload keeps it.
async function chooseFile(event) {
  const chosen = event.target.files[0]
  event.target.value = ''
  if (!chosen) return
  const { kind: fileKind, error: problem } = fileChoice(props.capabilities, chat.value.provider, chosen)
  error.value = problem || ''
  if (problem) return
  uploading.value = true
  try {
    const message = props.newest || props.ticket.messages.at(-1).message
    const uploaded = await coreApi('attachments.upload', { message, filename: chosen.name, content_base64: await readBase64(chosen) }, true)
    file.value = { name: uploaded.name, filename: uploaded.filename, kind: fileKind, message }
  } catch (e) { error.value = e.message }
  finally { uploading.value = false }
}
// A file goes through the chat's own send; then the ticket links it, so it answers this ticket and no other.
function request() {
  if (!file.value) return { method: 'ticket_responses.send', values: { name: props.ticket.name, kind: kind.value,
    data: responseData({ kind: kind.value, text: text.value, template: template.value, descriptors: descriptors.value, parameters: parameters.value }) } }
  const { name, kind: fileKind, message } = file.value, caption = text.value.trim()
  return { method: 'messaging.send', values: { message, kind: fileKind, data: { attachment: name, ...(caption ? { caption } : {}) }, quote: 0 } }
}
async function submit({ method, values }) {
  const result = await coreApi(method, values, true)
  if (method === 'messaging.send' && result.message) {
    await coreApi('ticket_problems.add_messages', { name: props.ticket.name, messages: JSON.stringify([result.message]) }, true)
      .catch(() => toast('The file went out. It shows only in the full chat, not in this ticket.'))
  }
  return result
}
async function send() {
  if (sending.value || uploading.value || blocked.value) return
  sending.value = true; error.value = ''
  try {
    let sent = pending.value?.request || request()
    const result = pending.value ? await submit(sent) : await stableSubmission('relay-ticket-response', { ticket: props.ticket.name, ...sent }, key => {
      sent = { method: sent.method, values: { ...sent.values, request_key: key } }
      return submit(sent)
    })
    if (isDone(result)) {
      toast(result.status === 'Queued' ? 'Your answer goes out soon' : 'Answer sent')
      startOver()
      emit('sent')
      return
    }
    pending.value = result.status === 'Rejected' ? null : { status: result.status, error: result.error, request: sent }
    notice.value = responseNotice(result)
  } catch (e) { error.value = e.message }
  finally { sending.value = false }
}
function startOver() {
  text.value = ''; templateId.value = ''; pending.value = null; notice.value = ''; error.value = ''; file.value = null; offer.value = ''
  draft.cancel()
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
</script>

<template>
  <form ref="box" class="ticket-composer" :class="{ 'is-note': noteMode }" :aria-label="noteMode ? 'Internal note' : 'Answer the customer'" @submit.prevent="noteMode ? saveNote() : send()" @keydown="keydown">
    <template v-if="noteMode">
      <ErrorMessage v-if="noteError" :message="noteError" />
      <MentionText :id="'ticket-note-' + ticket.name" v-model="note" v-model:picked="picked" label="Internal note" :rows="1" :mentions="ticket.can_edit" :search="colleagues" :tickets="searchTickets" :readonly="noting"
        :placeholder="ticket.can_edit ? 'Only your team sees this. @ for a colleague, # for a ticket' : 'Only your team sees this. # for a ticket'" />
    </template>
    <template v-else>
      <p v-if="aiReplying" class="ticket-composer__ai"><FeatherIcon name="sparkles" :size="16" /><span>Relay AI is answering this customer.</span><Button label="Take over" variant="outline" size="xs" class="hit-zone" :disabled="busy" @click="emit('take-over')" /></p>
      <div v-if="loadError" class="composer-error" role="alert"><span>{{ loadError }}</span><Button label="Try again" variant="ghost" @click="loadChat" /></div>
      <p v-if="error" class="composer-error" role="alert">{{ error }}</p>
      <div v-if="notice" class="composer-error" role="status"><span>{{ notice }}</span><Button v-if="pending" label="Write a new answer" variant="ghost" :disabled="sending" @click="startOver" /></div>
      <div v-if="mode === 'template'" class="ticket-composer__template">
        <TemplateFields v-model:template-id="templateId" :templates="templates" :busy="templatesBusy" :error="templatesError" :template-label="templateLabel"
          :parameters="parameters" :channel="chat?.channel" :disabled="locked" @retry="loadTemplates()" />
      </div>
      <div v-else-if="windowClosed && !pending" class="ticket-composer__closed" role="status"><strong>{{ shut.title }}</strong><p>{{ shut.text }}</p></div>
      <textarea v-else v-model="text" class="ticket-composer__text" rows="1" maxlength="4096" aria-label="Answer" :placeholder="'Answer ' + (customer || 'the customer') + '…'" :readonly="locked" />
      <template v-if="typing">
        <p v-if="aiError" class="composer-error" role="alert">{{ aiError }}</p>
        <span class="sr-only" role="status">{{ filled ? 'The draft is in the answer box. Check it before you send it.' : '' }}</span>
        <div v-if="offer" class="ticket-composer__offer" role="group" aria-label="Draft of the AI">
          <p>{{ offer }}</p>
          <div><Button label="Use this text" variant="outline" size="xs" class="hit-zone" title="It replaces what you typed" :disabled="locked" @click="putDraft(offer)" /><Button label="Add below mine" variant="outline" size="xs" class="hit-zone" :disabled="locked" @click="putDraft(addBelow(text, offer))" /><Button label="Throw away" variant="ghost" size="xs" class="hit-zone" @click="offer = ''" /></div>
        </div>
      </template>
      <p v-if="file || uploading" class="ticket-composer__file"><FeatherIcon name="paperclip" :size="16" /><span>{{ uploading ? 'Adding the file…' : file.filename }}</span><Button v-if="file" icon="x" variant="ghost" size="xs" class="hit-zone" :aria-label="'Remove ' + file.filename" :disabled="locked" @click="file = null" /></p>
    </template>
    <div class="ticket-composer__tools">
      <template v-if="!noteMode">
        <template v-if="accept !== null && mode === 'reply'">
          <input ref="filePicker" type="file" class="sr-only" tabindex="-1" aria-hidden="true" :accept="accept || undefined" @change="chooseFile">
          <Button icon="paperclip" variant="ghost" class="hit-zone" aria-label="Add a file" title="Add a file" :disabled="locked || uploading" @click="filePicker.click()" />
        </template>
        <Button v-if="mode === 'template'" label="Back" variant="ghost" class="hit-zone" :disabled="locked" @click="write('reply')" />
        <span v-else-if="typing && aiWriting" class="ticket-composer__writing" role="status"><FeatherIcon name="sparkles" :size="16" />Writing…<Button label="Cancel" variant="ghost" size="xs" class="hit-zone" aria-label="Cancel the draft of the AI" @click="draft.cancel()" /></span>
        <Button v-else-if="typing && aiAction" :label="isMobile ? 'With AI' : 'Write it with AI'" icon-left="sparkles" variant="ghost" class="hit-zone" aria-label="Write it with AI" :disabled="locked || Boolean(offer) || aiAction.disabled" :title="aiAction.title" :aria-description="aiAction.title" @click="askDraft" />
      </template>
      <Button v-if="canReply && mode !== 'template'" :label="noteMode ? 'Back to the answer' : isMobile ? 'Note' : 'Internal note'" :icon-left="noteMode ? 'corner-up-left' : 'lock'" variant="ghost" class="hit-zone" :aria-label="noteMode ? undefined : 'Internal note'" :disabled="sending || noting" @click="write(noteMode ? 'reply' : 'note')" />
      <Button v-if="noteMode" type="submit" class="ticket-composer__send is-note" icon-left="lock" label="Add note" variant="solid" :loading="noting" :disabled="!note.trim()" />
      <Button v-else-if="windowClosed && !pending && mode === 'reply'" v-show="shut.template" class="ticket-composer__send" label="Choose template" icon-left="file-text" variant="solid" @click="write('template')" />
      <Button v-else type="submit" class="ticket-composer__send" :label="pending ? 'Check delivery' : 'Send'" :icon-left="pending ? 'refresh-cw' : 'send'" variant="solid"
        :title="blocked || (pending ? 'Check delivery' : mode === 'template' ? 'Send' : email ? 'Send · Ctrl + Enter' : 'Send · Enter')" :loading="sending" :disabled="Boolean(blocked) || uploading" />
    </div>
  </form>
</template>

<style scoped>
.ticket-composer { display:flex; flex-direction:column; gap:10px; padding:14px 16px; border:1px solid var(--relay-stroke-strong); border-radius:14px; background:var(--relay-layer); box-shadow:0 1px 2px rgba(0,0,0,.04); color:var(--relay-ink); }
.ticket-composer:focus-within { border-color:var(--relay-accent); }
.ticket-composer.is-note { border-color:color-mix(in srgb,var(--relay-note-ink) 45%,transparent); background:var(--relay-note-bg); }
.ticket-composer :is(.ticket-composer__text,:deep(.mention-text textarea)) { display:block; width:100%; min-height:28px; max-height:180px; padding:2px; border:0; background:transparent; color:var(--relay-ink); font:inherit; font-size:16px; line-height:24px; resize:none; outline:0; box-shadow:none; }
.ticket-composer :is(.ticket-composer__text,:deep(textarea))::placeholder { color:var(--relay-ink-3); opacity:1; }
.ticket-composer__ai { display:flex; align-items:center; gap:8px; color:var(--relay-accent-text); font-size:13px; }
.ticket-composer__ai > span { flex:1; min-width:0; }
.ticket-composer__template { display:flex; flex-direction:column; gap:10px; }
.ticket-composer__closed strong { font-size:15px; font-weight:600; }
.ticket-composer__closed p { color:var(--relay-ink-3); font-size:13px; }
/* The text of the draft is not the answer yet, so it stands apart from the box. */
.ticket-composer__offer { display:flex; flex-direction:column; gap:8px; padding:10px 12px; border-radius:10px; background:var(--relay-accent-soft); font-size:15px; line-height:22px; }
.ticket-composer__offer > p { max-height:180px; overflow:auto; white-space:pre-wrap; overflow-wrap:anywhere; }
.ticket-composer__offer > div { display:flex; flex-wrap:wrap; gap:8px; }
.ticket-composer__writing { display:flex; align-items:center; gap:6px; color:var(--relay-accent-text); font-size:14px; white-space:nowrap; }
.ticket-composer__file { display:flex; align-items:center; gap:7px; min-width:0; font-size:14px; }
.ticket-composer__file > :deep(svg) { flex:none; color:var(--relay-ink-3); }
.ticket-composer__file > span { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.ticket-composer__tools { display:flex; align-items:center; gap:4px; }
.ticket-composer__tools > .relay-button--ghost { padding:0 8px; color:var(--relay-ink-3); font-size:14px; }
.ticket-composer__tools > .relay-button--icon-only { padding:0; margin-left:-6px; }
.ticket-composer__send { height:36px; margin-left:auto; padding:0 14px; border-radius:8px; font-size:14px; }
.ticket-composer__send.is-note, .ticket-composer__send.is-note:hover:not(:disabled) { background:var(--relay-note-ink); color:var(--relay-note-on-solid); }
@media (max-width:768px) { .ticket-composer { gap:8px; padding:10px 12px; } .ticket-composer__send { height:40px; } .ticket-composer .ticket-composer__text { min-height:28px !important; } }
</style>
