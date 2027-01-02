<script setup>
import { computed, ref, watch } from 'vue'
import { Button, Dialog, ErrorMessage, FeatherIcon, FormControl } from '@relay/ui'
import { coreApi, postForm } from '../../services/coreApi'
import { stableSubmission } from '../../services/submission'
import { formatBytes } from '../../services/mediaCache'
import { randomUUID } from '../../services/crypto'
import { businessScope } from '../../services/businessScope.js'

/** Reply with AI: staff tell the chat's AI agent what to do and attach files; the note stays as the AI's memory. */
const open = defineModel({ type: Boolean, default: false })
// `ticket`: asked from a ticket; the request also shows in the ticket's comments and names the ticket to the AI.
const props = defineProps({ contact: String, windowOpen: Boolean, businessDoctype: String, businessName: String, ticket: String })
const emit = defineEmits(['sent'])
// Any number of files; a few upload at a time, each with its own request.
const UPLOADS_AT_ONCE = 3
const body = ref(''), files = ref([]), busy = ref(false), error = ref(''), picker = ref(null)
const uploading = computed(() => files.value.some(file => ['waiting', 'uploading'].includes(file.status)))
const ready = computed(() => body.value.trim() && body.value.length <= 4000 && !uploading.value
  && files.value.every(file => file.status === 'done'))

watch(open, value => { if (value) { body.value = ''; files.value = []; error.value = '' } })

function read(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result.split(',')[1])
    reader.onerror = () => reject(Error('Could not read ' + file.name))
    reader.readAsDataURL(file)
  })
}
// Each file uploads on its own, so one failure leaves the others and can be removed or picked again.
async function upload(row) {
  row.status = 'uploading'; row.error = ''
  try {
    const sendForm = typeof postForm === 'function' ? postForm : coreApi?.postForm
    let uploaded
    if (typeof File !== 'undefined' && row.file instanceof File && typeof FormData !== 'undefined' && sendForm) {
      const form = new FormData()
      form.append('contact', props.contact)
      form.append('filename', row.file.name)
      form.append('file', row.file, row.file.name)
      uploaded = await sendForm('ai_reply.upload', form)
    } else {
      uploaded = await coreApi('ai_reply.upload', { contact: props.contact, filename: row.file.name, content_base64: await read(row.file) }, true)
    }
    Object.assign(row, { name: uploaded.name, status: 'done' })
  } catch (e) { Object.assign(row, { status: 'failed', error: e.message }) }
}
async function choose(event) {
  const chosen = [...(event.target.files || [])]
  event.target.value = ''
  if (!chosen.length) return
  files.value.push(...chosen.map(file => ({ key: randomUUID(), file, status: 'waiting', error: '', name: '' })))
  const waiting = files.value.slice(-chosen.length)
  const worker = async () => { for (let row = waiting.shift(); row; row = waiting.shift()) if (files.value.includes(row)) await upload(row) }
  await Promise.all(Array.from({ length: Math.min(UPLOADS_AT_ONCE, waiting.length) }, worker))
}
function remove(row) { files.value = files.value.filter(item => item !== row) }
async function send() {
  if (!ready.value || busy.value) return
  busy.value = true; error.value = ''
  try {
    const payload = { ...businessScope(props), ...(props.ticket ? { ticket: props.ticket } : {}), contact: props.contact,
      body: body.value, files: files.value.map(file => file.name) }
    const note = await stableSubmission('relay-ai-reply', payload, key => coreApi('ai_reply.request', { ...payload, request_key: key }, true))
    open.value = false
    emit('sent', note)
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
</script>

<template>
  <Dialog v-model="open" class="ai-reply-dialog" :options="{ title: 'Reply with AI', size: 'md' }" :disable-outside-click-to-close="busy || uploading">
    <form id="relay-ai-reply" class="ai-reply-form" @submit.prevent="send">
      <p class="ai-reply-hint">Tell the AI what to do in this chat. It replies to the customer as your salesperson and keeps this note for later replies. Only your team sees the note.<template v-if="ticket"> The request also shows in this ticket's comments.</template></p>
      <FormControl v-model="body" type="textarea" label="Instruction" rows="5" maxlength="4000" required :disabled="busy"
        placeholder="For example: Let the customer know their request is resolved and share the attached document." />
      <p class="ai-reply-hint">{{ windowOpen ? 'The 24-hour window is open: the AI sends normal messages and the files.' : 'The 24-hour window is closed: the AI sends approved update templates.' }} If you do not say what to do next, the AI decides: a natural follow-up, or closing the conversation.</p>
      <ul v-if="files.length" class="ai-reply-files" aria-label="Attached files">
        <li v-for="row in files" :key="row.key">
          <FeatherIcon :name="row.status === 'failed' ? 'alert-circle' : row.status === 'done' ? 'check' : 'loader-circle'" :size="15" />
          <span><strong>{{ row.file.name }}</strong><small>{{ row.status === 'failed' ? row.error : row.status === 'done' ? formatBytes(row.file.size) : row.status === 'waiting' ? 'Waiting…' : 'Uploading…' }}</small></span>
          <Button v-if="row.status === 'failed'" label="Retry" variant="ghost" :disabled="busy" @click="upload(row)" />
          <Button icon="x" variant="ghost" :aria-label="'Remove ' + row.file.name" :title="'Remove ' + row.file.name" :disabled="busy || row.status === 'uploading'" @click="remove(row)" />
        </li>
      </ul>
      <input ref="picker" type="file" multiple hidden aria-label="Files for the AI" @change="choose" />
      <ErrorMessage :message="error" />
    </form>
    <template #actions="{ close }">
      <Button label="Attach files" icon-left="paperclip" variant="ghost" :disabled="busy" @click="picker?.click()" />
      <span class="ai-reply-space" />
      <Button label="Cancel" variant="ghost" :disabled="busy" @click="close" />
      <Button type="submit" form="relay-ai-reply" label="Send to AI" icon-left="sparkles" variant="solid" :loading="busy" :disabled="!ready"
        :title="uploading ? 'Wait for the uploads to finish' : body.trim() ? 'Send to AI' : 'Write an instruction first'" />
    </template>
  </Dialog>
</template>

<style scoped>
.ai-reply-form { display:flex; flex-direction:column; gap:12px; }
.ai-reply-hint { color:var(--ink-gray-6); font-size:12px; line-height:1.4; }
.ai-reply-files { display:flex; flex-direction:column; gap:4px; max-height:220px; overflow:auto; }
.ai-reply-files li { display:flex; align-items:center; gap:8px; min-height:40px; padding:4px 8px; border:1px solid var(--outline-gray-2); border-radius:6px; font-size:13px; }
.ai-reply-files li > span { display:flex; flex:1; flex-direction:column; min-width:0; }
.ai-reply-files strong { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-weight:500; }
.ai-reply-files small { color:var(--ink-gray-6); overflow-wrap:anywhere; }
.ai-reply-space { flex:1; }
</style>

<style>
.relay-dialog.ai-reply-dialog :is(.relay-button,.relay-control) { min-height:44px; }
</style>
