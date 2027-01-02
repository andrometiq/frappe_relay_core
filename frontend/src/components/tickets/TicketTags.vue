<script setup>
import { Badge } from '@relay/ui'
import { ticketColour } from '../../services/ticketSettings'
import { shownTags } from '../../services/ticketList'

// The tags of a ticket in small: two of them and how many more there are.
defineProps({ tags: { type: Array, default: () => [] } })
</script>

<template>
  <span v-if="tags.length" class="ticket-tags">
    <Badge v-for="tag in shownTags(tags).shown" :key="tag.name" :label="tag.label" :theme="ticketColour(tag)" :title="tag.label" />
    <small v-if="shownTags(tags).more.length" :title="shownTags(tags).more.map(tag => tag.label).join(', ')">+{{ shownTags(tags).more.length }}</small>
  </span>
</template>

<style scoped>
.ticket-tags { display:inline-flex; flex:none; align-items:center; gap:4px; max-width:50%; }
.ticket-tags :deep(.relay-badge) { display:inline-block; min-width:0; max-width:150px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.ticket-tags small { color:var(--relay-ink-3); font-size:12px; }
</style>
