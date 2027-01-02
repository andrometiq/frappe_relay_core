<script>
import { defineAsyncComponent } from "vue";
// Hoisted to module scope so async component definitions are created once, never per message row.
const MessageTranslation = defineAsyncComponent(() => import("./MessageTranslation.vue"));
const MessageTranscript = defineAsyncComponent(() => import("./MessageTranscript.vue"));
const EmailContent = defineAsyncComponent(() => import("./EmailContent.vue"));
const AttachmentViewer = defineAsyncComponent(() => import("./AttachmentViewer.vue"));
const TgsSticker = defineAsyncComponent(() => import("./TgsSticker.vue"));
</script>
<script setup>
import { computed, ref, watch, inject } from "vue";
import {
  messageData,
  objectValue,
  stickerURL,
  mapURL,
  reactionLabels,
  unsupportedNotice,
  pollTally,
  orderLines,
  templateParts,
  templateHeaderView,
} from "./messageContent";
import { messagesKey } from '../composables/messagesContext';
import { FeatherIcon } from "@relay/ui";
import { deliveryError } from '../services/serverError';
import { loadMedia } from "../services/mediaCache";
const chat = inject(messagesKey, null), translationOpen = ref(false);
const translationEnabled = computed(() => chat?.channels.value.some(row => row.value === props.message.channel && row.translation_enabled));
const props = defineProps({
  message: { type: Object, required: true },
  showReplyReference: { type: Boolean, default: true },
  showReactions: { type: Boolean, default: true },
  showStatusMeta: { type: Boolean, default: true },
});
watch(translationEnabled, value => { if (!value) translationOpen.value = false; });
const data = computed(() => messageData(props.message));
const template = computed(() => templateParts(data.value));
const poll = computed(() => data.value.kind === "poll" && data.value.poll ? pollTally(data.value) : null);
const header = computed(() => template.value && templateHeaderView(props.message));
const headerData = computed(() => header.value && { kind: header.value.type, media: { file_name: header.value.fileName } });
const context = computed(() => objectValue(props.message.provider_context));
const emailData = computed(() => {
  if (data.value.email) return data.value.email;
  if (context.value.provider === "Email") {
    return {
      subject: context.value.subject || "",
      from: context.value.from || "",
      to: Array.isArray(context.value.to) ? context.value.to : [],
      cc: Array.isArray(context.value.cc) ? context.value.cc : [],
      html: "",
      attachments: [],
    };
  }
  return null;
});
// A failed sticker image is fetched once more to learn why: expired media offers no retry.
const mediaError = ref(null), stickerCopy = ref("");
watch(() => props.message.name, () => { mediaError.value = null; stickerCopy.value = ""; });
const source = computed(() => stickerCopy.value || stickerURL(props.message.name));
async function stickerFailed() {
  const name = props.message.name;
  if (stickerCopy.value) return (mediaError.value = { message: "", retry: false });
  mediaError.value = { loading: true };
  try {
    const value = await loadMedia(name, stickerURL(name));
    if (name === props.message.name) { stickerCopy.value = value.url; mediaError.value = null; }
  } catch (failure) {
    if (name === props.message.name) mediaError.value = failure;
  }
}
const animatedDownload = computed(
  () => data.value.media?.is_animated && context.value.provider === "Telegram",
);
const video = computed(
  () =>
    data.value.media?.is_video || data.value.media?.mime_type === "video/webm",
);
</script>

<template>
  <div class="message-content text-sm space-y-2" :data-message-kind="data.kind">
    <div
      v-if="showReplyReference && context.reply_to_message_id"
      class="text-xs text-ink-gray-5 border-l-2 pl-2"
    >
      Reply to {{ context.reply_to_message_id }}
    </div>
    <template v-if="!translationOpen || !['text','email'].includes(data.kind)">
    <EmailContent v-if="emailData" :message="message" :email="emailData" :body="data.text || message.content || ''" />
    <div v-else-if="data.kind === 'text' && template" class="message-template">
      <AttachmentViewer v-if="header && (header.kept || header.link || header.type === 'document')" :message="message" :data="headerData"
        :link="header.kept ? '' : header.link" :downloadable="header.kept || !!header.link" />
      <strong v-if="template.header">{{ template.header }}</strong>
      <p class="whitespace-pre-wrap break-words">{{ data.text }}</p>
      <small v-if="template.footer" class="message-template-footer">{{ template.footer }}</small>
      <ul v-if="template.buttons.length" class="message-template-buttons" aria-label="Template buttons">
        <li v-for="(button, index) in template.buttons" :key="index">{{ button }}</li>
      </ul>
      <small class="message-template-caption">{{ template.caption }}</small>
    </div>
    <p v-else-if="data.kind === 'text'" class="whitespace-pre-wrap break-words">
      {{ data.text }}
    </p>
    <div v-else-if="data.kind === 'sticker'" class="space-y-2">
      <TgsSticker v-if="animatedDownload" :source="source" />
      <template v-else-if="!mediaError">
        <video
          v-if="video"
          :src="source"
          controls
          loop
          muted
          playsinline
          preload="metadata"
          class="message-sticker"
          @error="stickerFailed"
        />
        <img
          v-else
          :src="source"
          alt="Sticker"
          loading="lazy"
          width="160"
          height="160"
          class="message-sticker"
          @error="stickerFailed"
        />
      </template>
      <p v-if="mediaError?.loading" class="media-error" role="status">Loading sticker…</p>
      <p v-else-if="mediaError" class="media-error" role="status">Sticker unavailable. {{ mediaError.message }} <button v-if="mediaError.retry" type="button" @click="stickerFailed">Retry</button></p>
      <p v-if="data.media?.emoji">{{ data.media.emoji }}</p>
    </div>
    <AttachmentViewer
      v-else-if="
        [
          'photo',
          'image',
          'video',
          'audio',
          'voice',
          'document',
          'animation',
        ].includes(data.kind)
      "
      :message="message"
      :data="data"
    />
    <div v-else-if="data.kind === 'location'" class="space-y-1">
      <strong>{{ data.location?.name || "Location" }}</strong>
      <p v-if="data.location?.address">{{ data.location.address }}</p>
      <p>{{ data.location?.latitude }}, {{ data.location?.longitude }}</p>
      <a
        v-if="mapURL(data.location)"
        :href="mapURL(data.location)"
        target="_blank"
        rel="noopener noreferrer"
        class="underline"
        >Open map</a
      >
    </div>
    <div
      v-else-if="['contact', 'contacts'].includes(data.kind)"
      class="space-y-3"
    >
      <div
        v-for="(card, index) in data.contacts || []"
        :key="index"
        class="rounded border p-3"
      >
        <strong>{{ card.name?.formatted_name || "Contact" }}</strong>
        <p v-for="(phone, i) in card.phones || []" :key="'phone-' + i">
          {{ phone.phone || phone.wa_id }}
        </p>
        <p v-for="(email, i) in card.emails || []" :key="'email-' + i">
          {{ email.email }}
        </p>
        <details
          v-if="
            card.addresses?.length ||
            card.urls?.length ||
            card.org ||
            card.birthday
          "
          class="text-xs"
        >
          <summary>More details</summary>
          <p v-for="(address, i) in card.addresses || []" :key="'address-' + i">
            {{
              [
                address.street,
                address.city,
                address.state,
                address.zip,
                address.country,
              ]
                .filter(Boolean)
                .join(", ")
            }}
          </p>
          <p v-if="card.org">
            {{
              [card.org.company, card.org.department, card.org.title]
                .filter(Boolean)
                .join(" · ")
            }}
          </p>
          <p v-if="card.birthday">{{ card.birthday }}</p>
          <p v-for="(url, i) in card.urls || []" :key="'url-' + i">
            {{ url.url }}
          </p>
        </details>
      </div>
      <details v-if="data.vcard" class="text-xs">
        <summary>Contact card details</summary>
        <pre class="whitespace-pre-wrap break-words">{{ data.vcard }}</pre>
      </details>
    </div>
    <div v-else-if="data.kind === 'order'" class="rounded border p-3 space-y-1" aria-label="Order">
      <strong>{{ message.content }}</strong>
      <p v-for="(line, index) in orderLines(data)" :key="index">{{ line }}</p>
    </div>
    <p v-else-if="data.kind === 'system'" class="text-xs text-ink-gray-6 italic" role="note">
      {{ message.content || "WhatsApp system update" }}
    </p>
    <p v-else-if="data.kind === 'revoked'" class="text-ink-gray-5 italic">Message deleted by sender</p>
    <div v-else-if="poll" class="rounded border p-3 space-y-2" aria-label="Poll">
      <strong class="flex items-center gap-1"><FeatherIcon name="vote" :size="14" />{{ poll.question }}</strong>
      <div v-for="(option, index) in poll.options" :key="index" class="space-y-1">
        <div class="flex justify-between gap-2"><span class="break-words">{{ option.label }}</span><span class="text-ink-gray-5">{{ option.votes }}</span></div>
        <div class="h-1 rounded bg-surface-gray-2"><div class="h-1 rounded bg-surface-gray-7" :style="{ width: (poll.total ? option.votes / poll.total * 100 : 0) + '%' }" /></div>
      </div>
      <p class="text-xs text-ink-gray-5">{{ poll.total }} {{ poll.total === 1 ? 'vote' : 'votes' }}</p>
    </div>
    <div v-else-if="data.kind === 'unsupported'" class="space-y-1" role="note">
      <strong v-if="unsupportedNotice(data).poll" class="flex items-center gap-1"><FeatherIcon name="vote" :size="14" />Poll from customer</strong>
      <p class="text-ink-gray-7">{{ unsupportedNotice(data).reason }}</p>
      <p v-if="unsupportedNotice(data).meta" class="text-xs text-ink-gray-5">WhatsApp: {{ unsupportedNotice(data).meta }}</p>
    </div>
    <div v-else>
      <p>{{ data.caption || message.content || data.kind }}</p>
      <p v-if="data.media?.file_name || data.media?.filename">
        {{ data.media.file_name || data.media.filename }}
      </p>
    </div>
    </template>
    <MessageTranslation v-if="translationEnabled && ['text','audio','voice'].includes(data.kind) && !message._pending" :message="message" @visible="translationOpen=$event" />
    <MessageTranscript v-if="['audio','voice'].includes(data.kind) && !message._pending" :message="message" />
    <p v-if="data.referral" class="text-xs text-ink-gray-5 break-words">
      From ad{{ data.referral.headline ? ": " + data.referral.headline : "" }}
    </p>
    <p v-if="showStatusMeta && message.status === 'Failed' && message.delivery_error" class="text-xs text-ink-red-3 break-words" role="alert">
      {{ deliveryError(message.delivery_error) }}
    </p>
    <dl
      v-if="data.form_response"
      class="rounded border p-3 text-sm space-y-2"
      aria-label="Submitted form"
    >
      <div v-for="(value, key) in data.form_response" :key="key">
        <dt class="font-medium break-words">{{ key.replaceAll("_", " ") }}</dt>
        <dd class="whitespace-pre-wrap break-words text-ink-gray-6">
          {{
            typeof value === "object" ? JSON.stringify(value) : String(value)
          }}
        </dd>
      </div>
    </dl>
    <div
      v-if="showReactions && reactionLabels(message.reactions).length"
      class="message-reactions"
      aria-label="Reactions"
    >
      <span
        v-for="reaction in reactionLabels(message.reactions)"
        :key="reaction"
        class="message-reaction"
        >{{ reaction }}</span
      >
    </div>
    <span v-if="showStatusMeta && message.edited_at" class="text-xs text-ink-gray-5">Edited</span>
  </div>
</template>
