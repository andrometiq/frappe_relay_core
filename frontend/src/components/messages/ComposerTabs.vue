<script setup>
// The composer's three ways to write: a reply to the customer, an internal note for the team, or an approved template.
// A composer with several reply kinds (email: Reply, Reply all, Forward) puts its picker in the `reply` slot.
defineProps({ mode: { type: String, default: 'reply' }, template: Boolean, templateActive: Boolean, disabled: Boolean })
const emit = defineEmits(['mode', 'template'])
</script>

<template>
  <div class="composer-tabs" role="group" aria-label="Write">
    <slot name="reply"><button type="button" class="hit-zone" :aria-pressed="mode !== 'note' && !templateActive" :disabled="disabled" @click="emit('mode', 'reply')">Reply</button></slot>
    <button type="button" class="hit-zone" :aria-pressed="mode === 'note'" :disabled="disabled" @click="emit('mode', 'note')">Internal note</button>
    <button v-if="template" type="button" class="hit-zone" :aria-pressed="templateActive" :disabled="disabled" @click="emit('template')">Template</button>
  </div>
</template>

<style scoped>
.composer-tabs { display:flex; flex:none; gap:3px; padding:6px 10px; border-bottom:1px solid var(--relay-stroke); }
.composer-tabs :deep(button) { height:25px; padding:0 10px; border-radius:6px; color:var(--relay-ink-3); font-size:12px; font-weight:500; white-space:nowrap; transition:background-color 120ms ease, color 120ms ease; }
.composer-tabs :deep(button:hover:not(:disabled)) { background:var(--relay-hover); color:var(--relay-ink); }
.composer-tabs :deep(button[aria-pressed=true]) { background:var(--relay-layer-strong); color:var(--relay-ink); font-weight:600; }
.composer-tabs :deep(button:disabled) { cursor:not-allowed; opacity:.55; }
.composer-tabs :deep(button:focus-visible) { outline:2px solid var(--relay-accent); outline-offset:-2px; }
</style>
