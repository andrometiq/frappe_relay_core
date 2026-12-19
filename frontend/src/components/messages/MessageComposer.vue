<script>
import { defineAsyncComponent } from "vue";
// Hoisted to module scope so async component definitions are not recreated on every mount.
const AiReplyDialog = defineAsyncComponent(() => import("./AiReplyDialog.vue"));
const InlineTemplateDrawer = defineAsyncComponent(() => import("./InlineTemplateDrawer.vue"));
</script>
<script setup>
import { deadlineTime } from "../relativeTime";
import { inject, computed, watch, ref, onBeforeUnmount, nextTick } from "vue";
import { useRealtimeRefresh } from "../../composables/useRealtimeRefresh";
import { isReceiptsOnly } from "../../services/realtimeRefreshQueue";
import { coreApi } from "../../services/coreApi";
import { attachmentAccept, attachmentFormatError, attachmentMaxBytes, sizeError, sizeLabel } from "./attachmentFormats";
import { channelCan } from "../../services/enabledChannels";
import { channelOffText } from "../../services/chatErrors";
import { Button, FormControl, FeatherIcon } from "@relay/ui";
import { useWhatsAppIdentity } from "../../composables/useWhatsAppIdentity";
import { useMobileLayout } from "../../composables/useMobileLayout";
import ComposerMore from "./ComposerMore.vue";
import { attachmentKinds, composerActions, pollProblem } from "../../services/composerActions";
import { sha256Hex } from "../../services/crypto";
import { messageData } from "../messageContent";
import { formatBytes } from "../../services/mediaCache";
import ReplyLock from "./ReplyLock.vue";
import ComposerTabs from "./ComposerTabs.vue";
const { identity, load: loadIdentity } = useWhatsAppIdentity({ immediate: false });
import WhatsAppIdentity from "../WhatsAppIdentity.vue";
import CannedReplies from './CannedReplies.vue';
const showReplies = ref(false), aiReplyOpen = ref(false), templateDrawerOpen = ref(false), editing = ref(false), preview = ref("");
const isMobile = useMobileLayout();

import { compositionScope, telegramLimit } from '../../services/channelComposition';
import { useStoredDraft } from '../../composables/useStoredDraft';
import { messagesKey } from "../../composables/messagesContext";
const {
  selected,
  businessType,
  businessName,
  rows,
  attachment,
  uploadAttachment,
  uploading,
  source,
  quoting,
  cancelReply,
  sourceContext,
  kind,
  kinds,
  body,
  latitude,
  longitude,
  contactName,
  phone,
  pollQuestion,
  pollOptions,
  busy: working,
  error,
  send,
} = inject(messagesKey);
// Sends wait in their own queue and show on their bubbles, so a send in flight does not hold the composer.
const busy = working;
const capabilities = inject("relayCapabilities", ref({}));
const can = feature => channelCan(capabilities.value, sourceContext.value.provider, feature);
// `mode` is "reply" or "note"; the note slot holds the internal note form, so a note never goes to the customer.
// `offText` marks a switched-off channel: replies show that banner and only notes stay open.
// `lock` names the open thread's reply target (see replyLock): the reply goes on its channel to its endpoint.
const props = defineProps({ contactName: String, mode: { type: String, default: "reply" }, offText: String, noteBusy: Boolean, lock: Object, initialReplyWindow: Object });
const attachmentInput = ref(null);
// Chat drafts belong to the conversation/route, even when a different message is quoted.
const draftScope = computed(() => compositionScope(source.value ? {
  ...source.value, name: undefined, sender_endpoint: undefined,
  // Historical outgoing messages can store our number as sender_endpoint. The selected contact owns this draft.
  business_doctype: businessType.value, business_name: businessName.value,
  relay_contact: selected.value || source.value.relay_contact,
} : null, document.getElementById('app')?.dataset.user));
useStoredDraft(() => draftScope.value,
  () => ({ body: body.value, kind: kind.value, attachment: attachment.value, latitude: latitude.value, longitude: longitude.value, contactName: contactName.value, phone: phone.value,
    pollQuestion: pollQuestion.value, pollOptions: pollOptions.value }),
  saved => { body.value = saved.body || ''; kind.value = saved.kind || 'text'; attachment.value = saved.attachment || null;
    latitude.value = saved.latitude || ''; longitude.value = saved.longitude || ''; contactName.value = saved.contactName || ''; phone.value = saved.phone || '';
    pollQuestion.value = saved.pollQuestion || ''; pollOptions.value = saved.pollOptions || ['', '']; },
  // Restore drafts saved by the previous, per-message composer on first use of the conversation key.
  () => JSON.parse(sessionStorage.getItem('relay-draft-' + sha256Hex(compositionScope(source.value, document.getElementById('app')?.dataset.user))) || 'null') || {});
const limit = computed(() => sourceContext.value.provider === 'Telegram' && ['text', 'photo', 'video', 'audio', 'voice', 'document'].includes(kind.value) ? telegramLimit(kind.value) : null);
watch(() => sourceContext.value.provider, provider => { if(provider === 'WhatsApp' && !identity.value) loadIdentity(); }, {immediate:true});
const draftInput = ref(null);
const requestedAttachmentKind = ref("document");
const attachmentLimit = computed(() => attachmentMaxBytes(capabilities.value, sourceContext.value.provider, kind.value));
const quoteAuthor = computed(() => source.value?.sender?.name || (source.value?.direction === 'Outgoing' ? 'You' : source.value?.contact_label || props.contactName || 'Contact'));
function applySavedReply(item) {
  const type=(item.reply_type||'Text').toLowerCase();
  if(!kinds.value.includes(type))return;
  attachment.value=null;
  kind.value=type;
  if(type==='text')body.value=item.body||'';
  else if(type==='location'){latitude.value=String(item.latitude);longitude.value=String(item.longitude);}
  else if(type==='contact'){contactName.value=item.contact_name;phone.value=item.phone;}
}
async function chooseAttachment(value = "document") {
  requestedAttachmentKind.value = value;
  await nextTick();
  attachmentInput.value?.click();
}
const actions = computed(() => composerActions({ can, kinds: kinds.value, closed: closed.value, off: !!offReason.value, busy: busy.value, ai: aiReply.value }));
const hasSticker = computed(() => rows.value.some(row => messageData(row).kind === 'sticker'));
const mediaKind = computed(() => ['photo', 'video', 'audio', 'voice', 'document'].includes(kind.value));
const captionAllowed = computed(() => !(sourceContext.value.provider === 'WhatsApp' && ['audio', 'voice'].includes(kind.value)));
const characterCount = computed(() => [...body.value].length);
const pollError = computed(() => kind.value === 'poll' ? pollProblem(pollQuestion.value, pollOptions.value) : '');
const showCount = computed(() => limit.value && characterCount.value >= limit.value * .9 && (editing.value || characterCount.value > limit.value));
async function focusDraft() { await nextTick(); resizeDraft(); draftInput.value?.focus({ preventScroll: true }); }
function clearQuote() { cancelReply(); focusDraft(); }
function clearAttachment() { kind.value = 'text'; attachment.value = null; clearPreview(); focusDraft(); }
function clearPreview() { if (preview.value) URL.revokeObjectURL(preview.value); preview.value = ''; }
watch(attachment, value => { if (!value) clearPreview(); });
onBeforeUnmount(clearPreview);
function toggleTemplateDrawer() {
  if (noting.value) emit('mode', 'reply');
  templateDrawerOpen.value = !templateDrawerOpen.value;
}
function switchMode(value) {
  templateDrawerOpen.value = false;
  emit('mode', value);
}
function moreAction(action) {
  if (action === 'saved') showReplies.value = true;
  else if (action === 'template') toggleTemplateDrawer();
  else if (action === 'ai') { stopTyping(); aiReplyOpen.value = true; }
  else if (action === 'note') { templateDrawerOpen.value = false; stopTyping(); emit('mode', 'note'); }
  else if (['location', 'contact', 'poll'].includes(action)) { kind.value = action; attachment.value = null; }
  else chooseAttachment(action);
}
function insertEmoji(value) { body.value += value; focusDraft(); }
function closeReplies() { showReplies.value = false; focusDraft(); }
watch(() => props.mode, value => { if (value === 'reply') focusDraft(); else { templateDrawerOpen.value = false; stopTyping(); } });
// Reply on a message puts the cursor in the draft, also when that reply opens this composer.
watch(() => quoting.value && source.value?.name, name => { if (name) focusDraft(); }, { immediate: true });
function resizeDraft() {
  const node=draftInput.value;
  if (!node) return;
  node.style.height='auto';
  node.style.height=Math.min(node.scrollHeight,130)+'px';
}
watch([body, kind], async () => { await nextTick(); resizeDraft(); }, {immediate:true});
async function attachFile(event) {
  const file=event.target.files?.[0];
  event.target.value='';
  if (!file) return;
  const provider = sourceContext.value.provider;
  const formatError = attachmentFormatError(capabilities.value, provider, requestedAttachmentKind.value, file.name)
    || sizeError(file.size, attachmentMaxBytes(capabilities.value, provider, requestedAttachmentKind.value), `A ${provider} ${requestedAttachmentKind.value}`);
  if (formatError) { error.value = formatError; if (!attachment.value) kind.value = requestedAttachmentKind.value; return; }
  const previous = attachment.value, requested = requestedAttachmentKind.value;
  if (!(await uploadAttachment(file))) return;
  if (attachment.value) {
    kind.value = requested;
    clearPreview();
    if (['photo', 'video'].includes(kind.value)) preview.value = URL.createObjectURL(file);
  } else {
    attachment.value = previous;
    // Keep the requested kind visible after a first upload failure; never send its caption as text.
    if (!previous) kind.value = requested;
  }
  focusDraft();
}
const emit = defineEmits(["template", "template-sent", "mode", "closed", "ai-sent"]);
const noting = computed(() => props.mode === "note");
const windowChecking = ref(false), windowReceivedAt = ref(Date.now()), now = ref(Date.now());
const clockTimer = setInterval(() => { now.value = Date.now(); }, 30000);
const windowState = ref({ open: true }),
  windowError = ref("");
let windowGeneration = 0, expiryTimer, consumedInitialWindow = null;
function applyWindowResult(result) {
  windowReceivedAt.value = Date.now();
  if (!can("reply_window_hours") || sourceContext.value.group_id) {
    windowState.value = { open: true, ai_reply: !!result.ai_reply };
  } else {
    windowState.value = result;
    if (result.open && Number.isFinite(result.remaining_seconds)) {
      expiryTimer = setTimeout(() => { windowState.value = { ...windowState.value, open: false }; }, Math.min(result.remaining_seconds * 1000, 2147483647));
    }
  }
  windowError.value = "";
  windowChecking.value = false;
}
function matchingInitialWindow() {
  const initial = props.initialReplyWindow;
  if (!initial || initial === consumedInitialWindow) return null;
  if (initial._channel && source.value && (initial._channel !== source.value.channel || (initial._endpoint || "") !== (source.value.sender_endpoint || ""))) {
    return null;
  }
  return initial;
}
// A live recheck keeps the composer open while it reads; only a new source waits for its window.
async function checkWindow(live = false) {
  const generation = ++windowGeneration;
  clearTimeout(expiryTimer);
  windowChecking.value = false;
  windowReceivedAt.value = Date.now();
  if (!can("reply_window_hours") || sourceContext.value.group_id) {
    windowState.value = { open: true };
    windowError.value = "";
    // These chats are always open; reply_window is read only for whether staff may ask the AI to reply.
    if (source.value) coreApi("messaging.reply_window", { message: source.value.name })
      .then(result => { if (generation === windowGeneration) windowState.value = { open: true, ai_reply: !!result.ai_reply }; }, () => {});
    return;
  }
  if (!source.value) return;
  windowChecking.value = live !== true;
  try {
    const result = await coreApi("messaging.reply_window", {
      message: source.value.name,
    });
    if (generation === windowGeneration) {
      applyWindowResult(result);
    }
  } catch (e) {
    if (generation === windowGeneration) {
      windowState.value = { open: false };
      windowError.value = e.message;
    }
  } finally { if (generation === windowGeneration) windowChecking.value = false; }
}
// The window belongs to the conversation, so quoting another of its messages does not check it again.
watch(
  () => source.value && [source.value.relay_contact, source.value.channel, source.value.sender_endpoint, sourceContext.value.group_id].join('\n'),
  () => {
    templateDrawerOpen.value = false;
    const initial = matchingInitialWindow();
    if (initial) {
      consumedInitialWindow = initial;
      ++windowGeneration;
      clearTimeout(expiryTimer);
      applyWindowResult(initial);
      return;
    }
    windowState.value = {
      open: !can("reply_window_hours") || !!sourceContext.value.group_id,
    };
    checkWindow();
  },
  { immediate: true },
);
useRealtimeRefresh([], ['messages', 'receipts'], ({ kinds }) => isReceiptsOnly(kinds) ? undefined : checkWindow(true));

const offReason = computed(() => props.offText || (windowState.value.channel_disabled ? channelOffText(sourceContext.value.provider) : ""));
const closed = computed(() => !!offReason.value || (!windowState.value.open && !windowError.value && !windowChecking.value));
// The chat's AI agent may reply for staff: the server checks the AI switch, the agent, the channel and the user.
const aiReply = computed(() => !!windowState.value.ai_reply && !offReason.value);
// The thread hides Reply and reactions while only a template can be sent.
watch(() => closed.value || !!windowError.value || windowChecking.value, value => emit("closed", value), { immediate: true });
onBeforeUnmount(() => emit("closed", false));
const remainingSeconds = computed(() => Math.max(0, (windowState.value.remaining_seconds || 0) - Math.max(0, now.value - windowReceivedAt.value) / 1000));
const windowHint = computed(() => windowState.value.open && Number.isFinite(windowState.value.remaining_seconds) && remainingSeconds.value <= 3600
  ? `${Math.max(1, Math.ceil(remainingSeconds.value / 60))} min left to reply` : '');
// The toolbar names the time left in the reply window; under an hour it counts minutes as a warning.
const windowLabel = computed(() => windowHint.value || (windowState.value.open && can('reply_window_hours') && Number.isFinite(windowState.value.remaining_seconds) && !sourceContext.value.group_id
  ? `Reply window: ${Math.floor(remainingSeconds.value / 3600)}h left` : ''));
onBeforeUnmount(() => { ++windowGeneration; clearTimeout(expiryTimer); clearInterval(clockTimer); });
const canSend = computed(
  () =>
    !busy.value && !uploading.value && !offReason.value && !windowChecking.value && !windowError.value &&
    (!limit.value || [...body.value].length <= limit.value) &&
    windowState.value.open &&
    (kind.value === "text"
      ? !!body.value.trim()
      : ["photo", "video", "audio", "voice", "document"].includes(kind.value)
        ? !!attachment.value
        : kind.value === "location"
          ? latitude.value !== "" && longitude.value !== ""
          : kind.value === "contact"
            ? !!contactName.value.trim() && !!phone.value.trim()
            : kind.value === "poll"
              ? !pollError.value
              : false),
);
const busyReason = "Wait for the chat to finish loading";
const sendTitle = computed(() => windowError.value ? "Check the reply window before sending" : windowChecking.value ? "Checking reply window" : busy.value ? busyReason
  : uploading.value ? "Wait for the upload to finish"
  : limit.value && [...body.value].length > limit.value ? "The message is too long for this channel"
  : canSend.value ? "Send · Enter"
  : kind.value === "text" ? "Type a message first" : pollError.value || "Add the file or details first");
let lastTyping = 0,
  typingRequest = null, typingTimeout;
function stopTyping() {
  clearTimeout(typingTimeout);
  const request = typingRequest;
  typingRequest = null;
  lastTyping = 0;
  if (request)
    coreApi(request.method, { ...request.values, active: 0 }, true).catch(() => {});
}
function typing() {
  const contact = selected.value || source.value?.relay_contact;
  if (!contact || document.visibilityState !== "visible") return;
  if (!body.value.trim()) {
    stopTyping();
    return;
  }
  clearTimeout(typingTimeout);typingTimeout=setTimeout(stopTyping,5000);
  if (Date.now() - lastTyping < 4000) return;
  lastTyping = Date.now();
  typingRequest = businessName.value
    ? { method: "business_inbox.typing", values: {
        doctype: businessType.value, name: businessName.value, contact,
      } }
    : { method: "inbox.typing", values: { contact } };
  coreApi(typingRequest.method, { ...typingRequest.values, active: 1, message: source.value?.name }, true).catch(
    () => {},
  );
}
watch([selected, source, businessType, businessName], stopTyping);
watch(body, (value) => {
  if (!value) stopTyping();
});
onBeforeUnmount(stopTyping);
function keydown(event) {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault();
    if (!event.repeat && canSend.value) send();
  }
}
</script>
<template>
  <form class="message-composer composer-dock" :class="{ 'is-note': noting }" aria-label="Message composer" @submit.prevent="!noting && canSend && send()">
    <InlineTemplateDrawer v-if="templateDrawerOpen && can('templates') && !offReason && source"
      :source="source" :business-doctype="businessType" :business-name="businessName" :disabled="busy"
      @close="templateDrawerOpen = false" @sent="emit('template-sent', $event)" @fallback="templateDrawerOpen = false; emit('template')" />
    <template v-if="noting">
      <ComposerTabs mode="note" :template="can('templates')" :template-active="templateDrawerOpen" :disabled="busy || noteBusy" @mode="switchMode" @template="toggleTemplateDrawer" />
      <p class="composer-note-hint"><FeatherIcon name="lock" :size="13" />Only your team sees this note</p>
      <slot name="note" />
    </template>
    <template v-else>
      <ReplyLock v-if="lock" :lock="lock" />
      <ComposerTabs mode="reply" :template="can('templates') && !offReason" :template-active="templateDrawerOpen" :disabled="busy" @mode="value => value === 'note' ? moreAction('note') : (templateDrawerOpen = false)" @template="toggleTemplateDrawer" />
      <p v-if="sourceContext.message_thread_id" class="composer-status">Topic {{ sourceContext.message_thread_id }}</p>
      <div v-if="quoting" class="composer-context composer-quote">
        <span class="composer-quote-body"><strong>{{ quoteAuthor }}</strong><span>{{ (source.content || 'Message').split('\n')[0].slice(0, 120) }}</span></span>
        <Button icon="x" variant="ghost" aria-label="Cancel reply" title="Cancel reply" :disabled="busy" @click="clearQuote" />
      </div>
      <p v-if="error" role="alert" class="composer-error">{{ error }}</p>
      <div v-if="windowError" class="composer-error" role="alert"><span>Could not check the reply window. Your draft is saved. {{ windowError }}</span><Button label="Check again" variant="ghost" :disabled="windowChecking" @click="checkWindow" /></div>
      <p v-if="busy || uploading || windowChecking" role="status" class="composer-status">{{ uploading ? 'Uploading…' : busy ? 'Working…' : 'Checking reply window…' }}</p>
      <template v-if="!closed">
        <div v-if="mediaKind" class="composer-context composer-attachment">
          <img v-if="preview && kind === 'photo'" :src="preview" alt="Selected attachment" />
          <video v-else-if="preview && kind === 'video'" :src="preview" muted preload="metadata" />
          <FeatherIcon v-else :name="attachmentKinds[kind]?.[1] || 'file'" />
          <span><strong>{{ attachment?.filename || 'Choose ' + attachmentKinds[kind]?.[0].toLowerCase() }}</strong><small>{{ attachment ? formatBytes(attachment.size) : attachmentLimit ? 'Up to ' + sizeLabel(attachmentLimit) : '' }}</small></span>
          <Button :label="attachment ? 'Replace' : 'Choose file'" variant="ghost" :disabled="busy || uploading" @click="chooseAttachment(kind)" />
          <Button icon="x" aria-label="Remove attachment" title="Remove attachment" variant="ghost" :disabled="busy || uploading" @click="clearAttachment" />
        </div>
        <div v-if="['location', 'contact'].includes(kind)" class="composer-detail-fields">
          <div class="composer-context"><strong>{{ kind === 'location' ? 'Share a location' : 'Share a contact' }}</strong><Button label="Cancel" variant="ghost" :disabled="busy" @click="clearAttachment" /></div>
          <div class="composer-field-grid">
            <template v-if="kind === 'location'"><FormControl v-model="latitude" type="number" step="any" min="-90" max="90" label="Latitude" :disabled="busy" /><FormControl v-model="longitude" type="number" step="any" min="-180" max="180" label="Longitude" :disabled="busy" /></template>
            <template v-else><FormControl v-model="contactName" label="Contact name" :disabled="busy" /><FormControl v-model="phone" label="Phone number" :disabled="busy" /></template>
          </div>
        </div>
        <div v-if="kind === 'poll'" class="composer-detail-fields">
          <div class="composer-context"><strong>Send a poll</strong><Button label="Cancel" variant="ghost" :disabled="busy" @click="clearAttachment" /></div>
          <FormControl v-model="pollQuestion" label="Question" maxlength="1024" :disabled="busy" />
          <div class="composer-field-grid">
            <FormControl v-for="(option, index) in pollOptions" :key="index" v-model="pollOptions[index]" :label="'Option ' + (index + 1)" maxlength="24" :disabled="busy" />
          </div>
          <div class="composer-context">
            <Button v-if="pollOptions.length < 10" label="Add option" icon-left="plus" variant="ghost" :disabled="busy" @click="pollOptions.push('')" />
            <Button v-if="pollOptions.length > 2" label="Remove last option" variant="ghost" :disabled="busy" @click="pollOptions.pop()" />
          </div>
          <p class="composer-status" role="status">{{ pollError || (pollOptions.filter(option => option.trim()).length <= 3 ? 'Sends as reply buttons.' : 'Sends as a list.') + ' The customer taps one option; a new tap changes the vote.' }}</p>
        </div>
        <p v-if="showCount" class="composer-status" :class="{ 'composer-error': characterCount > limit }" :role="characterCount > limit ? 'alert' : 'status'">{{ characterCount.toLocaleString() }} / {{ limit.toLocaleString() }}<template v-if="characterCount > limit"> · {{ characterCount - limit }} over limit</template></p>
      </template>
      <div class="composer-writing" :class="{ 'composer-closed': closed }">
        <template v-if="closed">
          <div class="composer-closed-copy" role="status"><strong><FeatherIcon :name="offReason ? 'alert-circle' : 'clock'" :size="16" />{{ offReason || '24-hour reply window closed' }}</strong><p v-if="!offReason">Send an approved template to continue.</p></div>
          <Button v-if="aiReply" label="Reply with AI" icon-left="sparkles" variant="ghost" :disabled="busy" @click="moreAction('ai')" />
          <Button v-if="can('templates') && !offReason" label="Choose template" icon-left="file-text" variant="solid" :disabled="busy" @click="toggleTemplateDrawer" />
        </template>
        <template v-else>
          <textarea v-if="kind === 'text' || (mediaKind && captionAllowed)" ref="draftInput" v-model="body" class="chat-draft"
            :aria-label="mediaKind ? 'Caption' : 'Message'" :placeholder="mediaKind ? 'Add a caption…' : 'Type a message…'" rows="1" :readonly="busy"
            @focus="editing = true" @blur="editing = false" @keydown="keydown" @input="resizeDraft(); typing()" />
          <span v-else class="composer-status composer-kind-hint">{{ mediaKind ? 'This file sends without a caption.' : 'Review the details before sending.' }}</span>
        </template>
      </div>
      <div v-if="!closed" class="composer-toolbar">
        <ComposerMore :actions="actions" :disabled="busy" :has-sticker="hasSticker" @action="moreAction" @emoji="insertEmoji">
          <template #details>
            <p>{{ sourceContext.provider || 'No channel' }} · {{ source.channel_title || source.channel }}</p>
            <p v-if="lock">To {{ lock.to }}<template v-if="lock.from"> · from {{ lock.from }}</template></p>
            <WhatsAppIdentity v-if="sourceContext.provider === 'WhatsApp'" />
            <p v-if="offReason">{{ offReason }}</p>
            <p v-else-if="windowError">Could not check the reply window.</p>
            <p v-else-if="can('reply_window_hours') && !sourceContext.group_id">{{ windowState.open ? 'Reply window open' : 'Reply window closed' }}<template v-if="windowState.expires_at_iso"> · {{ windowState.open ? 'Expires' : 'Expired' }} {{ deadlineTime(windowState.expires_at_iso, now) }}</template><template v-else-if="windowState.open && Number.isFinite(windowState.remaining_seconds)"> · {{ Math.ceil(remainingSeconds / 60) }} minutes remaining</template></p>
          </template>
        </ComposerMore>
        <Button v-if="!closed && can('saved_replies')" class="composer-tool hit-zone" icon="zap" variant="ghost" aria-label="Saved replies" title="Saved replies" :disabled="busy" @click="moreAction('saved')" />
        <Button v-if="aiReply" class="composer-tool hit-zone" icon="sparkles" variant="ghost" aria-label="Reply with AI" title="Reply with AI" :disabled="busy" @click="moreAction('ai')" />
        <span v-if="windowLabel" class="composer-window-hint" :class="{ 'is-short': windowHint }" role="status"><FeatherIcon name="clock" :size="13" />{{ windowLabel }}</span>
        <Button v-if="!closed" class="composer-send hit-zone" :label="isMobile ? '' : 'Send'" icon="send" aria-label="Send" :aria-description="sendTitle" :title="sendTitle" type="submit" variant="solid" :disabled="!canSend" />
      </div>
      <input type="file" ref="attachmentInput" aria-label="Attachment" hidden :accept="attachmentAccept(capabilities, sourceContext.provider, requestedAttachmentKind)" :disabled="busy || uploading" @change="attachFile" />
    </template>
    <CannedReplies v-if="showReplies" :source="source" @close="closeReplies" @select="applySavedReply" />
    <AiReplyDialog v-if="aiReplyOpen" v-model="aiReplyOpen" :contact="source.relay_contact" :window-open="!!windowState.open" :business-doctype="businessType" :business-name="businessName" @sent="emit('ai-sent', $event)" />
  </form>
</template>
