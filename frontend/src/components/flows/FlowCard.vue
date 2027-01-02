<script setup>
// One answer, opened: what we say or ask, one field each, and everything rare behind "More".
import { computed, ref } from 'vue'
import { FeatherIcon, FormControl } from '@relay/ui'
import FlowSilence from './FlowSilence.vue'
import FlowStep from './FlowStep.vue'
import FlowStepMore from './FlowStepMore.vue'
import FlowWrong from './FlowWrong.vue'
import { STOP, lead, sharedBy, startOptions, waitSummary } from '../../services/flowLines.js'

const props = defineProps({ flow: { type: Object, required: true }, line: { type: Object, required: true }, problems: { type: Array, default: () => [] }, catalog: Array, ai: Boolean, disabled: Boolean })
const emit = defineEmits(['close'])
const more = ref(false), silence = ref(null)
const nodes = computed(() => props.flow.nodes), first = computed(() => nodes.value[0])
const asked = computed(() => props.line.steps.find(step => step.kind === 'input'))
const variables = computed(() => [...new Set(nodes.value.filter(step => ['input', 'action', 'template'].includes(step.kind) && step.variable).map(step => step.variable).concat('last_input'))])
const choosing = computed(() => props.line.kind === 'button' && (!props.line.row.next || props.line.row.next === STOP || more.value))
function removed() { if (!props.flow.lines.some(line => line.key === props.line.key)) emit('close') }
</script>

<template>
  <section class="work-card work-open flow-card" :aria-label="line.label" @keydown.esc="event => { if (!event.defaultPrevented) { event.stopPropagation(); emit('close') } }">
    <button type="button" class="flow-card__head" aria-expanded="true" :aria-label="'Close ' + line.label" @click="emit('close')"><span v-if="line.kind === 'button'" class="work-answer">{{ line.label }}</span><strong v-else>{{ line.label }}</strong><FeatherIcon name="chevron-down" :size="18" /></button>
    <p v-for="text in problems" :key="text" class="work-problem" role="alert">{{ text }}</p>
    <FormControl v-if="choosing" type="select" class="work-field" label="What happens" placeholder="Choose what happens" :model-value="line.row.next" :options="startOptions(nodes)" :disabled="disabled" @update:model-value="lead(nodes, line.row, $event)" />
    <FlowSilence v-if="line.kind === 'silence'" ref="silence" :step="first" :nodes="nodes" :templates="flow.templates" campaign :more="more" :disabled="disabled" />
    <FlowWrong v-if="line.kind === 'other'" :step="first" :nodes="nodes" :more="more" :disabled="disabled" />
    <FlowStep v-for="(step, index) in line.steps" :key="step.id" :step="step" :nodes="nodes" :first="!index && line.kind !== 'silence' && line.kind !== 'other'" :templates="flow.templates" :catalog="catalog" :variables="variables" :shared="sharedBy(step, line, flow.lines)" :ai="ai" :disabled="disabled" />
    <template v-if="more"><FlowStepMore v-for="step in line.steps" :key="step.id" :step="step" :steps="line.steps" :nodes="nodes" :templates="flow.templates" :campaign="flow.campaign" :disabled="disabled" @removed="removed" /></template>
    <div v-if="line.row?.next !== STOP && (line.row?.next || line.kind !== 'button')" class="flow-card__foot">
      <button v-if="line.kind === 'silence'" type="button" class="work-link hit-zone" :disabled="disabled || silence?.full" @click="silence.add()"><FeatherIcon name="plus" :size="16" />Add a reminder</button>
      <span v-else-if="asked"><FeatherIcon name="clock" :size="16" />{{ waitSummary(asked, nodes) }}</span>
      <button type="button" class="flow-card__more hit-zone" :class="{ 'is-open': more }" :aria-expanded="more" @click="more = !more"><FeatherIcon name="chevron-down" :size="16" />{{ more ? 'Less' : 'More' }}</button>
    </div>
  </section>
</template>

<style scoped>
.flow-card { display:flex; flex-direction:column; gap:18px; margin:var(--flow-card,14px) 0; }
.flow-card__head { display:flex; align-items:center; justify-content:space-between; gap:12px; min-height:30px; border-radius:8px; text-align:left; }
.flow-card__head strong { font-size:16px; font-weight:600; }
.flow-card__head > :deep(svg) { flex:none; transform:rotate(180deg); }
.flow-card__head:focus-visible, .flow-card__more:focus-visible { outline:2px solid var(--relay-accent); outline-offset:4px; }
.flow-card__foot { display:flex; align-items:center; gap:16px; padding-top:14px; border-top:1px solid var(--relay-stroke); color:var(--relay-ink-3); font-size:14px; font-weight:500; line-height:20px; }
.flow-card__foot > span { display:flex; gap:6px; min-width:0; }
.flow-card__foot > span :deep(svg) { flex:none; margin-top:2px; }
.flow-card__foot .work-link { font-size:14px; }
.flow-card__more { display:inline-flex; flex:none; align-items:center; gap:6px; margin-left:auto; border-radius:4px; }
.flow-card__more:hover { color:var(--relay-ink); }
.flow-card__more.is-open :deep(svg) { transform:rotate(180deg); }
@media (max-width:768px) { .flow-card { padding:16px 14px; } }
</style>
