<script setup>
// The lines of a flow: one per answer, one open at a time. A campaign and the flow page edit with the same lines.
import { computed, nextTick, ref } from 'vue'
import { Button, Dialog, FeatherIcon, FormControl } from '@relay/ui'
import FlowCard from './FlowCard.vue'
import FlowLine from './FlowLine.vue'
import { STEP_KINDS, newStep } from '../../services/flowEditor.js'
import { STOP, addToLine, newQuestion } from '../../services/flowLines.js'

const props = defineProps({ flow: { type: Object, required: true }, catalog: Array, ai: Boolean, disabled: Boolean, readOnly: Boolean, compact: Boolean })
const root = ref(null), adding = ref(false), kind = ref('reply'), place = ref('')
const colors = computed(() => props.flow.draft?.settings?.colors)
// AI steps stay out of a campaign, and there the last message of a line ends it.
const kinds = computed(() => STEP_KINDS.filter(row => row.value === 'ai_skill' ? props.ai && !props.flow.campaign : row.value !== 'end' || !props.flow.campaign))
const places = computed(() => props.flow.lines.filter(line => line.kind === 'step' || line.kind === 'button' && line.row.next !== STOP || line.steps.length || line.kind === 'silence').map(line => ({ value: line.key, label: line.label })))
function start() { place.value = places.value.find(row => row.value === props.flow.opened)?.value || places.value[0]?.value || ''; adding.value = true }
async function add() {
  const nodes = props.flow.nodes, line = props.flow.campaign ? props.flow.lines.find(row => row.key === place.value) : null
  const step = addToLine(nodes, line, kind.value === 'input' ? newQuestion(nodes) : newStep(kind.value, nodes))
  adding.value = false
  await nextTick()
  props.flow.opened = line?.key || 'step:' + step.id
  await nextTick()
  const fields = root.value?.querySelectorAll('.flow-card .flow-step')
  const card = fields?.[line ? props.flow.lines.find(row => row.key === line.key)?.steps.findIndex(row => row.id === step.id) : 0]
  card?.scrollIntoView({ block: 'center' }); card?.querySelector('input, textarea, [role=combobox]')?.focus({ preventScroll: true })
}
async function toggle(key) {
  const before = props.flow.opened
  props.flow.opened = key
  await nextTick()
  const lines = [...root.value.querySelectorAll('.flow-line, .flow-card__head')]
  lines[props.flow.lines.findIndex(line => line.key === (key || before))]?.focus({ preventScroll: Boolean(key) })
}
</script>

<template>
  <div ref="root" class="flow-editor" :class="{ 'is-compact': compact }">
    <ul><li v-for="line in flow.lines" :key="line.key">
      <FlowCard v-if="flow.opened === line.key && !readOnly" :flow="flow" :line="line" :problems="flow.problemsOf(line.key)" :catalog="catalog" :ai="ai" :disabled="disabled" @close="toggle('')" />
      <FlowLine v-else :line="line" :nodes="flow.nodes" :colors="colors" :problems="flow.problemsOf(line.key)" :read-only="readOnly" @open="toggle(line.key)" />
    </li></ul>
    <div v-if="!readOnly" class="flow-editor__foot"><button type="button" class="work-link hit-zone" :disabled="disabled || flow.nodes.length >= 30" @click="start"><FeatherIcon name="plus" :size="16" />Add a step</button><slot /></div>
    <Dialog v-model="adding" :options="{ title: 'Add a step', size: 'sm' }">
      <div class="work-fields"><FormControl v-model="kind" type="select" class="work-field" label="What happens" :options="kinds" /><FormControl v-if="flow.campaign" v-model="place" type="select" class="work-field" label="After the answer" :options="places" /></div>
      <template #actions><Button label="Not now" variant="outline" @click="adding = false" /><Button label="Add" variant="solid" @click="add" /></template>
    </Dialog>
  </div>
</template>

<style scoped>
.flow-editor { min-width:0; }
.flow-editor__foot { display:flex; flex-wrap:wrap; align-items:center; gap:10px 16px; margin-top:18px; }
.is-compact { --flow-key:104px; --flow-space:13px; --flow-font:15px; --flow-height:22px; --flow-card:10px; margin-top:-6px; }
.is-compact li:last-child > .flow-line { border-bottom:0; }
.is-compact .flow-editor__foot { margin-top:16px; }
.is-compact li:last-child > .flow-line:only-child { padding-bottom:0; }
</style>
