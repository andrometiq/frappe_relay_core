<script setup>
import { nextTick, onMounted, ref, watch } from 'vue'
import { Button, FeatherIcon } from '@relay/ui'
import ChatPanel from '../messages/ChatPanel.vue'

// One campaign or flow on a page of its own, laid out as a ticket: the way back, the actions, one column and a details drawer.
const props = defineProps({ title: { type: String, required: true }, back: { type: String, required: true }, label: String, place: String, hasDetails: Boolean, busy: Boolean })
const emit = defineEmits(['close'])
const details = defineModel('details', { type: Boolean, default: false })
const root = ref(null), heading = ref(null)
function top() { root.value?.scrollTo?.(0, 0); heading.value?.focus?.({ preventScroll: true }) }
onMounted(top)
watch(() => props.place, () => nextTick(top))
// Escape leaves the page, but never while the person is writing or a list is open.
function escape(event) {
  if (!event.defaultPrevented && !event.target.closest('input, textarea, select, [role=menu], [role=dialog], [role=combobox], .work-open')) emit('close')
}
</script>

<template>
  <section class="work-page" :aria-label="label || title" :aria-busy="busy" @keydown.esc="escape">
    <div ref="root" class="work-page__scroll">
      <header class="work-page__bar">
        <button type="button" class="work-page__back hit-zone" :aria-label="'Back to ' + back" @click="emit('close')"><FeatherIcon name="chevron-left" :size="18" /><span>{{ back }}</span></button>
        <Button v-if="hasDetails" icon="info" variant="ghost" class="work-page__details hit-zone" aria-label="Details" title="Details" :aria-expanded="details" @click="details = !details" />
        <slot name="actions" />
      </header>
      <div class="work-page__column">
        <div><h1 ref="heading" tabindex="-1">{{ title }}</h1><slot name="sub" /></div>
        <slot />
      </div>
    </div>
    <ChatPanel v-if="hasDetails && details" class="work-page__drawer work-small" title="Details" @close="details = false" @keydown.esc.stop="details = false"><slot name="details" /></ChatPanel>
  </section>
</template>

<style scoped>
.work-page { position:relative; display:flex; flex:1; min-width:0; min-height:0; background:var(--relay-layer); color:var(--relay-ink); }
.work-page__scroll { flex:1; min-width:0; overflow-y:auto; scrollbar-width:thin; scrollbar-color:var(--relay-stroke-strong) transparent; }
.work-page__bar { position:sticky; top:0; z-index:3; display:flex; align-items:center; gap:12px; height:64px; padding:0 32px; background:var(--relay-layer); }
.work-page__back { display:inline-flex; align-items:center; gap:6px; min-width:0; margin-right:auto; border-radius:6px; color:var(--relay-ink-3); font-size:14px; font-weight:500; }
.work-page__back span { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.work-page__back:hover { color:var(--relay-ink); }
.work-page__back:focus-visible { outline:2px solid var(--relay-accent); outline-offset:4px; }
.work-page__details { flex:none; width:36px; height:36px; color:var(--relay-ink-3); }
.work-page__column { display:flex; flex-direction:column; gap:22px; width:100%; max-width:828px; margin:0 auto; padding:10px 24px 48px; }
h1 { font-size:26px; font-weight:600; line-height:34px; letter-spacing:-.01em; overflow-wrap:anywhere; }
h1:focus { outline:0; }
.work-page__drawer { position:absolute; inset:0 0 0 auto; z-index:7; width:380px; max-width:calc(100% - 24px); box-shadow:var(--relay-shadow-2); }
@media (max-width:820px) {
  .work-page { position:fixed; inset:0; z-index:55; padding-top:env(safe-area-inset-top); }
  .work-page__bar { gap:8px; height:60px; padding:0 16px 0 10px; }
  .work-page__column { gap:18px; padding:4px 16px calc(32px + env(safe-area-inset-bottom)); }
  h1 { font-size:22px; line-height:29px; }
  .work-page__drawer { position:fixed; inset:0; z-index:60; width:auto; max-width:none; }
}
</style>
