<script setup>
import { computed } from 'vue'
import { FeatherIcon } from '@relay/ui'
import { chatRoute, messageLinks } from '../../../services/ticketDashboard'
import { relativeTime } from '../../relativeTime'

// Chats that need a reply, wait on the customer or are unread, now; every number opens the inbox with that filter.
const props = defineProps({ messages: Object })
const tiles = computed(() => messageLinks().map(link => ({ ...link, value: props.messages.totals[link.key] })))
const rows = computed(() => props.messages.types.flatMap(type => [
  { key: type.business_doctype, label: type.label, level: 'type', links: messageLinks({ businessType: type.business_doctype }), counts: type },
  ...type.rows.map(row => ({ key: type.business_doctype + '\u0000' + row.value, label: row.label, level: 'group',
    links: messageLinks({ businessType: type.business_doctype, group: row.value }), counts: row })),
]))
</script>

<template>
  <section class="workflow-card ticket-panel dashboard-messages" aria-label="Messages">
    <div class="dashboard-messages__head">
      <h3>Messages</h3>
      <a href="#/channels?tab=metrics" class="dashboard-channel-link hit-zone">
        <FeatherIcon name="chart-column" :size="13" />
        <span>Channel metrics</span>
        <FeatherIcon name="arrow-up-right" :size="13" />
      </a>
    </div>
    <div class="dashboard-tiles">
      <a v-for="tile in tiles" :key="tile.key" class="dashboard-tile" :href="tile.route" :aria-label="`${tile.label}: ${tile.value}. Show these chats`">
        <span>{{ tile.label }}</span><strong>{{ tile.value }}</strong>
      </a>
    </div>
    <table class="dashboard-table">
      <thead><tr><th>Business type and group</th><th v-for="tile in tiles" :key="tile.key">{{ tile.label }}</th></tr></thead>
      <tbody>
        <tr v-for="row in rows" :key="row.key" :class="'dashboard-row--' + row.level">
          <td class="dashboard-name" :title="row.label">{{ row.label }}</td>
          <td v-for="link in row.links" :key="link.key" :data-label="link.label">
            <a :href="link.route" class="hit-zone" :aria-label="`${link.label} in ${row.label}: ${row.counts[link.key]}`">{{ row.counts[link.key] }}</a>
          </td>
        </tr>
      </tbody>
    </table>
    <h4>Longest without a reply</h4>
    <p v-if="!messages.oldest_needs_reply.length" class="dashboard-empty">Every chat has a reply.</p>
    <ul v-else>
      <li v-for="chat in messages.oldest_needs_reply" :key="chat.kind + chat.contact + chat.doctype + chat.record">
        <a class="dashboard-chat" :href="chatRoute(chat)" :title="chat.title">
          <span class="dashboard-chat__title"><strong>{{ chat.title }}</strong><small>{{ chat.kind === 'contact' ? 'Chat' : chat.doctype }}</small></span>
          <small class="dashboard-chat__time">{{ relativeTime(chat.last_message_at) }}</small>
        </a>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.dashboard-messages__head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.dashboard-channel-link { display: inline-flex; align-items: center; gap: 4px; color: var(--relay-accent-text); font-size: 12px; font-weight: 500; text-decoration: none; white-space: nowrap; }
.dashboard-channel-link:hover { text-decoration: underline; }
.dashboard-messages h3, .dashboard-messages h4 { font-size: 13px; font-weight: 600; color: var(--ink-gray-8); }
.dashboard-empty { font-size: 13px; color: var(--ink-gray-6); }
.dashboard-tiles { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
.dashboard-tile { display: flex; flex-direction: column; gap: 2px; min-width: 0; padding: 12px 14px; border: 1px solid var(--outline-gray-2); border-radius: 8px; background: var(--surface-white); }
.dashboard-tile:hover { background: var(--surface-gray-1); }
.dashboard-tile span { overflow: hidden; color: var(--ink-gray-6); font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.dashboard-tile strong { color: var(--ink-gray-9); font-size: 22px; font-weight: 600; line-height: 28px; font-variant-numeric: tabular-nums; }
.dashboard-table { width: 100%; border-collapse: collapse; font-size: 13px; font-variant-numeric: tabular-nums; }
.dashboard-table th { padding: 6px 8px; border-bottom: 1px solid var(--outline-gray-2); color: var(--ink-gray-6); font-size: 12px; font-weight: 500; text-align: right; white-space: nowrap; }
.dashboard-table td { padding: 6px 8px; border-bottom: 1px solid var(--outline-gray-1); text-align: right; }
.dashboard-table th:first-child, .dashboard-table td:first-child { text-align: left; }
.dashboard-name { max-width: 280px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.dashboard-row--type .dashboard-name { color: var(--ink-gray-9); font-weight: 600; }
.dashboard-row--group .dashboard-name { padding-left: 24px; color: var(--ink-gray-7); }
.dashboard-table a { display: inline-flex; align-items: center; }
.dashboard-table a, .dashboard-chat { border-radius: 4px; color: var(--ink-gray-9); }
.dashboard-table a:hover { text-decoration: underline; }
.dashboard-messages ul { display: flex; flex-direction: column; gap: 2px; }
.dashboard-chat { display: flex; align-items: center; gap: 12px; min-height: 44px; padding: 4px 6px; }
.dashboard-chat:hover { background: var(--surface-gray-2); }
.dashboard-chat__title { display: flex; flex: 1; flex-direction: column; min-width: 0; }
.dashboard-chat__title strong, .dashboard-chat__title small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.dashboard-chat__title strong { color: var(--ink-gray-9); font-size: 13px; font-weight: 500; }
.dashboard-chat__title small, .dashboard-chat__time { color: var(--ink-gray-6); font-size: 12px; }
.dashboard-chat__time { flex: none; }
:is(.dashboard-tile, .dashboard-table a, .dashboard-chat):focus-visible { outline: 2px solid var(--relay-accent); outline-offset: 2px; }
@media (max-width: 900px) {
  .dashboard-tiles { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .dashboard-tile span { white-space: normal; line-height: 1.25; }
  .dashboard-table thead { display: none; }
  .dashboard-table, .dashboard-table tbody { display: block; }
  .dashboard-table tr { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px 12px; padding: 10px 0; border-bottom: 1px solid var(--outline-gray-2); }
  .dashboard-table td { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 2px 0; border: 0; }
  .dashboard-table td::before { content: attr(data-label); color: var(--ink-gray-6); font-size: 12px; }
  .dashboard-table td.dashboard-name { grid-column: 1 / -1; justify-content: flex-start; max-width: none; }
  .dashboard-table td.dashboard-name::before { display: none; }
  .dashboard-row--group .dashboard-name { padding-left: 12px; }
}
</style>
