<script setup>
// The fields of one step, in the words of the person who writes it. Everything rare is in FlowStepMore.
import { computed, nextTick, ref } from 'vue'
import { FeatherIcon, FormControl } from '@relay/ui'
import RemoteLinkField from '../fields/RemoteLinkField.vue'
import FlowTemplate from './FlowTemplate.vue'
import { OPERATORS } from '../../services/flowEditor.js'
import { isReason, stepChoices } from '../../services/flowLines.js'
import { duration } from '../../services/flowWaiting.js'

const props = defineProps({ step: { type: Object, required: true }, nodes: { type: Array, required: true }, first: Boolean, templates: Array, catalog: { type: Array, default: () => [] }, variables: { type: Array, default: () => [] }, shared: { type: Array, default: () => [] }, ai: Boolean, disabled: Boolean })
const say = computed(() => props.step.kind === 'input' ? props.first ? 'We ask' : 'Then we ask' : props.first ? 'We say' : 'Then we say')
const choices = computed(() => ['choice', 'multi_choice'].includes(props.step.input_type) ? props.step.choices || [] : null)
const label = row => typeof row === 'string' ? row : row.label
const adding = ref(false), word = ref(''), input = ref(null)
async function start() { adding.value = true; await nextTick(); input.value?.focus() }
function add(stay) {
  const text = word.value.trim()
  word.value = ''
  if (text && !choices.value.some(row => label(row).toLowerCase() === text.toLowerCase())) props.step.choices = [...choices.value, text]
  if (!stay || !text) adding.value = false
}
const types = { text: 'The customer writes a text.', number: 'The customer writes a number.', email: 'The customer writes an email address.', date: 'The customer writes a date.', content: 'The customer sends a message or a file.' }
const targets = computed(() => stepChoices(props.nodes).filter(row => row.value !== props.step.id))
const actions = computed(() => [...props.catalog.map(row => ({ value: row.key, label: row.label })), ...(props.step.action && !props.catalog.some(row => row.key === props.step.action) ? [{ value: props.step.action, label: props.step.action + ' (not there any more)' }] : [])])
const field = (kind, text) => ({ label: text, method: 'flows.service.references', kind, readOnly: props.disabled, initialOptions: props.step[kind] ? [{ value: props.step[kind], label: props.step[kind] }] : [] })
</script>

<template>
  <div class="work-fields flow-step" :data-kind="step.kind">
    <p v-if="step.kind === 'ai_skill' && !ai" class="work-quiet">AI features are turned off.</p>
    <template v-else>
      <FlowTemplate v-if="step.template" v-model="step.template" :label="say" :templates="templates" :disabled="disabled" />
      <FormControl v-else-if="['input', 'reply', 'end', 'handoff'].includes(step.kind)" v-model="step.text" type="textarea" rows="1" class="work-field" :label="say" :placeholder="['end', 'handoff'].includes(step.kind) ? 'No reply, only shown in the report' : ''" maxlength="4096" :disabled="disabled" />
      <div v-if="choices" class="flow-choices"><span class="work-label">The customer chooses {{ step.input_type === 'choice' ? 'one' : 'one or more' }}</span>
        <ul><li v-for="(row, index) in choices" :key="label(row)"><span>{{ label(row) }}</span><button type="button" class="hit-zone" :aria-label="'Remove ' + label(row)" :disabled="disabled" @click="step.choices.splice(index, 1)"><FeatherIcon name="x" :size="13" /></button></li>
          <li v-if="adding" class="is-new"><input ref="input" v-model="word" maxlength="72" :aria-label="isReason(step) ? 'New reason' : 'New answer'" @keydown.enter.prevent="add(true)" @keydown.esc.stop.prevent="word = ''; adding = false" @blur="add(false)" /></li>
          <li v-else class="is-add"><button type="button" class="work-link hit-zone" :disabled="disabled" @click="start"><FeatherIcon name="plus" :size="14" />Add</button></li></ul></div>
      <p v-else-if="step.kind === 'input'" class="work-quiet">{{ types[step.input_type] }}</p>
      <FormControl v-if="['end', 'handoff'].includes(step.kind)" v-model="step.outcome" class="work-field" label="In the report this is" :placeholder="step.kind === 'handoff' ? 'Handed over' : ''" maxlength="80" :disabled="disabled" />
      <p v-if="step.kind === 'handoff'" class="work-quiet">A colleague takes over the chat.</p>
      <FormControl v-if="step.kind === 'ticket'" v-model="step.text" type="textarea" rows="1" class="work-field" label="We make a ticket that says" :disabled="disabled" />
      <template v-if="step.kind === 'topic'"><div class="work-pair"><FormControl v-model="step.title" class="work-field" label="We save a topic named" :disabled="disabled" /><FormControl v-model="step.status" type="select" class="work-field" label="Its status" :options="['Open', 'Waiting', 'Resolved', 'Archived']" :disabled="disabled" /></div>
        <FormControl v-model="step.text" type="textarea" rows="1" class="work-field" label="The topic says" :disabled="disabled" /></template>
      <template v-if="step.kind === 'condition'">
        <div class="work-pair"><FormControl v-model="step.variable" class="work-field" label="If the answer" list="flow-variables" :disabled="disabled" /><FormControl v-model="step.operator" type="select" class="work-field" label="Check" :options="OPERATORS" :disabled="disabled" /><FormControl v-if="step.operator !== 'is_set'" v-model="step.value" class="work-field" label="This" :disabled="disabled" /></div>
        <div class="work-pair"><FormControl v-model="step.then" type="select" class="work-field" label="Then go on with" :options="targets" :disabled="disabled" /><FormControl v-model="step.otherwise" type="select" class="work-field" label="If not, go on with" :options="targets" :disabled="disabled" /></div>
        <datalist id="flow-variables"><option v-for="name in variables" :key="name" :value="name" /></datalist>
      </template>
      <div v-if="step.kind === 'action'" class="work-pair"><FormControl v-model="step.action" type="select" class="work-field" label="This business action runs" :options="actions" :disabled="disabled" /></div>
      <RemoteLinkField v-if="step.kind === 'ai_skill'" v-model="step.ai_skill" class="work-field" :field="field('ai_skill', 'AI answers with the skill')" />
      <RemoteLinkField v-if="step.kind === 'assign'" v-model="step.user" class="work-field" :field="field('user', 'The chat goes to')" />
      <div v-if="step.kind === 'wait'"><FormControl v-model="step.seconds" type="number" min="1" max="86400" class="work-field" label="We wait, in seconds" :disabled="disabled" /><p class="work-quiet">{{ duration(Number(step.seconds || 0)) }}</p></div>
    </template>
    <p v-if="shared.length" class="work-quiet">Also used by {{ shared.join(', ') }}.</p>
  </div>
</template>

<style scoped>
.flow-choices { display:grid; gap:6px; }
ul { display:flex; flex-wrap:wrap; gap:8px; }
li { display:inline-flex; align-items:center; gap:8px; max-width:100%; min-height:32px; padding:4px 12px; border-radius:16px; background:var(--relay-layer-strong); font-size:14px; line-height:20px; overflow-wrap:anywhere; }
li button { display:inline-flex; flex:none; align-items:center; gap:6px; border-radius:50%; color:var(--relay-ink-3); }
li button:focus-visible { outline:2px solid var(--relay-accent); outline-offset:2px; }
li.is-add { padding:4px 6px; background:none; }
li.is-add button { border-radius:4px; color:var(--relay-accent-text); font-size:14px; }
li.is-new { background:var(--relay-layer); box-shadow:0 0 0 2px var(--relay-accent); }
li.is-new input { width:160px; border:0; background:transparent; color:var(--relay-ink); font:inherit; outline:0; }
@media (max-width:820px) { li.is-new input { min-height:28px !important; } }
</style>
