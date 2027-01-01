<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { Avatar, Button, ErrorMessage, FeatherIcon } from '@relay/ui'
import UserAvatar from '../UserAvatar.vue'
import LoadingRows from '../LoadingRows.vue'
import TicketText from './TicketText.vue'
import { dayLabel, historyText, ticketConversation } from '../../services/ticketThread'
import { dateTime } from '../relativeTime'

// The chat's messages, the team's notes and the ticket's changes as one conversation, in the look of the inbox. A time opens
// its message in the chat. Until `chat` is read, the linked messages show.
const props = defineProps({ ticket: { type: Object, required: true }, chat: Object, settings: { type: Object, required: true }, comments: { type: Array, default: () => [] }, customer: String, chatHref: String, error: String })
const emit = defineEmits(['retry'])
const entries = computed(() => ticketConversation(props.chat?.messages || props.ticket.messages, props.comments, props.customer,
  (props.chat?.history || []).map(row => ({ ...row, text: historyText(row, props.settings) }))))
const clock = time => time ? new Date(time).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false }) : ''
const scroller = ref(null)
let atEnd = true
function scrolled() {
  const node = scroller.value
  atEnd = node.scrollHeight - node.scrollTop - node.clientHeight < 80
}
// The newest entry stays in view unless the person has scrolled up to read.
watch(() => [entries.value.length, Boolean(props.ticket.messages)], async () => {
  if (!atEnd) return
  await nextTick()
  if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight
}, { immediate: true })
function toEnd() { atEnd = true }
defineExpose({ toEnd })
</script>

<template>
  <div ref="scroller" class="ticket-thread message-thread" tabindex="0" role="region" aria-label="Conversation" @scroll.passive="scrolled">
    <LoadingRows v-if="!ticket.messages" label="Loading conversation…" />
    <ol v-else class="message-thread-content">
      <li v-if="chat?.more" class="ticket-thread__older"><a class="v1-link" :href="chatHref">Older messages are in the chat</a></li>
      <template v-for="entry in entries" :key="entry.key">
        <li v-if="entry.day" class="message-date-divider"><span>{{ dayLabel(entry.time) }}</span></li>
        <li v-if="entry.kind === 'change'" class="ticket-thread__change"><span>{{ entry.text }}</span><time :title="dateTime(entry.creation)">{{ clock(entry.time) }}</time></li>
        <li v-else-if="entry.kind === 'note'" class="note-bubble">
          <header><FeatherIcon name="lock" :size="12" /><strong>{{ entry.author }}</strong><span>internal note</span><time :title="dateTime(entry.creation)">{{ clock(entry.time) }}</time></header>
          <p><TicketText :text="entry.text" /></p>
        </li>
        <li v-else class="conversation-bubble" :class="{ 'is-group-start': entry.start, 'is-mine': entry.mine }">
          <header v-if="entry.start" class="message-group-head">
            <UserAvatar v-if="entry.user" class="message-group-avatar" :user="entry.user" :label="entry.author" /><Avatar v-else class="message-group-avatar" :label="entry.author" />
            <strong>{{ entry.author }}</strong><a class="hit-zone" :href="entry.href" title="Open in chat" :aria-label="'Open this message in the chat, ' + dateTime(entry.creation)"><time>{{ clock(entry.time) }}</time></a>
          </header>
          <p class="ticket-thread__text" :class="{ 'is-empty': !entry.text }">{{ entry.text || 'Attachment or message without text' }}<template v-if="entry.cut">…</template><a v-if="entry.cut || !entry.text" class="v1-link hit-zone" :href="entry.href">{{ entry.text ? 'Read all in chat' : 'Open in chat' }}</a></p>
          <p v-if="entry.failed" class="ticket-thread__failed">Not delivered</p>
        </li>
      </template>
      <li v-if="!entries.length && !error" class="ticket-thread__empty">{{ ticket.contact ? 'No messages yet.' : 'This ticket has no chat. Use internal notes to work on it with your team.' }}</li>
    </ol>
    <div v-if="error" class="ticket-thread__error"><ErrorMessage :message="error" /><Button label="Try again" variant="outline" @click="emit('retry')" /></div>
  </div>
</template>

<style scoped>
.ticket-thread { flex:1; min-height:0; overflow-y:auto; }
.ticket-thread:focus-visible { outline:2px solid var(--relay-accent); outline-offset:-2px; }
.message-group-head a { color:inherit; text-decoration:none; }
.message-group-head a:hover { text-decoration:underline; }
.ticket-thread__text { width:fit-content; max-width:min(100%,640px); overflow-wrap:anywhere; text-align:left; white-space:pre-wrap; }
.is-mine .ticket-thread__text { margin-left:auto; }
.ticket-thread__text.is-empty { color:var(--relay-ink-3); font-style:italic; }
.ticket-thread__text a { margin-left:6px; font-size:12.5px; font-style:normal; }
.note-bubble header { display:flex; flex-wrap:wrap; align-items:center; gap:6px; }
.note-bubble header span { font-weight:400; }
.note-bubble header time { margin-left:auto; font-weight:400; }
.note-bubble p { margin-top:3px; line-height:1.6; white-space:pre-wrap; overflow-wrap:anywhere; }
.ticket-thread__change { display:flex; align-self:center; gap:8px; max-width:100%; padding:6px 20px; color:var(--relay-ink-3); font-size:12.5px; text-align:center; }
.ticket-thread__change time { flex:none; }
.ticket-thread__older { padding:8px 20px; font-size:12.5px; text-align:center; }
.ticket-thread__failed { color:var(--relay-red); font-size:12px; font-weight:500; }
.is-mine .ticket-thread__failed { text-align:right; }
.ticket-thread__empty { padding:40px 24px; color:var(--relay-ink-3); font-size:13.5px; text-align:center; }
.ticket-thread__error { display:flex; flex-direction:column; align-items:flex-start; gap:8px; padding:12px 20px; }
</style>
