<script setup>
import { onMounted, onBeforeUnmount, ref } from 'vue'
import { Button } from '@relay/ui'
import { useMobileLayout } from '../../composables/useMobileLayout'

// Slide-over / docked side panel of the chat: closed by default, opens smoothly on Info click.
const props = defineProps({ title: String, subtitle: String, takeFocus: { type: Boolean, default: true } })
const emit = defineEmits(['close'])
const isMobile = useMobileLayout()
const panel = ref(null)
const origin = props.takeFocus ? document.activeElement : null
onMounted(() => { if (props.takeFocus) panel.value?.querySelector('button')?.focus({ preventScroll: true }) })
onBeforeUnmount(() => { if (origin?.isConnected) origin.focus({ preventScroll: true }) })
</script>

<template>
  <aside ref="panel" class="chat-panel" :aria-label="title" @keydown.esc="emit('close')">
    <header class="chat-panel-head">
      <Button v-if="isMobile" icon="chevron-left" variant="ghost" aria-label="Close" title="Back" @click="emit('close')" />
      <div class="chat-panel-title"><h2>{{ title }}</h2><p v-if="subtitle">{{ subtitle }}</p></div>
      <Button v-if="!isMobile" icon="x" variant="ghost" aria-label="Close" title="Close" @click="emit('close')" />
    </header>
    <div class="chat-panel-body"><slot /></div>
  </aside>
</template>

<style scoped>
.chat-panel { display:flex; flex-direction:column; flex:none; width:var(--relay-drawer-w, 344px); max-width:45%; min-height:0; border-left:1px solid var(--relay-stroke); background:var(--relay-layer); color:var(--relay-ink); animation:relay-drawer-in 180ms var(--relay-ease); }
@keyframes relay-drawer-in { from { opacity:0; transform:translateX(14px); } to { opacity:1; transform:none; } }
.chat-panel-head { display:flex; align-items:center; gap:8px; height:var(--relay-header-h, 56px); min-height:var(--relay-header-h, 56px); padding:0 10px 0 16px; border-bottom:1px solid var(--relay-stroke); background:var(--relay-layer); flex-shrink:0; }
.chat-panel-head :deep(.relay-button) { width:30px; height:30px; min-height:30px; }
.chat-panel-title { flex:1; min-width:0; }
.chat-panel-title h2 { font-size:14.5px; font-weight:600; color:var(--relay-ink); }
.chat-panel-title p { margin-top:1px; font-size:11.5px; color:var(--relay-ink-soft); }
.chat-panel-body { display:flex; flex-direction:column; flex:1; min-height:0; overflow-y:auto; padding-bottom:env(safe-area-inset-bottom); }
@media (max-width: 820px) {
  .chat-panel { position:fixed; inset:0; z-index:60; width:100%; max-width:none; border-left:0; padding-top:env(safe-area-inset-top); background:var(--relay-layer); }
  .chat-panel-head { padding-left:4px; }
  .chat-panel-head :deep(.relay-button) { width:44px; height:44px; min-height:44px; }
}
</style>
