<script setup>
import { computed, ref, watch } from 'vue'
import { FeatherIcon } from '@relay/ui'
import AttachmentViewer from '../AttachmentViewer.vue'
import MessageContent from '../MessageContent.vue'
import { messageData } from '../messageContent'
import { fileLabel } from '../../services/ticketThread'

// One whole message of the chat: its text and its file as a link that shows the file here. `snapshot` is the message as the
// chat has it; until it is read, the shortened text shows.
const props = defineProps({ entry: { type: Object, required: true }, snapshot: Object, open: Boolean })
const shown = ref(props.open)
watch(() => props.entry.key, () => { shown.value = props.open })
const data = computed(() => props.snapshot ? messageData(props.snapshot) : null)
const file = computed(() => fileLabel(props.entry, props.snapshot))
const plain = computed(() => props.entry.whole || !data.value || file.value)
const text = computed(() => file.value && data.value ? data.value.caption : props.entry.text === file.value ? '' : props.entry.text)
</script>

<template>
  <div class="ticket-message">
    <template v-if="plain">
      <p v-if="text">{{ text }}</p>
      <button v-if="file" type="button" class="ticket-message__file hit-zone" :aria-expanded="shown" :disabled="!data" @click="shown = !shown"><FeatherIcon name="file" :size="16" /><span>{{ file }}</span></button>
      <AttachmentViewer v-if="file && shown && data" :message="snapshot" :data="data" />
    </template>
    <MessageContent v-else :message="snapshot" :show-reply-reference="false" :show-reactions="false" />
  </div>
</template>

<style scoped>
.ticket-message { display:flex; flex-direction:column; align-items:flex-start; gap:6px; min-width:0; overflow-wrap:anywhere; }
.ticket-message p { white-space:pre-wrap; }
.ticket-message > :deep(.message-content) { max-width:100%; font-size:inherit; line-height:inherit; }
.ticket-message__file { display:inline-flex; align-items:center; gap:7px; max-width:100%; border-radius:4px; color:var(--relay-accent-text); font-size:14px; font-weight:500; line-height:20px; text-align:left; }
.ticket-message__file > :deep(svg) { flex:none; }
.ticket-message__file:hover:not(:disabled) { text-decoration:underline; }
.ticket-message__file:focus-visible { outline:2px solid var(--relay-accent); outline-offset:2px; }
</style>
