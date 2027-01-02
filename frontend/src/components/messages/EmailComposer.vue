<script setup>
import { computed, inject, onMounted, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { Button, Dropdown, ErrorMessage, FeatherIcon, FormControl } from '@relay/ui'
import ComposerMore from './ComposerMore.vue'
import ReplyLock from './ReplyLock.vue'
import ComposerTabs from './ComposerTabs.vue'
import { useMobileLayout } from '../../composables/useMobileLayout'
import { sizeLabel } from './attachmentFormats'
import { composerActions } from '../../services/composerActions'
import { messagesKey } from '../../composables/messagesContext'
import { coreApi, postForm } from '../../services/coreApi'
import { randomUUID } from '../../services/crypto'
import { addressList, compositionScope, emailComposition, channelStatus } from '../../services/channelComposition'
import { useStoredDraft } from '../../composables/useStoredDraft'
import { useRealtimeRefresh } from '../../composables/useRealtimeRefresh'
const { source, busy, beginEmail, finishEmail } = inject(messagesKey)
const capabilities = inject('relayCapabilities', ref({}))
const isMobile = useMobileLayout()
// `mode` is "reply" or "note"; note mode shows only the note slot, so a note never goes out as email.
// `lock` names the open thread's reply target (see replyLock).
const props = defineProps({ mode: { type: String, default: 'reply' }, noteBusy: Boolean, lock: Object })
const emit = defineEmits(['mode'])
const noting = computed(() => props.mode === 'note')
let active = true
onBeforeUnmount(() => { active = false })
const anchor = source.value
const draft = reactive(emailComposition(anchor))
const error = ref(''), notice = ref(''), activity = ref(''), sending = ref(false), fileInput = ref(null)
const recipientsOpen = ref(false)
// A reply on a locked thread keeps its recipient and subject, so those fields fold away until staff open them.
const fieldsOpen = ref(false)
const fieldsShown = computed(() => !props.lock || draft.mode !== 'reply' || fieldsOpen.value || !!error.value)
const actions = computed(() => composerActions({ email: true, busy: busy.value || sending.value }).map(action => action.id === 'files' ? { ...action, disabled: disabled.value } : action))
const emailModes = [['reply', 'Reply'], ['reply-all', 'Reply all'], ['forward', 'Forward']]
const modeOptions = computed(() => emailModes.map(([value, label]) => ({ label, disabled: disabled.value, onClick: () => modeChanged(value) })))
function moreAction(action) {
  if (action === 'note') emit('mode', 'note')
  else if (action === 'files') fileInput.value?.click()
}
watch(() => [draft.cc, draft.bcc], ([cc, bcc]) => { if (cc || bcc) recipientsOpen.value = true }, { immediate:true })
const locked = computed(() => !!draft.request)
const disabled = computed(() => busy.value || sending.value || locked.value)
const clearStored = useStoredDraft(() => compositionScope(anchor, document.getElementById('app')?.dataset.user), () => ({...draft}), saved => Object.assign(draft, saved))
function modeChanged(mode) {
  const composition = emailComposition(anchor, mode)
  Object.assign(draft, {mode, to:composition.to, cc:composition.cc, bcc:'', subject:composition.subject})
  if (mode === 'forward' && !draft.body.trim()) draft.body = composition.body
}
function bodyKeydown(event) {
  if ((event.ctrlKey || event.metaKey) && event.key === 'Enter' && !event.repeat && !disabled.value && draft.body.trim()) {
    event.preventDefault()
    send()
  }
}
async function attach(event) {
  const files = [...event.target.files]; event.target.value = ''; error.value = ''
  const limit = capabilities.value.max_file_bytes
  if (draft.attachments.length + files.length > 8 || limit && files.reduce((sum,file) => sum + file.size, draft.attachments.reduce((sum,file) => sum + file.size,0)) > limit) {
    error.value = `Choose up to eight attachments${limit ? `, at most ${sizeLabel(limit)} combined` : ''}.`; return
  }
  sending.value = true; activity.value = 'Uploading…'
  try {
    const sendForm = typeof postForm === 'function' ? postForm : coreApi?.postForm
    for (const file of files) {
      let uploaded
      if (typeof File !== 'undefined' && file instanceof File && typeof FormData !== 'undefined' && sendForm) {
        const form = new FormData()
        form.append('message', anchor.name)
        form.append('filename', file.name)
        form.append('file', file, file.name)
        uploaded = await sendForm('attachments.upload', form)
      } else {
        const content = await new Promise((resolve,reject) => { const reader = new FileReader(); reader.onload = () => resolve(reader.result.split(',')[1]); reader.onerror = () => reject(Error('Could not read attachment')); reader.readAsDataURL(file) })
        uploaded = await coreApi('attachments.upload', {message:anchor.name,filename:file.name,content_base64:content},true)
      }
      draft.attachments.push(uploaded)
    }
  } catch (e) { error.value = e.message }
  finally { sending.value = false }
}
async function completed(result) {
  if (!active) return
  draft.request = {...draft.request, action:result.action || draft.request?.action, status:result.status}
  notice.value = channelStatus({status:result.status,provider_context: { provider: 'Email' } })
  const pending = beginEmail(anchor, {body:draft.body}, draft.request.key)
  pending.action = result.action || draft.request.action
  pending.status = result.status || 'Uncertain'
  if (result.message) {
    await finishEmail(pending,result)
    Object.assign(draft, emailComposition(anchor)); clearStored()
  }
}
async function check() {
  if (!draft.request || draft.request.status === 'Rejected' || sending.value) return
  sending.value = true; error.value = ''; activity.value = 'Checking status…'
  try {
    const result = draft.request.action
      ? await coreApi('messaging.reconcile',{action:draft.request.action},true)
      : await coreApi('email.send_status',{message:anchor.name,request_key:draft.request.key})
    await completed(result)
  } catch(e) { error.value = e.message }
  finally { sending.value = false }
}
async function recover() {
  if (!draft.request?.values || draft.request.status === 'Rejected' || sending.value) return
  sending.value=true; error.value=''; activity.value='Recovering saved attempt…'
  try { await completed(await coreApi('email.send',draft.request.values,true)) }
  catch(e){await failedSend(e)} finally{sending.value=false}
}
async function failedSend(e) {
  error.value = e.message
  if (!draft.request) return
  await completed({status:'Uncertain'})
  const validation = (e.status >= 400 && e.status < 500 && ['ValidationError','ValueError','PermissionError'].includes(e.exceptionType))
    || (e.status === 500 && e.exceptionType === 'ValueError')
  if (draft.request.action || !validation) return
  try {
    const result = await coreApi('email.send_status', {message:anchor.name,request_key:draft.request.key})
    await completed(result.status === 'Unconfirmed' && !result.action && !result.message
      ? {status:'Rejected'} : result)
  } catch (statusError) { error.value = e.message + ' ' + statusError.message }
}
async function send() {
  if (disabled.value) return
  error.value = ''; notice.value = ''
  try {
    const to = addressList(draft.to), cc = addressList(draft.cc), bcc = addressList(draft.bcc)
    if (!to.length || to.length + cc.length + bcc.length > 50) throw Error('Choose 1–50 recipients.')
    if (!draft.subject.trim() || /[\r\n]/.test(draft.subject) || draft.subject.length > 998) throw Error('Enter a single-line subject of at most 998 characters.')
    const body = draft.body + (draft.signature ? '\n\n' + draft.signature : '')
    if (!draft.body.trim() || body.length > 100000) throw Error('Enter a message of at most 100000 characters, including the signature.')
    const key = randomUUID()
    const values = {message:anchor.name,to,cc,bcc,subject:draft.subject,body,attachment_ids:draft.attachments.map(file=>file.name),forward:draft.mode==='forward'?1:0,request_key:key}
    draft.request = {key,status:'Queued',values}; sending.value = true; activity.value = 'Sending…'
    beginEmail(anchor,values,key)
    await completed(await coreApi('email.send',values,true))
  } catch(e) { await failedSend(e) }
  finally { sending.value=false }
}
async function saveSignature() {
  sending.value=true;error.value='';activity.value='Saving signature…'
  try { await coreApi('email_preferences.save',{signature:draft.signature},true); notice.value='Signature saved.' }
  catch(e){error.value=e.message} finally{sending.value=false}
}
onMounted(async () => {
  if (draft.request) { await check(); return }
  if (!draft.signature) try { const result=await coreApi('email_preferences.read'); if(!draft.signature)draft.signature=result.signature } catch(e){error.value=e.message}
})
useRealtimeRefresh([],['message_actions'],check)
</script>
<template>
  <form class="message-composer email-composer composer-dock" :class="{ 'is-note': noting }" aria-label="Email composer" @submit.prevent="!noting && send()">
    <template v-if="noting">
      <ComposerTabs mode="note" :disabled="noteBusy" @mode="emit('mode', $event)" />
      <p class="composer-note-hint"><FeatherIcon name="lock" :size="13" />Only your team sees this note</p>
      <slot name="note" />
    </template>
    <template v-else>
      <ReplyLock v-if="lock" :lock="lock" />
      <ComposerTabs mode="reply" :disabled="sending || busy" @mode="value => value === 'note' && moreAction('note')">
        <template #reply>
          <Dropdown :options="modeOptions" placement="top" touch-targets>
            <button type="button" class="hit-zone email-mode" aria-pressed="true" title="Reply, Reply all or Forward" :disabled="disabled">
              {{ emailModes.find(([value]) => value === draft.mode)?.[1] }}<FeatherIcon name="chevron-down" :size="13" />
            </button>
          </Dropdown>
        </template>
      </ComposerTabs>
      <div v-if="lock && draft.mode === 'reply'" class="email-actions">
        <Button class="hit-zone" :label="fieldsOpen ? 'Hide recipients & subject' : 'To, CC & subject'" variant="ghost" size="xs" :aria-expanded="fieldsOpen" @click="fieldsOpen = !fieldsOpen" />
      </div>
      <template v-if="fieldsShown">
        <div class="email-address-row">
          <FormControl v-model="draft.to" class="email-inline-field" label="To" aria-label="To" :disabled="disabled" required />
          <Button class="hit-zone" label="CC / BCC" variant="ghost" size="xs" :aria-expanded="recipientsOpen" @click="recipientsOpen = !recipientsOpen" />
        </div>
        <div v-if="recipientsOpen" class="email-cc-grid">
          <FormControl v-model="draft.cc" label="CC" :disabled="disabled" />
          <FormControl v-model="draft.bcc" label="BCC (private delivery audit)" :disabled="disabled" />
        </div>
        <FormControl v-model="draft.subject" class="email-inline-field" label="Subject" aria-label="Subject" maxlength="998" :disabled="disabled" required />
        <details class="email-signature">
          <summary class="hit-zone">Signature &amp; sender</summary>
          <p>From {{ anchor.channel_title || 'the configured email account' }}. Review recipients before sending.</p>
          <FormControl v-model="draft.signature" label="Signature" type="textarea" maxlength="2000" :disabled="disabled" />
          <Button label="Save my signature" size="xs" class="mt-2" :disabled="disabled" @click="saveSignature" />
        </details>
      </template>
      <div v-if="draft.attachments.length" class="email-attachments">
        <span v-for="(file,index) in draft.attachments" :key="file.name" class="email-attachment-chip">
          <FeatherIcon name="paperclip" :size="12" />
          <span>{{ file.filename }}</span>
          <button type="button" class="hit-zone" :aria-label="`Remove ${file.filename}`" :disabled="disabled" @click="draft.attachments.splice(index,1)"><FeatherIcon name="x" :size="12" /></button>
        </span>
      </div>
      <div class="composer-writing" @keydown="bodyKeydown">
        <FormControl v-model="draft.body" class="email-body" label="Message" aria-label="Message" type="textarea" rows="3" placeholder="Write an email reply…" :disabled="disabled" required />
      </div>
      <div class="composer-toolbar">
        <ComposerMore :actions="actions" :disabled="sending || busy" @action="moreAction">
          <template #details>From {{ anchor.channel_title || 'the configured email account' }}<p>To {{ draft.to }}</p></template>
        </ComposerMore>
        <Button class="composer-tool hit-zone" icon="paperclip" variant="ghost" aria-label="Attach files" title="Attach files" :disabled="disabled" @click="fileInput?.click()" />
        <span v-if="!isMobile" class="email-kbd-hint">Ctrl+Enter to send</span>
        <Button v-if="!locked" class="email-send composer-send hit-zone" type="submit" :label="isMobile ? '' : 'Send email'" aria-label="Send email" icon-left="send" variant="solid" :disabled="disabled || !draft.body.trim()" :loading="sending" :title="draft.body.trim() ? 'Send email · Ctrl+Enter' : 'Type a message first'" />
      </div>
      <input ref="fileInput" type="file" multiple hidden :disabled="disabled" @change="attach" />
      <p v-if="sending" role="status" class="composer-status">{{ activity }}</p>
      <ErrorMessage v-if="error" class="mx-3 mb-2" :message="error" />
      <p v-if="notice" role="status" class="composer-status mx-3 mb-2">{{ notice }}</p>
      <div v-if="locked" class="email-recovery">
        <p role="status">{{ channelStatus({status:draft.request.status,provider_context: { provider: 'Email' } }) }} · This attempt is saved. Checking its status does not send another email.</p>
        <Button v-if="draft.request.status!=='Rejected'" label="Check status" :loading="sending" @click="check" />
        <Button v-if="draft.request.status!=='Rejected' && !draft.request.action" label="Recover saved attempt" :disabled="sending" @click="recover" />
        <Button v-if="draft.request.status==='Rejected'" label="Edit rejected draft" :disabled="sending" @click="draft.request=null" />
      </div>
    </template>
  </form>
</template>
<style scoped>
.email-actions { display:flex; align-items:center; gap:8px; min-width:0; padding:2px 10px; }
.email-address-row { display:flex; align-items:center; gap:8px; min-width:0; padding:0; border-top:1px solid var(--relay-stroke); }
.email-mode { display:inline-flex; align-items:center; gap:4px; }
.email-address-row, .email-inline-field, .email-signature, .email-attachments, .email-cc-grid { margin:0 12px; }
.email-address-row > .relay-field,
.email-address-row > .email-inline-field { flex:1; min-width:0; margin:0; padding:0; border-top:0; }
.email-cc-grid { display:grid; grid-template-columns:repeat(2, minmax(0, 1fr)); gap:8px; padding:6px 0; }
.email-inline-field { border-top:1px solid var(--relay-stroke); min-height:38px; display:grid; grid-template-columns:56px minmax(0,1fr); align-items:center; gap:8px; }
.email-inline-field :deep(input) { min-height:36px; border:0; border-radius:0; background:transparent; box-shadow:none; }
.email-inline-field :deep(.relay-field__label) { margin:0; white-space:nowrap; }
.email-body { flex:1; min-width:0; }
.email-body :deep(.relay-field__label) { position:absolute; width:1px; height:1px; overflow:hidden; clip-path:inset(50%); }
.email-body :deep(textarea) { min-height:66px; max-height:150px; overflow-y:auto !important; border:0; background:transparent; padding:8px 0; box-shadow:none; }
.email-signature { font-size:12px; color:var(--relay-ink-soft); padding:4px 0; border-top:1px solid var(--relay-stroke); }
.email-signature summary { display:flex; align-items:center; min-height:28px; cursor:pointer; }
.email-signature p { margin:4px 0 8px; }
.email-attachments { display:flex; flex-wrap:wrap; gap:6px; padding:6px 0; }
.email-attachment-chip { display:inline-flex; align-items:center; gap:5px; height:24px; padding:0 8px; border:1px solid var(--relay-stroke); border-radius:999px; background:var(--relay-panel); color:var(--relay-ink); font-size:11.5px; }
.email-attachment-chip span { max-width:180px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.email-attachment-chip button { display:grid; place-items:center; width:16px; height:16px; min-width:0; min-height:0; color:var(--relay-ink-soft); }
.email-attachment-chip button:hover { color:var(--relay-ink); }
.email-kbd-hint { margin-left:auto; margin-right:8px; color:var(--relay-ink-soft); font-size:11px; white-space:nowrap; }
.email-recovery { display:flex; flex-wrap:wrap; gap:8px; margin:0 12px 10px; padding:10px 12px; border:1px solid var(--relay-stroke-strong); border-radius:8px; background:var(--relay-panel); font-size:12.5px; }
.email-recovery p { flex-basis:100%; }
.email-composer :deep(.relay-button__label) { position:static; width:auto; height:auto; clip-path:none; overflow:visible; }
@media (max-width:820px) {
  .email-cc-grid { grid-template-columns:1fr; }
  .email-body :deep(textarea) { font-size:16px; }
}
</style>
