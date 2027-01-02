<script setup>
import { useLoadMore } from '../../composables/useLoadMore';
import { readableName } from '../../services/recordTitle'
import { channelStatus } from '../../services/channelComposition';
import { deliveryReason } from '../../services/deliveryReason';
import { useMessageInfo } from "../../composables/useMessageInfo";
import ThreadSkeleton from "./ThreadSkeleton.vue";
import ReadByBubble from "./ReadByBubble.vue";
import { useRealtimeRefresh } from "../../composables/useRealtimeRefresh";
import MessageMenu from "./MessageMenu.vue";
import ReactionPicker from "./ReactionPicker.vue";
import MessageInfoDialog from "./MessageInfoDialog.vue";
import MessageFeedback from "./MessageFeedback.vue";
import { canGiveFeedback } from "../../services/messageFeedback";
import { useMobileLayout } from "../../composables/useMobileLayout";
import { ref, computed, watch, nextTick, onMounted, onBeforeUnmount, inject } from "vue";
import { Avatar, Button, FeatherIcon } from "@relay/ui";
import { coreApi } from "../../services/coreApi";
import MessageContent from "../MessageContent.vue";
import { messageData, objectValue, attachmentDownloadURL, reactionLabels, ownReaction } from "../messageContent";
import { channelCan, multipleChannels, onPickedChannel } from "../../services/enabledChannels";
import { messageNumberTags } from "../../services/whatsappNumbers";
import { createScrollHold, firstRowBelow } from "./scrollHold";
import { useVirtualThread } from "./useVirtualThread";
import { dayDividers, groupStarts, isMine, quoteIndex, timeOf } from "./threadIndex";
import { groupSends } from "../../services/sendGroups";
import { notesInThread } from "../../services/threadNotes";
import NoteFiles from "./NoteFiles.vue";
import TicketText from "../tickets/TicketText.vue";
import { selectMessages, selectableMessage } from '../../services/messageSelection'
const selecting = ref(false), selectedMessages = ref([]), selectionAnchor = ref('')
const selection = computed(() => selectedMessages.value.map(message => message.name))
let suppressTap = null
function cancelSelection() { selecting.value = false; selectedMessages.value = []; selectionAnchor.value = ''; suppressTap = null }
async function startSelection(message) {
  if (!props.canComment || !selectableMessage(message)) return
  selecting.value = true; selectedMessages.value = [message]; selectionAnchor.value = message.name; menu.value = null
  await nextTick()
  if (selecting.value && selectionAnchor.value === message.name) scroll.toMessage(message.name)
}
function toggleSelection(message, event) {
  if (!selecting.value) return
  event.preventDefault(); event.stopPropagation()
  const ghostTap = event.type === 'click' && suppressTap === message.name
  suppressTap = null
  if (ghostTap) return
  const next = selectMessages(sentRows.value, selection.value, message.name, selectionAnchor.value, event.shiftKey)
  if (next === selection.value && selectableMessage(message)) emit('toast', 'Select at most 50 messages')
  const messages = new Map([...selectedMessages.value, ...sentRows.value].map(row => [row.name, row]))
  selectedMessages.value = next.map(name => messages.get(name)); selectionAnchor.value = message.name
}
function ticketFromSelection() {
  emit('ticket', selectedMessages.value)
  cancelSelection()
}
const props = defineProps({
  rows: Array,
  contactName: String,
  canComment: Boolean,
  more: Boolean,
  busy: Boolean,
  paging: Boolean,
  pagingError: String,
  emoji: String,
  selected: String,
  anchor: String,
  position: Object,
  newer: Boolean,
  error: String,
  unread: String,
  notes: { type: Array, default: () => [] },
  replyClosed: Boolean,
  // The provider of the channel picked to send on; actions that send act only on its messages.
  provider: String,
  // Every row is on one channel (an open thread), so bubbles name no channel or number.
  oneChannel: Boolean,
  // Optional pre-fetched read cursors bundled by the caller to avoid a redundant initial RPC.
  initialReaders: { type: Array, default: null },
});
const emit = defineEmits([
  "reconcile",
  "retry",
  "discard",
  "older",
  "retryPage",
  "newer",
  "position",
  "reply",
  "send",
  "ticket",
  "visible",
  "visibleMessages",
  "quote",
  "note",
  "toast",
]);
const capabilities = inject("relayCapabilities", ref({}));
const showChannel = computed(() => !props.oneChannel && multipleChannels(capabilities.value));
const sentRows = computed(() => groupSends(props.rows || []));
const numberTags = computed(() => props.oneChannel ? {} : messageNumberTags(sentRows.value, capabilities.value));
// Built once per row change: every render, such as a page load or the paging flag, only looks rows up.
const quoted = computed(() => quoteIndex(props.rows || []));
// Messages read as sender groups: the first of a group shows the avatar, name and time.
// The session user's own messages sit on the right; the contact, colleagues and automation sit on the left.
const me = globalThis.frappe?.session?.user || "";
const { allThreadRows, dividers, starts } = (() => {
  const threadRows = computed(() => notesInThread(sentRows.value, props.notes, { more: props.more, newer: props.newer }));
  const dividers = computed(() => dayDividers(threadRows.value));
  const starts = computed(() => groupStarts(threadRows.value, props.unread, me));
  return { allThreadRows: threadRows, dividers, starts };
})();
function senderName(message) {
  if (message.direction !== "Outgoing") return readableName(message.contact_label || props.contactName, "Contact");
  if (message.sender?.name) return message.sender.name;
  return message._pending ? "You" : message.channel_title || "Our team";
}
function isEmailMessage(message) {
  return Boolean(messageData(message).email || objectValue(message.provider_context).provider === "Email");
}
// A message sent to several channels shows one delivery mark per channel.
const deliveries = message => message.sends || [message];
// A chat send the server rejected, or one that never reached the server, offers Retry and Delete.
const isUnsent = message => !message.emailRequest && (message.action ? message.status === 'Failed' : message.status === 'Unconfirmed' && !!message.request);
// A send the provider later reported as failed shows its reason on tap or hover and offers Retry in its menu.
const isUndelivered = message => !message._pending && message.direction === 'Outgoing' && message.status === 'Failed';
const reasonShown = ref(null);
// New incoming messages and new sends slide in. The first page, older pages and the saved copy of a send do not.
const fresh = ref(new Set());
let known = null, freshTimer;
watch(() => props.rows, rows => {
  const list = rows || [];
  if (!known) { if (list.length) known = new Set(list.map(row => row.name)); return; }
  const newest = [...known].filter(name => !name.startsWith('pending:')).reduce((max, name) => name > max ? name : max, '');
  const added = list.filter(row => !known.has(row.name) && (row._pending || (row.direction === 'Incoming' && row.name > newest)));
  for (const row of list) known.add(row.name);
  // Long-open chats keep only the names they show, so the set stays the size of the loaded rows.
  if (known.size > 2 * list.length + 200) known = new Set(list.map(row => row.name));
  if (!added.length) return;
  fresh.value = new Set([...fresh.value, ...added.map(row => row.name)]);
  clearTimeout(freshTimer);
  freshTimer = setTimeout(() => { fresh.value = new Set(); }, 700);
}, { immediate: true });
onBeforeUnmount(() => clearTimeout(freshTimer));
// Another chat starts its own set: its first rows are loaded, not new.
const can = (message, feature) => channelCan(capabilities.value, objectValue(message.provider_context).provider, feature);
const cursorReaders=ref([]);
let readerGeneration=0, readerTimer, lastReaderKey='', inFlightReaderKey='';
const readersByMessage=computed(()=>{const result={};for(const reader of cursorReaders.value)(result[reader.last_read_message]||=[]).push(reader);return result;});
// Readers are asked for the newest 150 messages only: once a chat holds 150, an older page above never asks again.
const readerNames=computed(()=>(props.rows||[]).filter(row=>!row._pending).map(row=>row.name).slice(-150));
let shownReaders='[]', hydratedReadersRef=null;
function hydrateInitialReaders(){
 if(!Array.isArray(props.initialReaders)||props.initialReaders===hydratedReadersRef)return false;
 const names=readerNames.value;
 if(!names.length)return false;
 hydratedReadersRef=props.initialReaders;
 const key=props.selected+'|'+names.join(',');
 const text=JSON.stringify(props.initialReaders);
 lastReaderKey=key;
 clearTimeout(readerTimer);
 if(text!==shownReaders){shownReaders=text;cursorReaders.value=props.initialReaders;}
 return true;
}
async function loadReaders(force=false){
 const names=readerNames.value;
 const key=props.selected+'|'+names.join(',');
 if(!names.length){
  ++readerGeneration;lastReaderKey='';inFlightReaderKey='';
  if(shownReaders!=='[]'){shownReaders='[]';cursorReaders.value=[];}
  return;
 }
 if(!force && (key===lastReaderKey || key===inFlightReaderKey))return;
 const current=++readerGeneration;
 const show=readers=>{const text=JSON.stringify(readers);if(current===readerGeneration&&text!==shownReaders){shownReaders=text;cursorReaders.value=readers}};
 inFlightReaderKey=key;
 try{
  const result=await coreApi('message_reads.cursors',{messages:JSON.stringify(names)});
  if(current===readerGeneration)lastReaderKey=key;
  show(result.readers||[]);
 }catch{show([]);}
 finally{if(inFlightReaderKey===key)inFlightReaderKey='';}
}
function scheduleReaders(force=false){
 clearTimeout(readerTimer);
 readerTimer=setTimeout(()=>loadReaders(force), 80);
}
watch(()=>props.initialReaders,()=>hydrateInitialReaders(),{immediate:true});
watch(()=>props.selected+'|'+readerNames.value.join(','),()=>{if(!hydrateInitialReaders())scheduleReaders(false);},{immediate:true});
useRealtimeRefresh([],['reads'],()=>scheduleReaders(true));
onBeforeUnmount(()=>clearTimeout(readerTimer));
const viewport = ref(null), content = ref(null);
// Before the newest page is loaded, the reader keeps their message while newer pages append below it.
let virtual = null;
const scroll = createScrollHold(() => viewport.value, () => !props.newer, {
  resolveOffset: name => virtual?.offsetOfKey(name) ?? null,
});
virtual = typeof useVirtualThread === 'function' ? useVirtualThread({
  rows: allThreadRows,
  viewport,
  content,
  dividers,
  starts,
  unread: () => props.unread,
  numberTags,
  isAtBottom: () => scroll.isAtBottom,
  anchorKey: () => (scroll.anchor && typeof scroll.anchor === 'object' ? scroll.anchor.name : null),
  onHeightChange: ({ aboveDelta, atBottom }) => {
    if (atBottom) { scroll.apply(); return; }
    if (!scroll.apply() && aboveDelta) scroll.adjustBy?.(aboveDelta);
  },
}) : null;
const threadRows = computed(() => virtual ? virtual.visibleRows.value : allThreadRows.value);
const topPad = computed(() => virtual ? virtual.topPad.value : 0);
const bottomPad = computed(() => virtual ? virtual.bottomPad.value : 0);
const reactionTarget = ref(null);
// The message whose feedback box is open; one at a time.
const feedbackTarget = ref(null);
// One menu for the whole thread: a menu per bubble made every older page slow to draw.
const isMobile = useMobileLayout();
const menu = ref(null);
function openMenu(message, event) {
  const trigger = event.currentTarget;
  menu.value = menu.value?.message.name === message.name ? null : { message, trigger, sheet: isMobile.value };
}
// A long press starts selection; moving the pointer cancels it so scrolling stays natural.
let pressTimer, pressPoint, pressedMessage;
function pressStart(message, event) {
  pressEnd(); suppressTap = null;
  if (!isMobile.value || !props.canComment || selecting.value || message._pending || event.pointerType === "mouse") return;
  pressPoint = [event.clientX, event.clientY];
  pressTimer = setTimeout(() => { startSelection(message); pressedMessage = message.name; navigator.vibrate?.(10); }, 450);
}
function pressEnd(event) {
  clearTimeout(pressTimer); pressPoint = null;
  if (event?.type === 'pointerup') suppressTap = pressedMessage;
  pressedMessage = null;
}
function pressMove(event) { if (pressPoint && Math.hypot(event.clientX - pressPoint[0], event.clientY - pressPoint[1]) > 10) pressEnd(); }
onBeforeUnmount(pressEnd);
const reactionChoices = ["👍", "❤️", "🔥", "🥰", "👏", "😁", "🤔", "😢"];
const quickReactions = ["👍", "❤️", "😁", "👏", "😢"];
function canReact(message) {
  return !objectValue(message.provider_context).group_id && can(message, "reactions") && onPickedChannel(message, props.provider);
}
function deliveryKind(message) {
  const status = String(message.status || "");
  if (["Failed", "Rejected", "Unconfirmed", "Uncertain"].includes(status)) return "failed";
  if (["Pending", "Queued", "Sending"].includes(status)) return "sending";
  if (status === "Read") return "read";
  if (status === "Delivered") return "delivered";
  return "sent";
}
function channelLabel(message, copy) {
  return message.sends ? objectValue(copy.provider_context).provider + ': ' + channelStatus(copy) : channelStatus(copy);
}
function react(message, emoji) {
  if (props.busy) return;
  reactionTarget.value = null;
  emit("send", message, "reaction", { emoji });
}
const {info,coverage,coverageError,infoOpen,showInfo,refreshCoverage,close:closeInfo}=useMessageInfo(()=>props.rows||[],()=>props.selected);
useRealtimeRefresh([],['reads'],refreshCoverage);
onBeforeUnmount(closeInfo);

// One formatter for the whole thread: building one per bubble made every render of a long thread slow.
const clock = new Intl.DateTimeFormat([], { hour: "2-digit", minute: "2-digit" });
const fullTime = new Intl.DateTimeFormat([], { year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric", second: "numeric" });
function timeLabel(message) {
  const time = timeOf(message);
  return time ? clock.format(time) : "";
}
function timeTitle(message) {
  const time = timeOf(message);
  return time ? fullTime.format(time) : undefined;
}
let flashTimer;
function findMessageElement(name) {
  const node = viewport.value;
  if (!node || !name || typeof node.querySelector !== 'function') return null;
  const escaped = typeof CSS !== 'undefined' && typeof CSS.escape === 'function'
    ? CSS.escape(name)
    : String(name).replace(/["\\]/g, '\\$&');
  return node.querySelector(`[data-message="${escaped}"]`);
}
function flashMessage(name) {
  const bubble = findMessageElement(name);
  if (!bubble?.classList) return;
  bubble.classList.remove('reply-flash');
  void bubble.offsetWidth;
  bubble.classList.add('reply-flash');
  clearTimeout(flashTimer);
  flashTimer = setTimeout(() => bubble.classList.remove('reply-flash'), 1400);
}
async function scrollToMessage(name, offset = 20, { flash = false } = {}) {
  if (!name) return false;
  if (!virtual?.isVirtualized.value || findMessageElement(name)) {
    const landed = scroll.toMessage(name, offset);
    if (landed && flash) flashMessage(name);
    return landed;
  }
  const targetTop = virtual.scrollOffsetForKey(name, offset);
  const node = viewport.value;
  if (targetTop === null || !node) return false;
  scroll.holdMessage?.(name, offset, targetTop);
  virtual.onScroll(targetTop, node.clientHeight || 600);
  await nextTick();
  virtual.measureNow();
  const landed = scroll.toMessage(name, offset);
  if (landed && flash) flashMessage(name);
  return landed;
}
async function scrollToBottom() {
  const ok = scroll.toBottom();
  if (!ok || !virtual?.isVirtualized.value) return ok;
  const node = viewport.value;
  if (!node) return ok;
  virtual.onScroll(node.scrollTop, node.clientHeight || 600);
  await nextTick();
  virtual.measureNow();
  scroll.toBottom();
  return true;
}
onBeforeUnmount(() => clearTimeout(flashTimer));
watch(
  () => props.anchor,
  async (value) => {
    if (!value) return;
    await nextTick();
    await scrollToMessage(value, props.position?.offset ?? 20, { flash: true });
  },
);
let visibleTimer, lastVisibleKey = '';
const positioned = ref(false), userScrolled = ref(false);
// Go to latest clears the saved position; release the reader's scroll anchor too.
watch(() => props.position, async (position, previous) => {
  if (position || !previous) return;
  await nextTick();
  userScrolled.value = false;
  await scrollToBottom();
  trackVisible();
});
function trackVisible() {
  clearTimeout(visibleTimer);
  visibleTimer = setTimeout(() => {
    const node = viewport.value;
    if (!node) return;
    const bounds = node.getBoundingClientRect();
    const all = [...node.querySelectorAll("[data-message]")], visible = [];
    for (let index = firstRowBelow(all, bounds.top + 20); index < all.length && all[index].getBoundingClientRect().top < bounds.bottom - 20; index++) visible.push(all[index]);
    if (!visible.length) return;
    // The position drives "Go to latest" and arrivals, so it is kept even when the window has no focus.
    emit("position", {name:visible[0].dataset.message, offset:visible[0].getBoundingClientRect().top-bounds.top,
      atBottom:node.scrollHeight-node.scrollTop-node.clientHeight<80});
    // Only a reader who can see the thread has seen these messages.
    if (document.visibilityState !== "visible" || !document.hasFocus()) return;
    const names = visible.map((row) => row.dataset.message);
    const key = names.join(',');
    if (key !== lastVisibleKey) {
      lastVisibleKey = key;
      emit("visible", names.at(-1));
      emit("visibleMessages", names);
    }
  }, 400);
}
onBeforeUnmount(() => clearTimeout(visibleTimer));
async function restorePosition() {
  await nextTick();
  virtual?.syncViewport();
  const name=props.position?.atBottom ? props.anchor : props.position?.name || props.anchor;
  if(!name || !(await scrollToMessage(name, props.position?.offset ?? 20))) await scrollToBottom();
  if (props.rows?.length) positioned.value = true;
  trackVisible();
}
let resizes;
onMounted(() => {
  virtual?.syncViewport();
  restorePosition();
  resizes = new ResizeObserver(() => { virtual?.syncViewport(); scroll.apply(); });
  resizes.observe(viewport.value);
  resizes.observe(content.value);
  window.addEventListener('focus', trackVisible);
  document.addEventListener('visibilitychange', trackVisible);
});
onBeforeUnmount(() => {
  resizes?.disconnect();
  window.removeEventListener('focus', trackVisible);
  document.removeEventListener('visibilitychange', trackVisible);
});
// Older pages load only once the reader scrolls near the top (or when page 1 did not fill the viewport).
// Newer pages load only after a jump to an older message (search, unread, quote): loaded rows are never dropped.
const earlier = useLoadMore({ root: viewport, margin: '400px 0px', loading: () => props.paging, error: () => props.pagingError, hasMore: () => props.more && props.rows?.length && positioned.value && (userScrolled.value || props.rows.length < 15), load: () => emit('older') });
const later = useLoadMore({ root: viewport, margin: '1500px 0px', loading: () => props.paging, error: () => props.pagingError, hasMore: () => props.newer, load: () => emit('newer') });
watch(
  () => props.rows,
  async (_rows, previous) => {
    await nextTick();
    const prependDelta = virtual?.consumePendingPrependDelta() || 0;
    virtual?.measureNow();
    // A held row that is gone (Go to latest replaced the rows) falls back to the anchor or the end.
    const applied = previous?.length && scroll.apply();
    if (!applied) {
      if (prependDelta > 0 && previous?.length) scroll.adjustBy?.(prependDelta);
      else if (!props.anchor || !(await scrollToMessage(props.anchor, props.position?.offset ?? 20))) await scrollToBottom();
    }
    if (virtual?.isVirtualized.value && viewport.value) {
      virtual.onScroll(viewport.value.scrollTop, viewport.value.clientHeight);
    }
    if (props.rows?.length) positioned.value = true;
    trackVisible();
  },
);
function scrolled() {
  const node = viewport.value;
  if (node && virtual) virtual.onScroll(node.scrollTop, node.clientHeight);
  if (!scroll.scrolled()) return;
  userScrolled.value = true;
  trackVisible();
}
// Plain-HTTP sites have no Clipboard API, so the copy falls back to a hidden text area.
async function copyText(text) {
  try {
    if (navigator.clipboard) await navigator.clipboard.writeText(text);
    else {
      const area = Object.assign(document.createElement("textarea"), { value: text });
      document.body.appendChild(area); area.select();
      const copied = document.execCommand("copy"); area.remove();
      if (!copied) throw Error("Copy refused");
    }
    emit("toast", "Copied");
  } catch { emit("toast", "Could not copy"); }
}
// Quick reactions sit on top of the menu; the actions follow, most used first.
function actions(message) {
  const sends = onPickedChannel(message, props.provider);
  const items = props.replyClosed || !sends ? [] : [{ label: "Reply", icon: "corner-up-left", onClick: () => emit("reply", message) }];
  if (isUndelivered(message)) items.unshift({ label: "Retry", icon: "refresh-cw", onClick: () => emit("retry", message) });
  if (message.content) items.push({ label: "Copy text", icon: "copy", onClick: () => copyText(message.content) });
  const download = attachmentDownloadURL(message);
  if (download) items.push({label: 'Download', icon: 'download', onClick: () => {
    const link = document.createElement('a');
    link.href = download;
    link.download = '';
    if (!download.startsWith('/')) Object.assign(link, { target: '_blank', rel: 'noopener noreferrer' });
    document.body.appendChild(link);
    link.click();
    link.remove();
  }});
  items.push({ label: "Message info", icon: "info", onClick: () => showInfo(message) });
  if (sends && messageData(message).kind === "sticker")
    items.push({ label: "Resend sticker", icon: "repeat", onClick: () => emit("send", message, "sticker") });
  if (props.canComment) items.push({ label: "Select", icon: "check-square", onClick: () => startSelection(message) });
  if (props.canComment)
    items.push({ divider: true }, { label: "Add internal note", icon: "message-square", onClick: () => emit("note", message) },
      {
        label: "Create ticket",
        icon: "bookmark",
        onClick: () => emit("ticket", message),
      });
  if (canGiveFeedback(message))
    items.push({ label: "Feedback", icon: "message-circle", onClick: () => { feedbackTarget.value = message.name; } });
  return items.map((item) => ({ ...item, disabled: props.busy }));
}
</script>
<template>
  <div class="message-thread-region">
    <div v-if="selecting" class="message-selection-bar" @keydown.esc="cancelSelection" role="toolbar" aria-label="Selected messages">
      <span role="status">{{ selection.length }} selected</span>
      <Button label="Create ticket" variant="solid" :disabled="!selection.length" @click="ticketFromSelection" />
      <Button label="Cancel" variant="ghost" @click="cancelSelection" />
    </div>
  <div
    ref="viewport"
    class="message-thread" style="scroll-padding-block:20px"
    :class="{ 'has-menu-sheet': menu?.sheet }"
    aria-label="Conversation"
    @keydown.esc="cancelSelection"
    @scroll.passive="scrolled"
  >
    <ThreadSkeleton v-if="busy && !rows.length" label="Loading messages…" />
    <div v-if="!rows.length && !busy && !error" class="conversation-empty">
      <h2>No messages yet</h2>
    </div>
    <p v-if="pagingError" class="message-page-error" role="alert">Could not load more messages. <button type="button" @click="emit('retryPage')">Retry</button></p>
    <div v-if="more" ref="earlier" class="h-px" aria-hidden="true" />
    <div ref="content" class="message-thread-content">
    <div v-if="topPad > 0" class="virtual-spacer" :style="{ height: topPad + 'px' }" aria-hidden="true" />
    <!-- A row re-renders only when one of these changes, so a page load leaves the rest of a long thread alone. -->
    <template v-for="message in threadRows" :key="message.name"
      v-memo="[starts.has(message.name), selecting, selection.includes(message.name), fresh.has(message.name), message, message.status, message.error, message.action, busy, message.name === anchor, reactionTarget === message.name, feedbackTarget === message.name, menu?.message.name === message.name, readersByMessage[message.name], quoted(message), showChannel, contactName, capabilities, dividers.get(message.name), message.name === unread, numberTags[message.name], message._pending, message.direction, message.reactions, message.sends, message.note, message.contact_label, message.sender, message.provider_context, message.delivery_error, message.emailRequest, message.edited_at, isMobile, reasonShown === message.name]">
      <div v-if="dividers.has(message.name)" class="message-date-divider">
        <span>{{ dividers.get(message.name) }}</span>
      </div>
      <div v-if="message.name === unread" :data-vrow-key="message.name" class="message-date-divider message-unread-divider" role="separator">
        <span>Unread messages</span>
      </div>
      <div v-if="numberTags[message.name]" :data-vrow-key="message.name" class="message-number-line" :class="{ 'is-outgoing': message.direction === 'Outgoing' }">
        <span class="number-tag">{{ numberTags[message.name] }}</span>
      </div>
      <article v-if="message.note" class="note-bubble" :data-vrow-key="message.name" aria-label="Internal note">
        <header><span class="note-badge"><FeatherIcon name="lock" :size="12" />{{ message.note.ai_instruction ? 'Reply with AI' : 'Internal Note' }}</span><strong>{{ message.note.author_name }}</strong>
          <time :title="timeTitle(message)" :datetime="timeOf(message)?.toISOString()">{{ timeLabel(message) }}</time></header>
        <p><TicketText :text="message.note.body" /></p>
        <NoteFiles :files="message.note.files" />
        <small>Only your team sees this</small>
      </article>
      <article
        v-else
        class="conversation-bubble"
        :data-vrow-key="message.name"
        :class="{
          'ml-auto': message.direction === 'Outgoing',
          'is-group-start': starts.has(message.name),
          'is-mine': isMine(message, me),
          'is-other': !isMine(message, me),
          'is-outgoing': message.direction === 'Outgoing',
          'is-incoming': message.direction !== 'Outgoing',
          'is-automated': message.sender?.automated,
          'is-email': isEmailMessage(message),
          'anchored-message': message.name === anchor,
          'menu-target': menu?.message.name === message.name,
          'is-selecting': selecting && selectableMessage(message),
          'is-selected': selection.includes(message.name),
          'is-fresh': fresh.has(message.name),
          'is-pending': message._pending && deliveryKind(message) === 'sending',
          'is-unsent': message._pending && isUnsent(message),
        }"
        :aria-busy="message._pending && deliveryKind(message) === 'sending' ? 'true' : undefined"
        :data-message="message._pending ? null : message.name"
        :tabindex="selecting && selectableMessage(message) ? 0 : -1"
        :role="selecting && selectableMessage(message) ? 'checkbox' : undefined"
        :aria-checked="selecting && selectableMessage(message) ? selection.includes(message.name) : undefined"
        @click.capture="toggleSelection(message, $event)"
        @keydown.space="selecting && toggleSelection(message, $event)"
        @pointermove="pressMove" @pointerdown="pressStart(message, $event)" @pointerup="pressEnd" @pointercancel="pressEnd" @pointerleave="pressEnd"
        @contextmenu="isMobile && $event.preventDefault()"
      >
        <span v-if="selecting && selectableMessage(message)" class="message-selection-check" aria-hidden="true"><FeatherIcon :name="selection.includes(message.name) ? 'check-square' : 'square'" :size="20" /></span>
        <header v-if="starts.has(message.name)" class="message-group-head">
          <Avatar class="message-group-avatar" :label="senderName(message)" :image="message.sender?.image || undefined" aria-hidden="true" />
          <strong>{{ senderName(message) }}</strong>
          <span v-if="message.sender?.automated" class="message-bot-badge" title="Automated reply"><FeatherIcon name="bot" :size="10" />AI · Auto</span>
          <time :datetime="timeOf(message)?.toISOString()">{{ timeLabel(message) }}</time>
        </header>
        <div class="message-bubble-card">
          <div v-if="message.contact_label" class="message-sender">
            {{ message.direction === "Outgoing" ? "To " + readableName(message.contact_label, "Contact") : readableName(message.contact_label, "Contact") }}
          </div>
          <button
            v-if="objectValue(message.provider_context).reply_to_message_id"
            type="button"
            class="message-quote"
            @click="emit('quote', message)"
          >
            <strong>{{
              quoted(message)?.sender?.name ||
              (quoted(message)?.direction === "Outgoing"
                ? "You"
                : quoted(message)?.contact_label || contactName || "Contact")
            }}</strong
            ><span>{{
              quoted(message)?.content || "View original message"
            }}</span>
          </button>
          <span v-if="showChannel && !message.sends" class="message-channel">{{ objectValue(message.provider_context).provider }}</span>
          <MessageContent :message="message" :show-reply-reference="false" :show-reactions="false" :show-status-meta="false" />
          <p v-if="message._pending && message.error" class="message-pending-error text-sm text-ink-gray-7 mt-2" role="status">{{ message.error }}</p>
        </div>
        <footer class="message-footer">
          <time
            :title="timeTitle(message)"
            :datetime="timeOf(message)?.toISOString()"
            >{{ timeLabel(message) }}</time
          >
          <span v-if="message.edited_at" title="Message edited">edited</span>
          <span
            v-for="copy in message.direction === 'Outgoing' ? deliveries(message) : []"
            :key="copy.name"
            :title="channelLabel(message, copy)"
            :aria-label="channelLabel(message, copy)"
            class="message-delivery"
            :class="{
              'delivery-failed': deliveryKind(copy) === 'failed',
              'delivery-read': deliveryKind(copy) === 'read',
            }"
          >
            <span v-if="message.sends" class="message-send-channel">{{ objectValue(copy.provider_context).provider }}</span>
            <FeatherIcon
              v-if="['failed', 'sending', 'sent'].includes(deliveryKind(copy))"
              :name="
                deliveryKind(copy) === 'failed'
                  ? 'alert-circle'
                  : deliveryKind(copy) === 'sending'
                    ? 'clock'
                    : 'check'
              "
              class="h-3 w-3"
            />
            <span v-else class="delivery-checks" aria-hidden="true"
              ><FeatherIcon name="check" class="h-3 w-3" /><FeatherIcon
                name="check"
                class="h-3 w-3"
            /></span>
          </span>
          <button v-if="isUndelivered(message)" type="button" class="pending-status is-unsent delivery-reason" :title="deliveryReason(message.delivery_error)"
            :aria-expanded="reasonShown === message.name" @pointerdown.stop @click.stop="reasonShown = reasonShown === message.name ? null : message.name">Not delivered</button>
          <span v-else-if="!message._pending && !message.sends && message.direction === 'Outgoing' && !can(message, 'read_receipts')" class="pending-status">{{ channelStatus(message) }}</span>
          <span v-if="message._pending && isUnsent(message)" class="pending-status is-unsent">Not sent
            <Button label="Retry" :disabled="busy" @click="emit('retry', message)" /><Button label="Delete" :disabled="busy" @click="emit('discard', message)" />
          </span>
          <span v-else-if="message._pending" class="pending-status">{{channelStatus(message)}}
            <Button v-if="(message.action && message.status !== 'Failed') || (message.emailRequest && message.status === 'Unconfirmed')" label="Check status" :disabled="busy" @click="emit('reconcile', message)" />
          </span>
        </footer>
        <p v-if="reasonShown === message.name" class="delivery-reason-text" role="status">{{ deliveryReason(message.delivery_error) }}</p>
        <button v-if="!message._pending && !selecting" type="button" class="message-menu-trigger hit-zone" aria-label="Message actions" title="Message actions"
          aria-haspopup="menu" :aria-expanded="menu?.message.name === message.name" @pointerdown.stop @click="openMenu(message, $event)"><FeatherIcon :name="isEmailMessage(message) ? 'more-vertical' : 'chevron-down'" :size="16" /></button>
        <ReactionPicker v-if="reactionTarget === message.name" :choices="reactionChoices" :current="ownReaction(message.reactions)" :busy="busy"
          @pick="react(message, $event)" @close="reactionTarget = null" />
        <div v-if="reactionLabels(message.reactions).length" class="message-reactions" aria-label="Reactions">
          <span v-for="reaction in reactionLabels(message.reactions)" :key="reaction" class="message-reaction">{{ reaction }}</span>
        </div>
        <MessageFeedback v-if="message.feedback?.length || feedbackTarget === message.name" :message="message"
          :open="feedbackTarget === message.name" @close="feedbackTarget = null" />
        <ReadByBubble v-if="!message._pending && readersByMessage[message.name]?.length" :message="message.name" :readers="readersByMessage[message.name]" />
      </article>
    </template>
    <div v-if="bottomPad > 0" class="virtual-spacer" :style="{ height: bottomPad + 'px' }" aria-hidden="true" />
    </div>
    <div v-if="newer" ref="later" class="h-px" aria-hidden="true" />
  </div>
  </div>
  <MessageMenu v-if="menu" :key="menu.message.name" :trigger="menu.trigger" :area="viewport" :sheet="menu.sheet" :items="actions(menu.message)"
    :emoji="!replyClosed && canReact(menu.message) ? quickReactions : []" :current="ownReaction(menu.message.reactions)"
    @close="menu = null" @react="react(menu.message, $event)" @more="reactionTarget = menu.message.name" />
  <MessageInfoDialog v-model="infoOpen" :info="info" :coverage="coverage" :coverage-error="coverageError" :contact-name="contactName"
    :receipts="!!info && can(info, 'read_receipts')" :group-receipts="!!info && can(info, 'group_receipts')" />
</template>

<style scoped>
.message-thread-region { display:flex; flex-direction:column; flex:1; min-width:0; min-height:0; overflow:hidden; }
.message-selection-bar { flex:none; z-index:5; display:flex; align-items:center; flex-wrap:wrap; gap:8px; padding:8px; background:var(--surface-modal); border:1px solid var(--outline-gray-3); border-radius:8px; }
.message-selection-bar span { margin-right:auto; }
.message-selection-bar :deep(button) { min-height:44px; }
/* While selecting, the checkbox takes the avatar's column, so names and text keep their place. */
.message-thread .message-thread-content .conversation-bubble.is-selecting { cursor:pointer; user-select:none; min-height:44px; margin-inline:8px; border-radius:8px; }
.message-thread .message-thread-content .conversation-bubble.is-selected { outline:2px solid var(--relay-accent); outline-offset:-2px; }
.conversation-bubble.is-selecting .message-group-avatar, .conversation-bubble.is-selecting > .message-footer > time { visibility:hidden; }
.message-selection-check { position:absolute; left:27px; top:8px; color:inherit; }

.conversation-bubble:has(.message-readers){margin-bottom:24px}
.conversation-bubble{position:relative}
/* The menu button sticks to the top of the visible thread, so a tall message scrolled under the header keeps it. */
.conversation-bubble:has(>.message-menu-trigger){display:flex;flex-direction:column}
.message-menu-trigger{order:-1;position:sticky;top:4px;z-index:2;align-self:flex-end;flex:none;margin:-4px -8px -20px 0;display:grid;place-items:center;width:24px;height:24px;min-height:0;padding:0;border-radius:999px;background:var(--surface-modal,var(--surface-white));box-shadow:0 1px 3px #0002;color:var(--ink-gray-6);opacity:0;transition:opacity .1s}
.conversation-bubble:is(:hover,:focus-within)>.message-menu-trigger,.message-menu-trigger[aria-expanded="true"]{opacity:1}
.message-menu-trigger:focus-visible{opacity:1;outline:2px solid var(--outline-blue-1,#5b9bd5)}
@media (hover:none) and (pointer:coarse){
  .message-menu-trigger{display:grid;opacity:.65;position:absolute;top:2px;right:4px;width:28px;height:28px;min-width:28px;min-height:28px;margin:0;background:transparent;box-shadow:none;color:inherit}
  .message-thread .message-thread-content .conversation-bubble:not(.is-email):not(.is-outgoing):has(>.message-menu-trigger){padding-right:38px}
}
.has-menu-sheet .conversation-bubble:not(.menu-target){opacity:.35}
.note-bubble{align-self:center;width:min(420px,90%);margin:6px auto;padding:8px 12px;border:1px solid color-mix(in srgb,var(--relay-note-ink) 45%,transparent);border-radius:8px;background:var(--relay-note-bg);color:var(--relay-ink,var(--ink-gray-8));font-size:13px}
.note-bubble header{display:flex;flex-wrap:wrap;align-items:center;gap:6px;color:var(--relay-note-ink);font-size:12px}
.note-bubble time{margin-left:auto;font-size:12px;color:var(--relay-note-ink)}
.note-bubble p{margin:4px 0;white-space:pre-wrap;overflow-wrap:anywhere}
.note-bubble small{font-size:12px;color:var(--relay-note-ink)}
.conversation-bubble.menu-target{box-shadow:0 0 0 2px var(--relay-accent,#2f6fdb)}
.delivery-reason{padding:0;border:0;background:none;font:inherit;font-size:12px;text-decoration:underline dotted;cursor:pointer}
.delivery-reason-text{margin:4px 0 0;font-size:12px;color:var(--ink-red-4);overflow-wrap:anywhere}
.virtual-spacer{flex:none;pointer-events:none;contain:strict}
</style>
