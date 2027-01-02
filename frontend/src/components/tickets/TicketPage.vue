<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Avatar, Button, ErrorMessage, FeatherIcon } from '@relay/ui'
import LoadingRows from '../LoadingRows.vue'
import ChatPanel from '../messages/ChatPanel.vue'
import TicketAssignee from './TicketAssignee.vue'
import TicketComposer from './TicketComposer.vue'
import TicketDetails from './TicketDetails.vue'
import TicketEarlier from './TicketEarlier.vue'
import TicketMessage from './TicketMessage.vue'
import TicketNeed from './TicketNeed.vue'
import { useMobileLayout } from '../../composables/useMobileLayout'
import { useRealtimeRefresh } from '../../composables/useRealtimeRefresh'
import { coreApi } from '../../services/coreApi'
import { linkedTitle } from '../../services/linkedTitle'
import { recordTitle } from '../../services/recordTitle'
import { ticketCommentsStore } from '../../services/ticketComments'
import { customerNames, shortName, waitingLook } from '../../services/ticketPanel'
import { isClosed } from '../../services/ticketSettings'
import { entryTime, fileLabel, pageEntries, ticketChatStore, ticketEntries, wholeMessages } from '../../services/ticketThread'

// One ticket on a page of its own: what is needed, the customer's last message and the answer box. Everything else is
// folded away or in the details drawer. `change(name, values)` saves a change and says whether it worked.
const props = defineProps({ ticket: { type: Object, required: true }, settings: { type: Object, required: true }, capabilities: Object, busy: Boolean, saving: Boolean, aiEnabled: Boolean, error: String, back: String, next: Object, change: { type: Function, required: true } })
const emit = defineEmits(['close', 'refresh', 'next', 'split'])
const isMobile = useMobileLayout()
const me = window.frappe?.session?.user || ''
const root = ref(null), heading = ref(null), nextButton = ref(null), earlierList = ref(null), details = ref(false), unfolded = ref(false)
const notes = ticketCommentsStore(coreApi), { comments, error: notesError, sending: noting } = notes
const chats = ticketChatStore(coreApi), { chat, error: chatError } = chats
const whole = wholeMessages(coreApi)
const loadChat = () => Promise.all([notes.load(), chats.load()])
watch(() => props.ticket.name, name => { details.value = false; unfolded.value = false; notes.open(name); chats.open(name); nextTick(() => { root.value?.scrollTo(0, 0); heading.value?.focus({ preventScroll: true }) }) }, { immediate: true })
watch(() => props.ticket.contact, contact => whole.open(contact), { immediate: true })
// A status or an owner changed here is a line of the history; another ticket loads anyway.
watch(() => [props.ticket.name, props.ticket.ticket_status, props.ticket.assigned_to], ([name], [before]) => { if (name === before && chat.value) chats.load() })
// A customer's answer is a message of the chat, so it comes without a ticket event.
useRealtimeRefresh([], ['tickets', 'messages'], loadChat)

const title = computed(() => recordTitle(props.ticket, 'Ticket'))
const loaded = computed(() => Boolean(props.ticket.messages))
const closed = computed(() => isClosed(props.settings, props.ticket))
const firstOpen = computed(() => props.settings.statuses.find(row => row.state === 'Open')?.name)
const person = computed(() => props.ticket.contact_title || (props.ticket.contact ? linkedTitle('Relay Contact', props.ticket.contact, 'Customer') : ''))
const business = computed(() => props.ticket.business_title || (props.ticket.business_name ? linkedTitle(props.ticket.business_doctype, props.ticket.business_name) : ''))
const customer = computed(() => customerNames(person.value, business.value))
const firstName = computed(() => shortName(person.value) || 'Customer')
const now = ref(Date.now())
const waiting = computed(() => closed.value ? null : waitingLook(chat.value?.waiting_since, now.value))
let clock
onMounted(() => { clock = setInterval(() => { now.value = Date.now() }, 60000) })
onBeforeUnmount(() => clearInterval(clock))

const messages = computed(() => chat.value?.messages || props.ticket.messages || [])
const entries = computed(() => ticketEntries(messages.value, comments.value, person.value || 'Customer'))
const shown = computed(() => pageEntries(entries.value))
watch(() => [shown.value.last, shown.value.answer, props.ticket.contact], () => whole.show([shown.value.last, shown.value.answer].filter(Boolean)), { immediate: true })
const newest = computed(() => messages.value.at(-1)?.message || '')
const chatHref = computed(() => newest.value ? '#/messages?message=' + encodeURIComponent(newest.value) : '')
const aiShown = computed(() => Boolean(props.aiEnabled && props.ticket.conversation_key && props.ticket.company))
const aiReplying = computed(() => Boolean(aiShown.value && !props.ticket.ai_disabled && props.ticket.can_take_over && !closed.value))
const people = computed(() => (props.ticket.mentions || []).map(user => linkedTitle('User', user, '')).filter(Boolean))
const answerBy = computed(() => shown.value.answer?.user === me && me ? 'You' : shown.value.answer?.author)
const answerText = computed(() => shown.value.answer?.text || fileLabel(shown.value.answer, whole.rows.get(shown.value.answer.key)))

function sent() { loadChat(); emit('refresh') }
async function belongs(entry) {
  if (await props.change('belongs', { messages: JSON.stringify([entry.key]) })) loadChat()
}
async function done() {
  if (!await props.change('close')) return
  details.value = false
  await nextTick()
  nextButton.value?.$el.focus()
}
// Escape leaves the ticket, but never while the person is writing or a list is open.
function escape(event) {
  if (!event.defaultPrevented && !event.target.closest('input, textarea, select, [role=menu], [role=dialog]')) emit('close')
}
</script>

<template>
  <section class="ticket-view" :aria-label="'Ticket ' + ticket.name" :aria-busy="busy" @keydown.esc="escape">
    <div ref="root" class="ticket-view__scroll">
      <header class="ticket-view__bar">
        <button type="button" class="ticket-view__back hit-zone" :aria-label="'Back to ' + back.toLowerCase()" @click="emit('close')"><FeatherIcon name="chevron-left" :size="18" /><span>{{ back }}</span></button>
        <Button icon="info" variant="ghost" class="ticket-view__details hit-zone" aria-label="Ticket details" title="Details" :aria-expanded="details" @click="details = !details" />
        <Button v-if="closed && ticket.can_edit && firstOpen" label="Open again" variant="outline" class="ticket-view__action" :disabled="busy" @click="change('status', { status: firstOpen })" />
        <Button v-if="next" ref="nextButton" :label="isMobile ? 'Next' : 'Next ticket'" aria-label="Next ticket" :variant="closed ? 'solid' : 'outline'" class="ticket-view__action" @click="emit('next')" />
        <Button v-if="!closed && ticket.can_edit" label="Done" icon-left="check" variant="solid" class="ticket-view__action" :disabled="busy" @click="done" />
      </header>
      <div class="ticket-view__page">
        <div class="ticket-view__top">
          <h1 ref="heading" tabindex="-1">{{ title }}</h1>
          <div class="ticket-view__meta">
            <Avatar v-if="customer" :label="person || business" />
            <p><span>{{ customer || (loaded ? 'No customer' : '') }}</span><template v-if="waiting"> · <b :class="{ 'is-late': waiting.late }">waiting {{ waiting.label }}</b></template><template v-else-if="closed"> · <span>done</span></template></p>
            <TicketAssignee :ticket="ticket" :busy="saving" @assign="user => change('assign', { user })" @take="change('take')" />
          </div>
        </div>
        <ErrorMessage v-if="error" :message="error" />
        <TicketNeed :ticket="ticket" />
        <LoadingRows v-if="!loaded" label="Loading the ticket…" :count="2" />
        <template v-else>
          <section v-if="shown.last" class="ticket-view__last" aria-label="Last message">
            <h2>Last message from {{ shown.last.incoming ? firstName : shown.last.user === me ? 'you' : shown.last.author }} · <time :datetime="shown.last.creation">{{ entryTime(shown.last.creation).full }}</time></h2>
            <TicketMessage :entry="shown.last" :snapshot="whole.rows.get(shown.last.key)" />
            <div v-if="shown.last.unmatched && ticket.can_edit" class="ticket-view__unmatched"><span>{{ firstName }} has more than one open ticket.</span><Button label="Belongs to this ticket" variant="outline" size="xs" class="hit-zone" :disabled="busy" @click="belongs(shown.last)" /></div>
          </section>
          <p v-if="shown.answer" class="ticket-view__answer"><FeatherIcon name="corner-up-left" :size="16" /><span>{{ answerBy }} answered {{ entryTime(shown.answer.creation).full }}: {{ answerText }}</span><b v-if="shown.answer.failed">Not delivered</b></p>
          <p v-if="!ticket.contact && !shown.last" class="ticket-view__plain">This ticket has no chat. Work on it with your team in internal notes.</p>
          <div v-if="chatError || (notesError && !noting && !comments.length)" class="ticket-view__failed"><ErrorMessage :message="chatError || notesError" /><Button label="Try again" variant="outline" @click="loadChat" /></div>
          <TicketEarlier ref="earlierList" v-model:open="unfolded" :ticket="ticket.name" :entries="shown.earlier" :snapshots="whole.rows" :more="Boolean(chat?.more)" :chat-href="chatHref" :editable="Boolean(ticket.can_edit)" :busy="busy" :people="people" @show="whole.show" @belongs="belongs" />
          <TicketComposer :key="ticket.name" class="ticket-view__composer" :ticket="ticket" :customer="firstName" :newest="newest" :notes="notes" :capabilities="capabilities" :ai-enabled="aiEnabled" :ai-replying="aiReplying" :busy="busy" @sent="sent" @noted="earlierList?.reveal()" @take-over="change('claim')" />
        </template>
      </div>
    </div>
    <ChatPanel v-if="details" class="ticket-view__drawer" title="Details" @close="details = false" @keydown.esc.stop>
      <TicketDetails :ticket="ticket" :settings="settings" :chat="chat" :entries="entries" :customer="person || business" :chat-href="chatHref" :ai-shown="aiShown" :busy="busy" :change="change" @split="row => { loadChat(); emit('split', row) }" />
    </ChatPanel>
  </section>
</template>

<style scoped>
.ticket-view { position:relative; display:flex; min-width:0; min-height:0; background:var(--relay-layer); color:var(--relay-ink); }
.ticket-view__scroll { flex:1; min-width:0; overflow-y:auto; scrollbar-width:thin; scrollbar-color:var(--relay-stroke-strong) transparent; }
.ticket-view__bar { position:sticky; top:0; z-index:3; display:flex; align-items:center; gap:12px; height:64px; padding:0 32px; background:var(--relay-layer); }
.ticket-view__back { display:inline-flex; align-items:center; gap:6px; margin-right:auto; border-radius:6px; color:var(--relay-ink-3); font-size:14px; font-weight:500; }
.ticket-view__back:hover { color:var(--relay-ink); }
.ticket-view__back:focus-visible { outline:2px solid var(--relay-accent); outline-offset:4px; }
.ticket-view__details { width:36px; height:36px; color:var(--relay-ink-3); }
.ticket-view__action { height:36px; padding:0 14px; border-radius:8px; font-size:14px; }
.ticket-view__page { display:flex; flex-direction:column; gap:22px; width:100%; max-width:828px; margin:0 auto; padding:10px 24px 40px; }
h1 { font-size:26px; font-weight:600; line-height:34px; overflow-wrap:anywhere; }
h1:focus { outline:0; }
.ticket-view__meta { display:flex; align-items:center; gap:8px; min-height:30px; margin-top:6px; color:var(--relay-ink-3); font-size:15px; line-height:24px; }
.ticket-view__meta > :deep(.relay-avatar) { width:24px; height:24px; font-size:9.5px; }
.ticket-view__meta p { flex:1; min-width:0; overflow-wrap:anywhere; }
.ticket-view__meta b { color:var(--relay-warning-ink); font-weight:600; white-space:nowrap; }
.ticket-view__meta b.is-late { color:var(--relay-red); }
.ticket-view__last { padding-left:18px; border-left:3px solid var(--relay-stroke-strong); font-size:16px; line-height:25px; }
.ticket-view__last h2 { margin-bottom:4px; color:var(--relay-ink-3); font-size:13px; font-weight:400; line-height:20px; }
.ticket-view__unmatched { display:flex; flex-wrap:wrap; align-items:center; gap:10px; margin-top:8px; color:var(--relay-ink-3); font-size:13px; }
.ticket-view__answer { display:flex; align-items:center; gap:8px; margin-top:-8px; color:var(--relay-ink-3); font-size:14px; }
.ticket-view__answer > :deep(svg) { flex:none; }
.ticket-view__answer span { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.ticket-view__answer b { flex:none; color:var(--relay-red); font-weight:500; }
.ticket-view__plain { color:var(--relay-ink-3); font-size:15px; }
.ticket-view__failed { display:flex; align-items:center; gap:12px; }
.ticket-view__drawer { position:absolute; inset:0 0 0 auto; z-index:7; width:380px; max-width:calc(100% - 24px); box-shadow:var(--relay-shadow-2); }
@media (max-width:820px) {
  .ticket-view { position:fixed; inset:0; z-index:55; padding-top:env(safe-area-inset-top); }
  .ticket-view__scroll { display:flex; flex-direction:column; }
  .ticket-view__bar { flex:none; gap:8px; height:56px; padding:0 16px 0 10px; }
  .ticket-view__page { flex:1 0 auto; gap:18px; padding:4px 16px 0; }
  .ticket-view__composer { position:sticky; bottom:max(10px,env(safe-area-inset-bottom)); z-index:2; margin:auto 0 10px; box-shadow:0 0 0 12px var(--relay-layer); }
  h1 { font-size:22px; line-height:29px; }
  .ticket-view__meta { flex-wrap:wrap; }
  .ticket-view__meta p { flex-basis:calc(100% - 40px); }
  .ticket-view__drawer { position:fixed; inset:0; z-index:60; width:auto; max-width:none; }
}
</style>
