<script setup>
import { FeatherIcon } from '@relay/ui'
import { formatBytes } from '../../services/mediaCache'
import { noteFileURL } from '../../services/threadNotes'

/** The files staff attached to a Reply with AI note: each opens in a new tab, or downloads when the browser cannot show it. */
defineProps({ files: { type: Array, default: () => [] } })
</script>

<template>
  <ul v-if="files.length" class="note-files" aria-label="Files for the AI">
    <li v-for="file in files" :key="file.file">
      <a :href="noteFileURL(file)" target="_blank" rel="noopener" :title="'Open ' + file.file_name">
        <FeatherIcon name="file" :size="13" /><span>{{ file.file_name }}</span><small v-if="file.size">{{ formatBytes(file.size) }}</small>
      </a>
      <a :href="noteFileURL(file, true)" class="note-file-download" :aria-label="'Download ' + file.file_name" :title="'Download ' + file.file_name">
        <FeatherIcon name="download" :size="13" />
      </a>
    </li>
  </ul>
</template>

<style scoped>
.note-files { display:flex; flex-wrap:wrap; gap:6px; margin:6px 0; }
.note-files li { display:flex; align-items:center; max-width:100%; border:1px solid var(--outline-gray-2); border-radius:999px; background:var(--surface-white); font-size:12px; }
.note-files a { display:flex; align-items:center; gap:4px; min-height:28px; padding:2px 8px; color:var(--ink-gray-8); }
.note-files a:hover { color:var(--ink-blue-3); }
.note-files span { overflow:hidden; max-width:200px; text-overflow:ellipsis; white-space:nowrap; }
.note-files small { color:var(--ink-gray-5); }
.note-file-download { border-left:1px solid var(--outline-gray-2); }
</style>
