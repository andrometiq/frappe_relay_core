<script setup>
import { Avatar, FeatherIcon } from '@relay/ui'
import { recordTitle } from '../../services/recordTitle'
import { listTime } from '../relativeTime'
import { folderColor, folderLabel } from '../../services/chatFolders'
import { numberName } from '../../services/whatsappNumbers'
import { rowChannels, waitingLabel } from '../../services/conversationThreads'
// One inbox row. It re-renders only when its own props change, so a page load or a scroll leaves the other rows alone.
defineProps({ row: Object, pressed: Boolean, busy: Boolean, manyNumbers: Boolean, capabilities: Object, folders: Array, canLink: Boolean })
const emit = defineEmits(['open', 'menu', 'press', 'release', 'link', 'actions'])
const rowTitle = row => recordTitle(row.kind === 'business' ? row : { display_name: row.display_name || row.contact }, 'Unknown number')
</script>
<template>
  <div class="directory-row" :data-chat="row.name" @contextmenu="emit('menu', $event, row)" @pointerdown="emit('press', $event, row)" @pointerup="emit('release')" @pointercancel="emit('release')">
    <button type="button" :aria-label="'Open chat: ' + rowTitle(row)" class="directory-contact" :class="{ 'is-unread': row.unread }"
      :aria-pressed="pressed" @click="emit('open', row)">
      <span class="directory-avatar"><Avatar :label="rowTitle(row)" /></span>
      <span class="directory-contact-copy">
        <span class="directory-contact-top">
          <strong>{{ rowTitle(row) }}</strong>
          <FeatherIcon v-if="row.starred" name="star" :size="12" class="directory-star" aria-label="Starred" />
          <time :title="row.latest_at" :datetime="row.latest_at">{{ listTime(row.latest_at) }}</time>
        </span>
        <span class="directory-contact-bottom">
          <span v-if="manyNumbers && !row.threads?.length && numberName(capabilities, row.channel)" class="number-tag">{{ numberName(capabilities, row.channel) }}</span>
          <small>{{ row.latest_preview || 'No messages yet' }}</small>
          <span v-if="row.unread" class="directory-unread" :aria-label="`${row.unread} unread messages`">{{ row.unread > 99 ? '99+' : row.unread }}</span>
        </span>
        <span class="directory-row-channels">
          <span v-for="mark in rowChannels(row)" :key="mark.channel + mark.endpoint" class="row-channel" :class="{ 'is-unread': mark.unread }" :data-provider="mark.provider" :title="mark.label" role="img" :aria-label="mark.label"><FeatherIcon :name="mark.icon" :size="11" /></span>
          <span v-if="capabilities.folders && row.folder && folderLabel(folders, row.folder)" class="row-badge is-folder"><span class="row-folder-dot" :style="{ background: folderColor(row.folder) }" aria-hidden="true" />{{ folderLabel(folders, row.folder) }}</span>
          <span v-if="row.unlinked && !canLink" class="row-badge directory-unlinked">Not linked</span>
          <span v-if="row.open_tickets" class="row-badge is-ticket">{{ row.open_tickets > 1 ? row.open_tickets + ' tickets' : 'Ticket' }}</span>
          <span v-if="waitingLabel(row)" class="row-badge is-waiting">{{ waitingLabel(row) }}</span>
        </span>
      </span>
    </button>
    <button v-if="canLink" type="button" class="directory-link" :aria-label="'Link ' + rowTitle(row) + ' to a business record'" @click="emit('link', row)">Link</button>
    <button type="button" class="directory-row-menu" aria-label="Chat actions" title="Chat actions" @click="emit('actions', $event, $event.currentTarget, row)"><FeatherIcon name="more-horizontal" :size="15" /></button>
  </div>
</template>

<style scoped>
.directory-row { position:relative; height:var(--row-height); overflow:hidden; content-visibility:auto; contain-intrinsic-size:auto var(--row-height); }
/* Clean 74px fixed-height row: Line 1 name+time, Line 2 preview+unread pill (never clipped), Line 3 channel marks+chips. */
.directory-rows .directory-row > .directory-contact { position:relative; display:flex; align-items:flex-start; gap:10px; width:100%; height:100%; min-height:0; margin:0; padding:7px 12px; border:0; border-bottom:1px solid var(--relay-stroke); border-radius:0; background:transparent; box-shadow:none; text-align:left; overflow:hidden; touch-action:manipulation; transition:background-color 110ms ease; }
.directory-rows .directory-row > .directory-contact:hover { background:var(--relay-hover); }
.directory-rows .directory-row > .directory-contact[aria-pressed=true] { background:var(--relay-accent-soft); box-shadow:inset 3px 0 0 var(--relay-accent); }
.directory-avatar { flex:none; margin-top:1px; }
.directory-avatar :deep(.relay-avatar) { width:34px; height:34px; border:0; font-size:12px; }
.directory-contact-copy { display:flex; flex:1 1 0%; flex-direction:column; gap:2px; min-width:0; }
.directory-contact-top { display:flex; align-items:center; gap:6px; min-width:0; }
.directory-contact-top strong { flex:1 1 0%; min-width:0; overflow:hidden; color:var(--relay-ink); font-size:13px; font-weight:600; line-height:18px; text-overflow:ellipsis; white-space:nowrap; }
.directory-contact-top time { flex:none; margin-left:auto; color:var(--relay-ink-soft); font-size:11px; white-space:nowrap; }
.directory-contact-bottom { display:flex; align-items:center; gap:6px; min-width:0; }
.directory-contact-bottom small { flex:1 1 0%; min-width:0; margin:0; overflow:hidden; color:var(--relay-ink-soft); font-size:12px; line-height:17px; text-overflow:ellipsis; white-space:nowrap; }
.directory-contact.is-unread .directory-contact-bottom small { color:var(--relay-ink); font-weight:500; }
.directory-star { flex:none; color:var(--relay-amber); fill:currentColor; }
.directory-unread { display:inline-grid; flex:none; place-items:center; min-width:18px; height:17px; padding:0 5px; border-radius:999px; background:var(--relay-accent); color:var(--relay-accent-ink); font-size:10.5px; font-weight:600; line-height:1; }
.directory-row-channels { display:flex; align-items:center; gap:4px; min-width:0; height:22px; margin-top:0; padding-top:3px; overflow-x:clip; overflow-y:visible; }
.row-channel { position:relative; display:grid; flex:none; place-items:center; width:17px; height:17px; border-radius:4px; background:var(--relay-layer-strong); color:var(--relay-ink-3); }
.row-channel :deep(svg) { width:11px; height:11px; }
.row-channel[data-provider="WhatsApp"] { color:var(--relay-whatsapp); }
.row-channel[data-provider="Telegram"] { color:var(--relay-telegram); }
.row-channel[data-provider="Email"] { color:var(--relay-email); }
.row-channel.is-unread { background:var(--relay-accent-soft); box-shadow:inset 0 0 0 1px var(--relay-accent); }
.row-channel.is-unread::after { content:""; position:absolute; top:-2px; right:-2px; width:6px; height:6px; border:1.5px solid var(--relay-panel); border-radius:50%; background:var(--relay-accent); }
.row-badge { display:inline-flex; flex:none; align-items:center; gap:4px; max-width:104px; height:16px; padding:0 6px; overflow:hidden; border-radius:4px; background:var(--relay-layer-strong); color:var(--relay-ink-3); font-size:10.5px; font-weight:500; text-overflow:ellipsis; white-space:nowrap; }
.row-badge.is-ticket { background:var(--relay-warning-bg); color:var(--relay-warning-ink); }
.row-badge.is-waiting { background:var(--surface-amber-1); color:var(--relay-amber-ink); }
.row-folder-dot { flex:none; width:6px; height:6px; border-radius:2px; }
.directory-link { position:absolute; right:12px; bottom:8px; display:inline-flex; align-items:center; height:17px; min-height:0; padding:0 7px; border-radius:4px; background:var(--relay-accent-soft); color:var(--relay-accent-text); font-size:10.5px; font-weight:600; }
.directory-link:hover { box-shadow:inset 0 0 0 1px var(--relay-accent); }
.directory-link:focus-visible { outline:2px solid var(--relay-accent); outline-offset:1px; }
.directory-row:has(.directory-link) .directory-row-channels { padding-right:46px; }
.directory-row-menu { position:absolute; top:7px; right:8px; display:grid; place-items:center; width:24px; height:24px; border-radius:6px; background:var(--relay-layer); color:var(--relay-ink-2); box-shadow:var(--relay-shadow-1); opacity:0; pointer-events:none; }
.directory-row:hover > .directory-row-menu, .directory-row-menu:focus-visible { opacity:1; pointer-events:auto; }
@media (hover:hover) { .directory-row:hover .directory-contact-top time { visibility:hidden; } }
@media (hover:none) { .directory-row-menu { display:none; } }
@media (max-width:820px) {
  .directory-rows .directory-row > .directory-contact { gap:11px; padding:7px 14px; }
  .directory-avatar :deep(.relay-avatar) { width:38px; height:38px; font-size:13px; }
  .directory-contact-top strong { font-size:14px; }
  .directory-contact-bottom small { font-size:13px; }
  .directory-link { right:14px; bottom:8px; }
  .directory-link::before { content:""; position:absolute; inset:-14px -6px; }
}
</style>
