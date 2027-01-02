<script setup>
import { computed, ref, watch } from "vue";
import { Button, FeatherIcon } from "@relay/ui";

const props = defineProps({
  message: Object,
  email: Object,
  body: { type: String, default: "" },
});

const expanded = ref(true);
const detailsOpen = ref(false);

const isOutgoing = computed(() => props.message?.direction === "Outgoing");
const isAutomated = computed(() => Boolean(props.message?.sender?.automated));
const directionLabel = computed(() => {
  if (!isOutgoing.value) return "Received";
  return isAutomated.value ? "Sent · Auto" : "Sent";
});

const fromLabel = computed(() => {
  if (props.email?.from) return Array.isArray(props.email.from) ? props.email.from.join(", ") : props.email.from;
  if (isOutgoing.value) return props.message?.sender?.name || props.message?.channel_title || "Our team";
  return props.message?.contact_label || props.message?.sender_endpoint || "Sender";
});

const toList = computed(() => {
  const val = props.email?.to;
  if (!val) return [];
  return Array.isArray(val) ? val.filter(Boolean) : [val];
});

const ccList = computed(() => {
  const val = props.email?.cc;
  if (!val) return [];
  return Array.isArray(val) ? val.filter(Boolean) : [val];
});

const recipientSummary = computed(() => {
  const all = [...toList.value, ...ccList.value];
  if (!all.length) return "";
  if (all.length === 1) return all[0];
  return `${all[0]} +${all.length - 1}`;
});

const plainBody = computed(() => (props.body || props.message?.content || "").trim());
const hasHTML = computed(() => Boolean(props.email?.html && String(props.email.html).trim()));
// Automatically show HTML body when an email has HTML and no plain-text fallback so emails never look empty.
const showHTML = ref(!plainBody.value && hasHTML.value);
watch(
  () => [props.message?.name, hasHTML.value, plainBody.value],
  () => {
    showHTML.value = !plainBody.value && hasHTML.value;
  },
);

const timestampLabel = computed(() => {
  const raw = props.message?.sent_at || props.message?.creation || "";
  if (!raw) return "";
  const dt = new Date(String(raw).replace(" ", "T"));
  if (Number.isNaN(dt.getTime())) return "";
  const sameYear = dt.getFullYear() === new Date().getFullYear();
  return new Intl.DateTimeFormat([], {
    month: "short",
    day: "numeric",
    ...(sameYear ? {} : { year: "numeric" }),
    hour: "2-digit",
    minute: "2-digit",
  }).format(dt);
});

const html = computed(() => {
  const baseStyle =
    "<style>" +
    'html,body{margin:0;padding:14px 16px;font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;font-size:13.5px;line-height:1.6;color:#111827;background:#ffffff;word-break:break-word;}' +
    "p{margin:0 0 10px;}p:last-child{margin-bottom:0;}" +
    "table{border-collapse:collapse;width:100%;max-width:100%;margin:10px 0;font-size:13px;}" +
    "th,td{padding:8px 10px;border:1px solid #e5e7eb;text-align:left;vertical-align:top;}" +
    "th{background:#f8f9fb;font-weight:600;color:#374151;}" +
    "a{color:#2563eb;}img{max-width:100%;height:auto;}" +
    "blockquote{margin:10px 0;padding:4px 12px;border-left:3px solid #d1d5db;color:#4b5563;}" +
    "</style>";
  return (
    '<meta charset="utf-8">' +
    '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src data:; style-src \'unsafe-inline\'">' +
    '<meta name="viewport" content="width=device-width,initial-scale=1">' +
    baseStyle +
    (props.email?.html || "")
  );
});

function formatBytes(size) {
  const n = Number(size);
  if (!Number.isFinite(n) || n <= 0) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

function attachment(index) {
  return (
    "/api/method/relay_core.attachments.read?message=" +
    encodeURIComponent(props.message.name) +
    "&index=" +
    index +
    "&download=1"
  );
}
</script>
<template>
  <article
    class="email-content email-card"
    :class="{
      collapsed: !expanded,
      'is-incoming': !isOutgoing,
      'is-outgoing': isOutgoing,
      'is-automated': isAutomated,
    }"
    aria-label="Email message"
  >
    <div class="email-card-head">
      <button type="button" class="email-card-toggle" :aria-expanded="expanded" @click="expanded = !expanded">
        <div class="email-head-top">
          <span class="email-dir-pill" :class="{ 'is-sent': isOutgoing, 'is-received': !isOutgoing }">
            <FeatherIcon :name="isOutgoing ? 'arrow-up-right' : 'inbox'" :size="11" aria-hidden="true" />
            {{ directionLabel }}
          </span>
          <strong class="email-subject">{{ email.subject || "(No subject)" }}</strong>
          <span v-if="email.attachments?.length" class="email-attach-count" :title="`${email.attachments.length} attachment(s)`">
            <FeatherIcon name="paperclip" :size="11" aria-hidden="true" />{{ email.attachments.length }}
          </span>
          <time v-if="timestampLabel" class="email-time">{{ timestampLabel }}</time>
          <FeatherIcon :name="expanded ? 'chevron-down' : 'chevron-right'" :size="15" class="email-chevron" aria-hidden="true" />
        </div>
        <div class="email-from-line">
          <span class="email-from-label"><strong>From:</strong> {{ fromLabel }}</span>
          <span v-if="recipientSummary && !detailsOpen" class="email-to-preview">
            <strong>To:</strong> {{ recipientSummary }}
          </span>
        </div>
      </button>

      <div v-if="toList.length || ccList.length" class="email-details-bar">
        <button
          type="button"
          class="email-details-toggle hit-zone"
          :aria-expanded="detailsOpen"
          @click.stop="detailsOpen = !detailsOpen"
        >
          <span>{{ detailsOpen ? "Hide recipients" : "To / CC details" }}</span>
          <FeatherIcon name="chevron-down" :size="12" class="email-details-caret" :class="{ 'is-open': detailsOpen }" aria-hidden="true" />
        </button>
        <div v-if="detailsOpen" class="email-addrs-expanded">
          <div v-if="toList.length"><strong>To:</strong> <span>{{ toList.join(", ") }}</span></div>
          <div v-if="ccList.length"><strong>CC:</strong> <span>{{ ccList.join(", ") }}</span></div>
        </div>
      </div>
    </div>

    <div v-if="expanded" class="email-card-body">
      <p v-if="plainBody && !showHTML" class="email-plain-body">{{ plainBody }}</p>

      <div v-if="hasHTML" class="email-html-wrap">
        <div class="email-html-bar">
          <Button
            size="xs"
            variant="subtle"
            :icon-left="showHTML ? 'file-text' : 'globe'"
            :label="showHTML ? 'Show plain text' : 'View HTML email'"
            @click="showHTML = !showHTML"
          />
        </div>
        <iframe
          v-if="showHTML"
          sandbox
          :srcdoc="html"
          title="Email HTML preview"
          class="email-html-frame"
          referrerpolicy="no-referrer"
        />
      </div>

      <p v-if="!plainBody && !hasHTML" class="email-empty-body">(No message content)</p>

      <div v-if="email.attachments?.length" class="email-attachments-list" aria-label="Email attachments">
        <a
          v-for="(file, index) in email.attachments"
          :key="index"
          :href="attachment(index)"
          target="_blank"
          rel="noopener noreferrer"
          class="email-attach-pill"
        >
          <FeatherIcon name="paperclip" :size="13" class="email-attach-icon" aria-hidden="true" />
          <span class="email-attach-name">{{ file.filename || "Attachment " + (index + 1) }}</span>
          <small v-if="formatBytes(file.size)" class="email-attach-size">{{ formatBytes(file.size) }}</small>
          <span class="email-attach-dl" aria-label="Download attachment">
            <FeatherIcon name="download" :size="12" aria-hidden="true" />
          </span>
        </a>
      </div>
    </div>
  </article>
</template>

<style scoped>
.email-content.email-card {
  width: 100%;
  border: 1px solid var(--relay-border, var(--relay-stroke));
  border-left: 3px solid var(--relay-email);
  border-radius: 12px;
  background: var(--relay-layer);
  box-shadow: var(--relay-shadow-1);
  overflow: hidden;
  text-align: left;
}
.email-content.email-card.is-outgoing {
  border-left-color: var(--relay-accent);
}
.email-content.email-card.is-automated {
  border-left-color: var(--relay-purple);
}

.email-card-head {
  background: var(--relay-subtle, var(--relay-panel));
  border-bottom: 1px solid var(--relay-border, var(--relay-stroke));
}
.email-card.collapsed .email-card-head {
  border-bottom: 0;
}

.email-card-toggle {
  display: flex;
  flex-direction: column;
  gap: 6px;
  width: 100%;
  padding: 12px 16px 8px;
  background: transparent;
  border: 0;
  text-align: left;
  cursor: pointer;
  transition: background-color 120ms ease;
}
.email-card-toggle:hover {
  background: var(--relay-hover);
}

.email-head-top {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  width: 100%;
}

.email-dir-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex: none;
  height: 20px;
  padding: 0 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.01em;
  white-space: nowrap;
}
.email-dir-pill.is-received {
  background: var(--surface-blue-1);
  color: var(--relay-email);
}
.email-dir-pill.is-sent {
  background: var(--surface-green-1);
  color: var(--relay-green);
}

.email-subject {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--relay-ink);
}

.email-attach-count {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  flex: none;
  height: 20px;
  padding: 0 7px;
  border-radius: 999px;
  background: var(--relay-layer-strong);
  color: var(--relay-ink-3);
  font-size: 11px;
  font-weight: 600;
}

.email-time {
  flex: none;
  font-size: 11.5px;
  color: var(--relay-ink-soft);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.email-chevron {
  flex: none;
  color: var(--relay-ink-soft);
}

.email-from-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 14px;
  font-size: 12px;
  color: var(--relay-ink-3);
}
.email-from-line strong {
  font-weight: 600;
  color: var(--relay-ink-2);
}
.email-from-label,
.email-to-preview {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 100%;
}

.email-details-bar {
  padding: 0 16px 10px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.email-details-toggle {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  align-self: flex-start;
  height: 26px;
  min-height: 26px;
  min-width: 0;
  padding: 0 6px;
  margin-left: -6px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--relay-ink-soft);
  font-size: 11.5px;
  font-weight: 500;
  cursor: pointer;
}
.email-details-toggle:hover {
  background: var(--relay-hover);
  color: var(--relay-ink);
}
.email-details-caret {
  transition: transform 120ms ease;
}
.email-details-caret.is-open {
  transform: rotate(180deg);
}
.email-addrs-expanded {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 8px 10px;
  border: 1px solid var(--relay-border, var(--relay-stroke));
  border-radius: 8px;
  background: var(--relay-layer);
  font-size: 12px;
  color: var(--relay-ink-3);
  overflow-wrap: anywhere;
}
.email-addrs-expanded strong {
  color: var(--relay-ink-2);
  font-weight: 600;
  margin-right: 4px;
}

.email-card-body {
  padding: 16px 18px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.email-plain-body {
  margin: 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--relay-ink);
}
.email-empty-body {
  margin: 0;
  font-size: 13px;
  font-style: italic;
  color: var(--relay-ink-soft);
}
.email-html-wrap {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 10px;
}
.email-html-bar {
  display: flex;
  align-items: center;
  gap: 8px;
}
.email-html-frame {
  width: 100%;
  min-height: 240px;
  height: 360px;
  resize: vertical;
  border: 1px solid var(--relay-border, var(--relay-stroke));
  border-radius: 8px;
  background: #ffffff;
}

.email-attachments-list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding-top: 12px;
  border-top: 1px solid var(--relay-border, var(--relay-stroke));
}
.email-attach-pill {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  max-width: 100%;
  min-height: 32px;
  padding: 4px 10px;
  border: 1px solid var(--relay-border, var(--relay-stroke));
  border-radius: 8px;
  background: var(--relay-subtle, var(--relay-panel));
  color: var(--relay-ink);
  font-size: 12px;
  font-weight: 500;
  text-decoration: none;
  transition: background-color 110ms ease, border-color 110ms ease;
}
.email-attach-pill:hover {
  background: var(--relay-hover);
  border-color: var(--relay-stroke-strong);
}
.email-attach-icon {
  flex: none;
  color: var(--relay-ink-soft);
}
.email-attach-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 220px;
}
.email-attach-size {
  flex: none;
  font-size: 11px;
  color: var(--relay-ink-soft);
}
.email-attach-dl {
  display: inline-grid;
  place-items: center;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: var(--relay-layer-strong);
  color: var(--relay-ink-2);
  flex: none;
}

@media (max-width: 820px) {
  .email-card-toggle {
    padding: 10px 40px 6px 12px;
  }
  .email-details-bar {
    padding: 0 12px 8px;
  }
  .email-card-body {
    padding: 12px 14px;
  }
  .email-head-top {
    flex-wrap: wrap;
    row-gap: 4px;
  }
  .email-subject {
    flex-basis: calc(100% - 96px);
  }
}
</style>
