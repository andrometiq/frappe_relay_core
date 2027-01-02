<script setup>
// The rare settings of one step.
import { computed } from 'vue'
import { Button, FormControl } from '@relay/ui'
import FlowSilence from './FlowSilence.vue'
import FlowTemplate from './FlowTemplate.vue'
import FlowWrong from './FlowWrong.vue'
import { CONTENT_TYPES, INPUT_TYPES, choicesText, parseChoices, renameStep } from '../../services/flowEditor.js'
import { canMove, isLast, moveInLine, stepChoices, stepWord, takeOut } from '../../services/flowLines.js'

const props = defineProps({ step: { type: Object, required: true }, steps: { type: Array, required: true }, nodes: { type: Array, required: true }, templates: Array, campaign: Boolean, disabled: Boolean })
const emit = defineEmits(['removed'])
const waiting = computed(() => props.step.kind === 'input')
const followed = computed(() => !isLast(props.step) && props.step.kind !== 'condition')
const moves = computed(() => props.campaign ? props.steps : props.nodes)
function toggle(type) {
  const accept = new Set(props.step.accept || CONTENT_TYPES)
  accept.has(type) ? accept.delete(type) : accept.add(type)
  props.step.accept = CONTENT_TYPES.filter(item => accept.has(item))
}
function sendAs(template) { if (template) { props.step.text = ''; props.step.template = { name: '', language: '', values: {} } } else delete props.step.template }
function remove() { takeOut(props.nodes, props.step); emit('removed') }
</script>

<template>
  <section class="flow-more work-fields work-small" :aria-label="'More: ' + stepWord(step)">
    <h4>{{ stepWord(step) }}<template v-if="step.text">: {{ step.text }}</template></h4>
    <template v-if="waiting">
      <FormControl v-model="step.input_type" type="select" class="work-field" label="How the customer answers" :options="INPUT_TYPES" :disabled="disabled" />
      <FormControl v-if="['choice', 'multi_choice'].includes(step.input_type)" :model-value="choicesText(step.choices)" type="textarea" class="work-field" label="The choices, one per line. “Label = value” saves another word." :disabled="disabled" @change="step.choices = parseChoices($event.target.value).map(row => row.label === row.value ? row.label : row)" />
      <FormControl v-if="['choice', 'multi_choice'].includes(step.input_type)" v-model="step.button" class="work-field" label="The button that opens a long list" placeholder="Choose" maxlength="20" :disabled="disabled" />
      <div v-if="step.input_type === 'text'" class="work-pair"><FormControl v-model="step.min_length" type="number" min="1" class="work-field" label="Shortest answer" :disabled="disabled" /><FormControl v-model="step.max_length" type="number" min="1" max="4096" class="work-field" label="Longest answer" :disabled="disabled" /></div>
      <template v-if="step.input_type === 'number'"><div class="work-pair"><FormControl v-model="step.minimum" type="number" class="work-field" label="Smallest number" :disabled="disabled" /><FormControl v-model="step.maximum" type="number" class="work-field" label="Largest number" :disabled="disabled" /></div><FormControl v-model="step.integer_only" type="checkbox" label="Whole numbers only" :disabled="disabled" /></template>
      <div v-if="step.input_type === 'content'" class="work-answers" role="group" aria-label="What the customer may send"><button v-for="type in CONTENT_TYPES" :key="type" type="button" class="automation-chip" :aria-pressed="(step.accept || CONTENT_TYPES).includes(type)" :disabled="disabled" @click="toggle(type)">{{ type }}</button></div>
      <FormControl v-model="step.optional" type="checkbox" label="The customer may write “skip”" :disabled="disabled" />
      <div class="flow-more__waits"><span class="work-label">If nobody answers</span><FlowSilence ref="silence" :step="step" :nodes="nodes" :templates="templates" :campaign="campaign" more :disabled="disabled" />
        <button type="button" class="work-link hit-zone" :disabled="disabled || $refs.silence?.full" @click="$refs.silence.add()">Add a reminder</button></div>
      <FlowWrong :step="step" :nodes="nodes" more :disabled="disabled" />
    </template>
    <FormControl v-if="campaign && step.kind === 'reply'" type="checkbox" label="Send an approved message, which also arrives after 24 hours" :model-value="Boolean(step.template)" :disabled="disabled" @update:model-value="sendAs" />
    <FlowTemplate v-if="step.template?.name" v-model="step.template" part="values" :templates="templates" :disabled="disabled" />
    <template v-if="step.kind === 'action'"><FormControl v-model="step._arguments" type="textarea" class="work-field flow-more__code" label="Values of the action (JSON; {&quot;var&quot;: &quot;answer&quot;} uses an answer)" :disabled="disabled" /><FormControl v-model="step.variable" class="work-field" label="Save its result as" :disabled="disabled" /></template>
    <FormControl v-if="step.kind === 'ai_skill'" v-model="step.on_reply" type="select" class="work-field" label="After the AI has answered" :options="[{ value: 'Continue', label: 'Go on' }, { value: 'Stop', label: 'End the flow' }]" :disabled="disabled" />
    <FormControl v-if="step.kind === 'topic'" v-model="step.category" class="work-field" label="Category of the topic" :disabled="disabled" />
    <FormControl v-if="followed" v-model="step.next" type="select" class="work-field" label="After this" :options="[{ value: '', label: 'The next step in the list' }, ...stepChoices(nodes).filter(row => row.value !== step.id)]" :disabled="disabled" />
    <div class="work-pair"><FormControl :model-value="step.id" class="work-field" label="Name of this step" :disabled="disabled" @change="$event.target.value.trim() && renameStep(nodes, step, $event.target.value.trim())" />
      <FormControl v-if="waiting" v-model="step.variable" class="work-field" label="Save the answer as" :disabled="disabled" /><FormControl v-model="step.max_visits" type="number" min="1" max="100" class="work-field" label="At most this often" placeholder="20" :disabled="disabled" /></div>
    <p class="work-quiet">A text can use <code v-pre>{{answer}}</code><template v-if="campaign">, or <code v-pre>{{row.body_1}}</code> for value 1 of the message</template>.</p>
    <div class="flow-more__actions"><Button label="Earlier" icon-left="arrow-up" variant="outline" :disabled="disabled || !canMove(moves, step, -1)" @click="moveInLine(nodes, moves, step, -1)" /><Button label="Later" icon-left="arrow-down" variant="outline" :disabled="disabled || !canMove(moves, step, 1)" @click="moveInLine(nodes, moves, step, 1)" />
      <Button label="Remove this step" icon-left="trash" variant="ghost" :disabled="disabled || nodes.length < 2 || campaign && steps.length < 2" @click="remove" /></div>
  </section>
</template>

<style scoped>
.flow-more { gap:14px; padding-top:16px; border-top:1px solid var(--relay-stroke); }
h4 { overflow:hidden; font-size:14px; font-weight:600; text-overflow:ellipsis; white-space:nowrap; }
.flow-more__waits { display:grid; gap:10px; justify-items:start; }
.flow-more__waits > .flow-silence { width:100%; }
.flow-more__actions { display:flex; flex-wrap:wrap; gap:8px; }
.flow-more__code :deep(textarea) { font:12px/18px ui-monospace,monospace; }
</style>
