<script setup>
import { onBeforeUnmount, ref } from 'vue'
import { Button, FeatherIcon, FormControl, toast } from '@relay/ui'
import { coreApi } from '../../services/coreApi'
import { stableSubmission } from '../../services/submission'
import { readBase64 } from '../../services/templateMedia'
import { MAX_FEEDBACK_FILES, feedbackFileURL, feedbackSubmission, isFeedbackImage, learnNote, recorderType, transcriptNote, voiceFileName } from '../../services/messageFeedback'

/** Saved feedback under one message and, while open, the box to give more. A save comes back over Socket.IO. */
const props = defineProps({ message: { type: Object, required: true }, open: Boolean })
const emit = defineEmits(['close'])
const text = ref(''), files = ref([]), busy = ref(false), error = ref(''), recording = ref(false)
const imageInput = ref(null), fileInput = ref(null)
let recorder = null

function add(items) {
  if (files.value.length + items.length > MAX_FEEDBACK_FILES) { error.value = `Attach at most ${MAX_FEEDBACK_FILES} files`; return }
  error.value = ''
  files.value = [...files.value, ...items]
}
function pick(event) {
  const picked = [...event.target.files]
  event.target.value = ''
  add(picked.map(file => ({ file, filename: file.name, size: file.size, voice: false })))
}
async function toggleRecording() {
  if (recording.value) { recorder?.stop(); return }
  if (files.value.some(item => item.voice)) { error.value = 'Remove the voice note to record a new one'; return }
  let stream
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    const chunks = []
    const type = recorderType(value => MediaRecorder.isTypeSupported?.(value))
    recorder = new MediaRecorder(stream, type ? { mimeType: type } : undefined)
    recorder.ondataavailable = event => { if (event.data.size) chunks.push(event.data) }
    recorder.onstop = () => {
      stream.getTracks().forEach(track => track.stop())
      recording.value = false
      try {
        const blob = new Blob(chunks, { type: recorder.mimeType })
        add([{ file: blob, filename: voiceFileName(recorder.mimeType), size: blob.size, voice: true }])
      } catch (e) { error.value = e.message }
    }
    recorder.start()
    recording.value = true
    error.value = ''
  } catch {
    stream?.getTracks().forEach(track => track.stop())
    error.value = 'Allow the microphone to record a voice note.'
  }
}
onBeforeUnmount(() => { if (recording.value) recorder?.stop() })
function cancel() {
  if (recording.value) recorder?.stop()
  text.value = ''; files.value = []; error.value = ''
  emit('close')
}
async function save() {
  if (busy.value || recording.value || (!text.value.trim() && !files.value.length)) return
  busy.value = true
  error.value = ''
  try {
    const payload = feedbackSubmission(props.message.name, text.value, files.value)
    const encoded = await Promise.all(files.value.map(async item =>
      ({ filename: item.filename, voice: item.voice ? 1 : 0, content_base64: await readBase64(item.file) })))
    const saved = await stableSubmission('relay-message-feedback', payload, key =>
      coreApi('message_feedback.add', { message: payload.message, text: payload.text, files: encoded, request_key: key }, true))
    text.value = ''; files.value = []
    if (learnNote(saved)) toast(learnNote(saved))
    emit('close')
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="message-feedback" aria-label="Feedback" @pointerdown.stop>
    <article v-for="item in message.feedback" :key="item.name" class="message-feedback-item">
      <header><FeatherIcon name="message-circle" :size="13" /><strong>{{ item.given_by_name }}</strong>
        <small v-if="item.memory" title="Saved as a fact the Relay AI uses in later replies">Learned</small></header>
      <p v-if="item.text">{{ item.text }}</p>
      <p v-if="item.transcript" class="message-feedback-transcript">{{ item.transcript }}</p>
      <small v-else-if="transcriptNote(item)">{{ transcriptNote(item) }}</small>
      <small v-if="learnNote(item)" class="message-feedback-note">{{ learnNote(item) }}</small>
      <div v-if="item.files.length" class="message-feedback-files">
        <template v-for="file in item.files" :key="file.name">
          <audio v-if="file.voice" controls preload="none" :src="feedbackFileURL(file)" :aria-label="'Voice note from ' + item.given_by_name" />
          <a v-else-if="isFeedbackImage(file)" :href="feedbackFileURL(file)" target="_blank" rel="noopener"><img :src="feedbackFileURL(file)" :alt="file.file_name" loading="lazy"></a>
          <a v-else :href="feedbackFileURL(file, true)"><FeatherIcon name="file" :size="13" />{{ file.file_name }}</a>
        </template>
      </div>
    </article>
    <form v-if="open" class="message-feedback-box" @submit.prevent="save" @keydown.esc.stop="cancel">
      <FormControl v-model="text" type="textarea" :rows="2" placeholder="Feedback on this message" aria-label="Feedback" :disabled="busy" />
      <ul v-if="files.length" class="message-feedback-picked">
        <li v-for="(item, index) in files" :key="index"><FeatherIcon :name="item.voice ? 'mic' : 'file'" :size="13" /><span>{{ item.voice ? 'Voice note' : item.filename }}</span>
          <Button icon="x" variant="ghost" size="xs" :aria-label="'Remove ' + item.filename" :disabled="busy" @click="files.splice(index, 1)" /></li>
      </ul>
      <div class="message-feedback-tools">
        <Button :icon="recording ? 'square' : 'mic'" :label="recording ? 'Stop' : ''" :theme="recording ? 'red' : 'gray'" variant="ghost"
          :aria-label="recording ? 'Stop recording' : 'Record a voice note'" :title="recording ? 'Stop recording' : 'Record a voice note'" :disabled="busy" @click="toggleRecording" />
        <Button icon="image" variant="ghost" aria-label="Add images" title="Add images" :disabled="busy || recording" @click="imageInput.click()" />
        <Button icon="paperclip" variant="ghost" aria-label="Attach files" title="Attach files" :disabled="busy || recording" @click="fileInput.click()" />
        <input ref="imageInput" type="file" accept="image/*" multiple hidden @change="pick">
        <input ref="fileInput" type="file" multiple hidden @change="pick">
        <Button label="Cancel" variant="ghost" class="message-feedback-cancel" :disabled="busy" @click="cancel" />
        <Button label="Save" variant="solid" type="submit" :loading="busy" :disabled="recording || (!text.trim() && !files.length)" />
      </div>
      <p v-if="error" class="message-feedback-error" role="alert">{{ error }}</p>
    </form>
  </section>
</template>

<style scoped>
.message-feedback { display:flex; flex-direction:column; gap:6px; margin-top:6px; padding-top:6px; border-top:1px solid var(--outline-gray-2); font-size:13px; }
.message-feedback-item header { display:flex; align-items:center; gap:6px; color:var(--ink-gray-6); font-size:12px; }
.message-feedback-item header small { margin-left:auto; color:var(--ink-gray-5); }
.message-feedback-item p { margin:2px 0; white-space:pre-wrap; overflow-wrap:anywhere; }
.message-feedback-transcript { font-style:italic; color:var(--ink-gray-7); }
.message-feedback-files { display:flex; flex-wrap:wrap; align-items:center; gap:6px; margin-top:4px; }
.message-feedback-files audio { height:32px; max-width:100%; }
.message-feedback-files img { width:64px; height:64px; object-fit:cover; border-radius:6px; }
.message-feedback-files a { display:inline-flex; align-items:center; gap:4px; overflow-wrap:anywhere; }
.message-feedback-picked { display:flex; flex-wrap:wrap; gap:4px; margin:0; padding:0; list-style:none; }
.message-feedback-picked li { display:inline-flex; align-items:center; gap:4px; max-width:100%; padding:0 2px 0 6px; border:1px solid var(--outline-gray-2); border-radius:999px; }
.message-feedback-picked span { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; max-width:160px; }
.message-feedback-tools { display:flex; flex-wrap:wrap; align-items:center; gap:4px; }
.message-feedback-cancel { margin-left:auto; }
.message-feedback-error { margin:0; color:var(--ink-red-4); }
.message-feedback-note { display:block; color:var(--ink-gray-6); }
</style>
