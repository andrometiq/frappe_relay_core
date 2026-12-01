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
      :aria-pressed="pressed" :disabled="busy" @click="emit('open', row)">
      <span class="directory-avatar"><Avatar :label="rowTitle(row)" /></span>
      <span class="directory-contact-copy">
        <span class="directory-contact-top"><strong>{{ rowTitle(row) }}</strong><FeatherIcon v-if="row.starred" name="star" :size="12" class="directory-star" aria-label="Starred" /><time :title="row.latest_at" :datetime="row.latest_at">{{ listTime(row.latest_at) }}</time></span>
        <span class="directory-contact-bottom"><span v-if="manyNumbers && !row.threads?.length && numberName(capabilities, row.channel)" class="number-tag">{{ numberName(capabilities, row.channel) }}</span><small>{{ row.latest_preview || 'No messages yet' }}</small></span>
        <span class="directory-row-channels">
          <span v-for="mark in rowChannels(row)" :key="mark.channel + mark.endpoint" class="row-channel" :class="{ 'is-unread': mark.unread }" :data-provider="mark.provider" :title="mark.label" role="img" :aria-label="mark.label"><FeatherIcon :name="mark.icon" :size="12" /></span>
          <span v-if="capabilities.folders && row.folder && folderLabel(folders, row.folder)" class="row-badge is-folder"><span class="row-folder-dot" :style="{ background: folderColor(row.folder) }" aria-hidden="true" />{{ folderLabel(folders, row.folder) }}</span>
          <span v-if="row.unlinked && !canLink" class="row-badge directory-unlinked">Not linked</span>
          <span v-if="row.open_tickets" class="row-badge is-ticket">{{ row.open_tickets > 1 ? row.open_tickets + ' tickets' : 'Ticket' }}</span>
          <span v-if="waitingLabel(row)" class="row-badge is-waiting">{{ waitingLabel(row) }}</span>
          <span v-if="row.unread" class="directory-unread" :aria-label="`${row.unread} unread messages`">{{ row.unread > 99 ? '99+' : row.unread }}</span>
        </span>
      </span>
    </button>
    <button v-if="canLink" type="button" class="directory-link" :aria-label="'Link ' + rowTitle(row) + ' to a business record'" @click="emit('link', row)">Link</button>
    <button type="button" class="directory-row-menu" aria-label="Chat actions" title="Chat actions" @click="emit('actions', $event, $event.currentTarget, row)"><FeatherIcon name="more-horizontal" :size="16" /></button>
  </div>
</template>

<style scoped>
.directory-row { position:relative; height:var(--row-height); overflow:hidden; content-visibility:auto; contain-intrinsic-size:auto var(--row-height); }
/* Rows follow the approved mockup: 36px avatar, 13.5px name, 13px preview, one line of 18px channel marks and badges. */
.directory-rows .directory-row > .directory-contact { position:relative; display:flex; align-items:flex-start; gap:10px; width:100%; min-height:0; margin:0; padding:11px 14px; border:0; border-bottom:1px solid var(--relay-stroke); border-radius:0; background:transparent; box-shadow:none; text-align:left; height:100%; overflow:hidden; }
.directory-rows .directory-row > .directory-contact:hover { background:var(--relay-hover); }
.directory-rows .directory-row > .directory-contact[aria-pressed=true] { background:var(--relay-accent-soft); box-shadow:none; }
.directory-rows .directory-row > .directory-contact[aria-pressed=true]::before { content:none; }
.directory-avatar { flex:none; }
.directory-avatar :deep(.relay-avatar) { width:36px; height:36px; border:0; font-size:13px; }
.directory-contact-copy { display:flex; flex:1; flex-direction:column; min-width:0; }
.directory-contact-top { display:flex; align-items:center; gap:6px; min-width:0; }
.directory-contact-top strong { min-width:0; overflow:hidden; color:var(--relay-ink); font-size:13.5px; font-weight:600; line-height:20px; text-overflow:ellipsis; white-space:nowrap; }
.directory-contact-top time { flex:none; margin-left:auto; color:var(--relay-ink-soft); font-size:11.5px; }
.directory-contact-bottom { display:flex; align-items:center; gap:6px; min-width:0; margin-top:2px; }
.directory-contact-bottom small { flex:1; min-width:0; margin:0; overflow:hidden; color:var(--relay-ink-3); font-size:13px; line-height:18px; text-overflow:ellipsis; white-space:nowrap; }
.directory-contact.is-unread .directory-contact-bottom small { color:var(--relay-ink); font-weight:500; }
.directory-star { flex:none; color:var(--relay-ink-3); fill:currentColor; }
.directory-row-channels { display:flex; align-items:center; gap:5px; min-width:0; min-height:18px; margin-top:6px; }
.row-channel { position:relative; display:grid; flex:none; place-items:center; width:18px; height:18px; border-radius:4px; background:var(--relay-hover); color:var(--relay-ink-3); }
.row-channel :deep(svg) { width:11px; height:11px; }
.row-channel[data-provider="WhatsApp"] { color:var(--relay-whatsapp); }
.row-channel[data-provider="Telegram"] { color:var(--relay-telegram); }
.row-channel[data-provider="Email"] { color:var(--relay-email); }
/* The channel holding the unread message carries a blue ring and dot. */
.row-channel.is-unread { background:var(--relay-accent-soft); box-shadow:inset 0 0 0 1px var(--relay-accent); }
.row-channel.is-unread::after { content:""; position:absolute; top:-3px; right:-3px; width:7px; height:7px; border:1.5px solid var(--relay-layer); border-radius:50%; background:var(--relay-accent); }
.row-badge { display:inline-flex; flex:none; align-items:center; gap:4px; max-width:120px; height:18px; padding:0 7px; overflow:hidden; border-radius:4px; background:var(--relay-hover); color:var(--relay-ink-3); font-size:11px; font-weight:500; text-overflow:ellipsis; white-space:nowrap; }
.directory-row-channels > .row-badge:not(.is-folder,.directory-unlinked), .directory-row-channels > .directory-unread { margin-left:auto; }
.directory-row-channels > .row-badge:not(.is-folder,.directory-unlinked) ~ :is(.row-badge,.directory-unread) { margin-left:0; }
.row-badge.is-ticket { background:var(--relay-warning-bg); color:var(--relay-warning-ink); }
.row-badge.is-waiting { background:var(--relay-note-bg); color:var(--relay-note-ink); }
.row-folder-dot { flex:none; width:6px; height:6px; border-radius:2px; }
.directory-unread { display:grid; flex:none; place-items:center; min-width:18px; height:18px; padding:0 5px; border-radius:9px; background:var(--relay-accent); color:var(--relay-accent-ink); font-size:11px; font-weight:600; }
/* Link is a small pill on the last line, like the row badges; an invisible frame keeps a 44px tap target on phones. */
.directory-link { position:absolute; right:14px; bottom:11px; display:inline-flex; align-items:center; height:18px; min-height:0; padding:0 8px; border-radius:4px; background:var(--relay-accent-soft); color:var(--relay-accent-text); font-size:11px; font-weight:600; }
.directory-link:hover { box-shadow:inset 0 0 0 1px var(--relay-accent); }
.directory-link:focus-visible { outline:2px solid var(--relay-accent); outline-offset:1px; }
.directory-row:has(.directory-link) .directory-row-channels { padding-right:48px; }
.directory-row-menu { position:absolute; top:8px; right:8px; display:grid; place-items:center; width:26px; height:26px; border-radius:6px; background:var(--relay-layer); color:var(--relay-ink-2); box-shadow:var(--relay-shadow-1); opacity:0; pointer-events:none; }
.directory-row:hover > .directory-row-menu, .directory-row-menu:focus-visible { opacity:1; pointer-events:auto; }
@media (hover:hover) { .directory-row:hover .directory-contact-top time { visibility:hidden; } }
@media (hover:none) { .directory-row-menu { display:none; } }
/* Phones: the same rows a little tighter, with a 40px avatar. */
@media (max-width:768px) {
  .directory-rows .directory-row > .directory-contact { gap:12px; padding:8px 16px; }
  .directory-avatar { margin-top:2px; }
  .directory-avatar :deep(.relay-avatar) { width:40px; height:40px; font-size:14px; }
  .directory-contact-top strong { font-size:14.5px; }
  .directory-contact-bottom { margin-top:1px; }
  .directory-contact-bottom small { font-size:13.5px; }
  .directory-row-channels { gap:4px; min-height:16px; margin-top:3px; }
  .row-channel { width:16px; height:16px; }
  .row-channel :deep(svg) { width:10px; height:10px; }
  .row-badge { height:16px; padding:0 6px; font-size:10.5px; }
  .directory-unread { min-width:16px; height:16px; font-size:10.5px; }
  .directory-link { right:16px; bottom:8px; height:16px; font-size:10.5px; }
  .directory-link::before { content:""; position:absolute; inset:-14px -6px; }
}
</style>
