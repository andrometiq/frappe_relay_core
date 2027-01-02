<script setup>
import { FeatherIcon } from '@relay/ui'
// One of the three parts of a campaign: its number or a tick, its name, one line and its content.
defineProps({ number: Number, title: String, state: { type: String, default: 'later' }, action: String, disabled: Boolean })
defineEmits(['act'])
</script>

<template>
  <section class="part" :aria-label="title">
    <span class="part__mark" :class="'is-' + state" :aria-label="state === 'done' ? 'Ready' : undefined"><FeatherIcon v-if="state === 'done'" name="check" :size="16" /><template v-else>{{ number }}</template></span>
    <div class="part__head"><h2>{{ title }}</h2><button v-if="action" type="button" class="work-link hit-zone" :disabled="disabled" :aria-label="`${action}: ${title}`" @click="$emit('act')">{{ action }}</button></div>
    <div v-if="$slots.line" class="part__line"><slot name="line" /></div>
    <div v-if="$slots.default" class="part__body"><slot /></div>
  </section>
</template>

<style scoped>
.part { display:grid; grid-template-columns:32px minmax(0,1fr); gap:0 16px; padding:22px 0; border-bottom:1px solid var(--relay-stroke); }
.part:first-child { border-top:1px solid var(--relay-stroke); }
.part__mark { display:grid; place-items:center; width:28px; height:28px; border-radius:50%; background:var(--relay-layer-strong); color:var(--relay-ink-3); font-size:14px; font-weight:600; }
.part__mark.is-now { background:var(--relay-accent); color:var(--relay-accent-ink); }
.part__mark.is-done { background:var(--surface-green-1); color:var(--relay-green); }
.part__head { display:flex; align-items:center; justify-content:space-between; gap:12px; min-height:28px; }
h2 { font-size:17px; font-weight:600; line-height:24px; }
.part__line { grid-column:2; color:var(--relay-ink-3); font-size:15px; line-height:22px; overflow-wrap:anywhere; }
.part__line :deep(b) { color:var(--relay-ink); font-weight:600; }
.part__body { grid-column:2; display:grid; gap:14px; min-width:0; margin-top:14px; }
@media (max-width:768px) { .part { grid-template-columns:28px minmax(0,1fr); gap:0 12px; padding:18px 0; } .part__body { grid-column:1 / -1; } }
</style>
