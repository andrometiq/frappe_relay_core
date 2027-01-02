<script setup>
import { computed } from 'vue'
import { Badge, FeatherIcon } from '@relay/ui'
import { lineSummary } from '../../services/flowLines.js'
import { resultTheme } from '../../services/flowWaiting.js'

// What follows one answer, closed: the answer, what we say and its word in the report. Without `open` it only shows.
const props = defineProps({ line: { type: Object, required: true }, nodes: { type: Array, required: true }, colors: Object, problems: { type: Array, default: () => [] }, readOnly: Boolean })
defineEmits(['open'])
const says = computed(() => lineSummary(props.line, props.nodes))
</script>

<template>
  <component :is="readOnly ? 'div' : 'button'" :type="readOnly ? undefined : 'button'" class="flow-line" :class="{ 'is-open': says.open }" :aria-expanded="readOnly ? undefined : false" @click="readOnly || $emit('open')">
    <span class="flow-line__key"><span v-if="line.kind === 'button'" class="work-answer">{{ line.label }}</span><template v-else>{{ line.label }}</template></span>
    <span class="flow-line__words"><span v-if="says.text">{{ says.text }}</span><span v-if="says.open" class="flow-line__ask">Choose what happens</span><span v-if="says.more" class="work-quiet">{{ says.more }}</span>
      <span v-for="text in problems" :key="text" class="work-problem">{{ text }}</span></span>
    <span class="flow-line__result"><Badge v-if="says.result" class="work-pill" :label="says.result" :theme="resultTheme(says.result, colors)" /><span v-else-if="says.quiet" class="work-quiet">{{ says.quiet }}</span></span>
    <FeatherIcon v-if="!readOnly" name="chevron-right" :size="18" class="flow-line__arrow" />
  </component>
</template>

<style scoped>
.flow-line { display:grid; grid-template-columns:var(--flow-key,128px) minmax(0,1fr) auto 18px; gap:16px; align-items:center; width:100%; padding:var(--flow-space,18px) 0; border-bottom:1px solid var(--relay-stroke); color:var(--relay-ink); font-size:var(--flow-font,16px); line-height:var(--flow-height,24px); text-align:left; }
button.flow-line:hover .flow-line__arrow { color:var(--relay-ink); }
.flow-line:focus-visible { outline:2px solid var(--relay-accent); outline-offset:2px; border-radius:6px; }
.flow-line__key { display:flex; align-self:start; align-items:center; min-width:0; min-height:30px; font-weight:600; overflow-wrap:anywhere; }
.flow-line__words { display:flex; flex-direction:column; gap:3px; min-width:0; overflow-wrap:anywhere; }
.flow-line__words > :first-child { display:-webkit-box; overflow:hidden; -webkit-box-orient:vertical; -webkit-line-clamp:3; }
.flow-line__ask { color:var(--relay-warning-ink); font-weight:500; }
.flow-line__result { max-width:200px; text-align:right; }
.flow-line__arrow { color:var(--relay-ink-soft); }
@media (max-width:820px) {
  .flow-line { grid-template-columns:minmax(0,1fr) auto 18px; gap:6px 10px; padding:14px 0; }
  .flow-line__words { grid-column:1 / -1; grid-row:2; }
  .flow-line__key { min-height:26px; }
}
</style>
