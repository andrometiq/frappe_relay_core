<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { Button, ErrorMessage, FeatherIcon } from '@relay/ui'
import ChatPanel from '../messages/ChatPanel.vue'
import TicketAssignee from './TicketAssignee.vue'
import TicketComposer from './TicketComposer.vue'
import TicketDetails from './TicketDetails.vue'
import TicketStatus from './TicketStatus.vue'
import TicketThread from './TicketThread.vue'
import { useMobileLayout, useWideScreen, DOCKED_PANEL_WIDTH } from '../../composables/useMobileLayout'
import { useRealtimeRefresh } from '../../composables/useRealtimeRefresh'
import { coreApi } from '../../services/coreApi'
import { linkedTitle } from '../../services/linkedTitle'
import { recordTitle } from '../../services/recordTitle'
import { ticketCommentsStore } from '../../services/ticketComments'
import { isClosed } from '../../services/ticketSettings'
import { ticketChatStore } from '../../services/ticketThread'
import { waitingLook } from '../../services/ticketPanel'
import { relativeTime } from '../relativeTime'

// An open ticket: its state in the header, the conversation with the composer, and the details beside it. A full-screen page on phones.
const props = defineProps({ ticket: Object, settings: Object, busy: Boolean, aiEnabled: Boolean, error: String, back: String, next: Object })
const emit = defineEmits(['update', 'close', 'refresh', 'next'])
const details = defineModel('details', { type: Boolean, default: false })
const isMobile = useMobileLayout(), docked = useWideScreen(DOCKED_PANEL_WIDTH)
const root = ref(null), thread = ref(null)
const notes = ticketCommentsStore(coreApi)
const { comments, error: notesError, sending: noting } = notes
const chats = ticketChatStore(coreApi)
const { chat, error: chatError } = chats
const loadNotes = () => Promise.all([notes.load(), chats.load()])
watch(() => props.ticket.name, name => { notes.open(name); chats.open(name); thread.value?.toEnd() }, { immediate: true })
// The change itself is a line of the conversation; the same ticket only, as another one loads anyway.
watch(() => [props.ticket.name, props.ticket.ticket_status, props.ticket.assigned_to], ([name], [before]) => { if (name === before && chat.value) chats.load() })
// A customer's answer is a message of the chat, so it comes without a ticket event.
useRealtimeRefresh([], ['tickets', 'messages'], loadNotes)

const title = computed(() => recordTitle(props.ticket, 'Ticket'))
const loaded = computed(() => Boolean(props.ticket.messages))
const closed = computed(() => isClosed(props.settings, props.ticket))
const firstOpen = computed(() => props.settings.statuses.find(row => row.state === 'Open')?.name)
const customer = computed(() => props.ticket.contact_title || linkedTitle('Relay Contact', props.ticket.contact, 'Contact'))
const record = computed(() => props.ticket.business_name ? linkedTitle(props.ticket.business_doctype, props.ticket.business_name) : props.ticket.contact_title)
const meta = computed(() => [props.ticket.name, props.ticket.ticket_type, record.value, props.ticket.creation && 'opened ' + relativeTime(props.ticket.creation).toLowerCase()].filter(Boolean).join(' · '))
const waiting = computed(() => waitingLook(chat.value?.waiting_since))
const newest = computed(() => (chat.value?.messages || props.ticket.messages || []).at(-1)?.message || '')
const chatHref = computed(() => newest.value ? '#/messages?message=' + encodeURIComponent(newest.value) : '')
const aiShown = computed(() => Boolean(props.aiEnabled && props.ticket.conversation_key && props.ticket.company))
const aiReplying = computed(() => Boolean(aiShown.value && !props.ticket.ai_disabled && props.ticket.can_take_over && !closed.value))

function sent() {
  thread.value?.toEnd()
  loadNotes()
  emit('refresh')
}
// Escape leaves the ticket, but never while the person is writing.
function escape(event) {
  if (!event.defaultPrevented && !event.target.closest('input, textarea, [role=menu]')) emit('close')
}
onMounted(async () => {
  if (!isMobile.value) return
  await nextTick()
  root.value?.querySelector('.ticket-view__back')?.focus()
})
</script>

<template>
  <section ref="root" class="ticket-view" :class="{ 'is-sheet': isMobile }" :aria-label="'Ticket ' + ticket.name" :role="isMobile ? 'dialog' : undefined" :aria-modal="isMobile || undefined" :aria-busy="busy" @keydown.esc="escape">
    <header class="ticket-view__head">
      <div class="ticket-view__title">
        <button v-if="back" type="button" class="ticket-view__back" :aria-label="back" :title="back" @click="emit('close')"><FeatherIcon name="chevron-left" :size="20" /></button>
        <h2 :title="title">{{ title }}</h2>
        <template v-if="!isMobile && ticket.can_edit">
          <Button v-if="!closed" label="Close ticket" icon-left="check" variant="outline" :disabled="busy" @click="emit('update', 'close_and_release')" />
          <Button v-else-if="firstOpen" label="Reopen" icon-left="refresh-cw" variant="outline" :disabled="busy" @click="emit('update', 'update_status', { status: firstOpen })" />
        </template>
        <Button icon="info" variant="ghost" class="ticket-view__info" aria-label="Ticket details" title="Ticket details" :aria-pressed="details" @click="details = !details" />
      </div>
      <div class="ticket-view__state">
        <TicketStatus :ticket="ticket" :settings="settings" :busy="busy" @pick="status => emit('update', 'update_status', { status })" />
        <TicketAssignee :ticket="ticket" :busy="busy" @assign="user => emit('update', 'assign', { user })" @take="emit('update', 'take')" />
        <span v-if="waiting && !isMobile" class="ticket-view__waiting" :class="{ 'is-late': waiting.late }" title="The customer waits for an answer">{{ waiting.label }}</span>
        <span v-if="!isMobile" class="ticket-view__meta" :title="meta">{{ meta }}</span>
        <template v-else-if="ticket.can_edit">
          <Button v-if="!closed" class="ticket-view__close hit-zone" label="Close" icon-left="check" variant="outline" aria-label="Close ticket" :disabled="busy" @click="emit('update', 'close_and_release')" />
          <Button v-else-if="firstOpen" class="ticket-view__close hit-zone" label="Reopen" variant="outline" :disabled="busy" @click="emit('update', 'update_status', { status: firstOpen })" />
        </template>
      </div>
    </header>
    <div class="ticket-view__body">
      <div class="ticket-view__main">
        <button v-if="ticket.brief && !details" type="button" class="ticket-view__brief" aria-label="Show the summary and details" @click="details = true"><FeatherIcon name="file-text" :size="15" /><span>{{ ticket.brief }}</span><FeatherIcon name="chevron-right" :size="15" /></button>
        <div v-if="error" class="ticket-view__error"><ErrorMessage :message="error" /></div>
        <TicketThread ref="thread" :key="ticket.name" :ticket="ticket" :chat="chat" :settings="settings" :comments="comments" :customer="customer" :chat-href="chatHref" :error="chatError || (comments.length || noting ? '' : notesError)" @retry="loadNotes" />
        <div v-if="closed && next" class="ticket-view__next" role="status"><span>This ticket is closed.</span><Button label="Next ticket" icon-right="chevron-right" variant="solid" @click="emit('next')" /></div>
        <TicketComposer v-if="loaded" :key="ticket.name" :ticket="ticket" :customer="customer" :newest="newest" :notes="notes" :ai-enabled="aiEnabled" :ai-replying="aiReplying" :busy="busy" @sent="sent" @noted="thread?.toEnd()" @take-over="emit('update', 'claim')" />
      </div>
      <ChatPanel v-if="details" class="ticket-view__details" :class="{ 'is-overlay': !docked && !isMobile }" title="Details" :take-focus="!docked" @close="details = false" @keydown.esc.stop>
        <TicketDetails :ticket="ticket" :customer="customer" :chat-href="chatHref" :ai-shown="aiShown" :busy="busy" @update="(method, values) => emit('update', method, values)" />
      </ChatPanel>
    </div>
  </section>
</template>

<style scoped>
.ticket-view { display:flex; flex:1; flex-direction:column; min-width:0; min-height:0; background:var(--relay-layer); }
.ticket-view__head { display:flex; flex:none; flex-direction:column; gap:6px; padding:10px 14px 10px 20px; border-bottom:1px solid var(--relay-stroke); }
.ticket-view__title, .ticket-view__state { display:flex; align-items:center; gap:8px; min-width:0; }
.ticket-view__title h2 { flex:1; min-width:0; overflow:hidden; color:var(--relay-ink); font-size:16px; font-weight:600; line-height:24px; text-overflow:ellipsis; white-space:nowrap; }
.ticket-view__back { display:grid; flex:none; place-items:center; width:32px; height:32px; margin-left:-8px; border-radius:6px; color:var(--relay-ink-2); }
.ticket-view__back:hover { background:var(--relay-hover); }
.ticket-view__info[aria-pressed=true] { background:var(--relay-hover); }
.ticket-view__waiting { flex:none; color:var(--relay-ink-2); font-size:12.5px; font-weight:500; }
.ticket-view__waiting.is-late { color:var(--relay-red); }
.ticket-view__state > :is(.ticket-status,.ticket-assignee) { flex:none; }
.ticket-view__meta { flex:1 1 0; min-width:0; overflow:hidden; color:var(--relay-ink-3); font-size:12.5px; text-overflow:ellipsis; white-space:nowrap; }
.ticket-view__state :deep(.ticket-control) { display:inline-flex; align-items:center; gap:7px; max-width:210px; height:28px; padding:0 8px; border:1px solid var(--relay-stroke); border-radius:6px; color:var(--relay-ink); font-size:13px; font-weight:500; }
.ticket-view__state :deep(.ticket-control > span:not(.ticket-dot,.relay-avatar)) { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.ticket-view__state :deep(.ticket-control > svg) { flex:none; color:var(--relay-ink-3); }
.ticket-view__state :deep(button.ticket-control:hover:not(:disabled)) { background:var(--relay-hover); }
.ticket-view__state :deep(.ticket-control:focus-visible) { outline:2px solid var(--relay-accent); outline-offset:1px; }
.ticket-view__state :deep(.ticket-control.is-static) { padding-inline:0; border-color:transparent; }
.ticket-view__state :deep(.relay-avatar) { width:18px; height:18px; font-size:8.5px; }
.ticket-view__state :deep(.relay-avatar[data-status]::after) { display:none; }
.ticket-view__state :deep(.ticket-dot) { flex:none; width:8px; height:8px; border-radius:50%; background:var(--relay-ink-soft); }
.ticket-view__state :deep(.ticket-dot[data-theme-colour=blue]) { background:var(--relay-accent); }
.ticket-view__state :deep(.ticket-dot[data-theme-colour=green]) { background:var(--relay-green); }
.ticket-view__state :deep(.ticket-dot[data-theme-colour=red]) { background:var(--relay-red); }
.ticket-view__body { position:relative; display:flex; flex:1; min-height:0; }
.ticket-view__main { display:flex; flex:1; flex-direction:column; min-width:0; min-height:0; }
.ticket-view__brief { display:flex; flex:none; align-items:center; gap:8px; width:100%; padding:9px 20px; border-bottom:1px solid var(--relay-stroke); background:var(--relay-panel); color:var(--relay-ink-2); font-size:13px; text-align:left; }
.ticket-view__brief > span { flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.ticket-view__brief > svg { flex:none; color:var(--relay-ink-3); }
.ticket-view__brief:hover { background:var(--relay-hover); }
.ticket-view__brief:focus-visible { outline:2px solid var(--relay-accent); outline-offset:-2px; }
.ticket-view__error { padding:10px 20px 0; }
.ticket-view__next { display:flex; flex:none; align-items:center; gap:12px; margin:0 16px 8px; padding:8px 8px 8px 14px; border-radius:8px; background:var(--surface-green-1); color:var(--relay-green); font-size:13px; font-weight:500; }
.ticket-view__next > span { flex:1; }
.ticket-view__details.is-overlay { position:absolute; inset:0 0 0 auto; z-index:7; max-width:calc(100% - 24px); box-shadow:var(--relay-shadow-2); }
@media (max-width:768px) {
  .ticket-view.is-sheet { position:fixed; inset:0; z-index:55; padding-top:env(safe-area-inset-top); }
  .ticket-view__head { gap:4px; padding:4px 8px 8px; }
  .ticket-view__back { margin:0; }
  .ticket-view__state { padding:0 4px 0 8px; }
  .ticket-view__state > :is(.ticket-status,.ticket-assignee) { flex:0 1 auto; min-width:0; }
  .ticket-view__state :deep(.ticket-control) { height:32px; max-width:160px; }
  .ticket-view__state .ticket-view__close { flex:none; height:32px; margin-left:auto; }
  .ticket-view__brief { padding-inline:16px; }
}
</style>
