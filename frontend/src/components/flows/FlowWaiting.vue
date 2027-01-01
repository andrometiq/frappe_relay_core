<script setup>
// What a waiting step does while nobody answers, and with a wrong answer. Everything here belongs to this one step.
import { computed } from 'vue'
import { Button, FormControl } from '@relay/ui'
import FlowTarget from './FlowTarget.vue'
import FlowTemplate from './FlowTemplate.vue'
import { DEFAULT_WRONG, MAX_REMINDERS, UNITS, newReminder, sinceStart } from '../../services/flowWaiting.js'

const props = defineProps({ step: Object, steps: Array, templates: Array, campaign: Boolean, disabled: Boolean })
const reminders = computed(() => props.step.reminders || [])
const buttons = computed(() => props.step.kind === 'template' || props.step.input_type === 'choice')
const from = computed(() => props.step.kind === 'template' ? 'after sending' : 'after the question')
const addReminder = () => { props.step.reminders = [...reminders.value, newReminder(props.step, props.campaign)] }
function kind(row, value) {
  if (value === 'template') { delete row.text; row.template = { name: '', language: '', values: {} } } else { delete row.template; row.text = '' }
}
const toggle = (key, value) => { if (props.step[key]) delete props.step[key]; else props.step[key] = value }
</script>

<template>
  <section class="flow-waiting" aria-label="While waiting for the answer">
    <h4>If there is no answer</h4>
    <ol class="flow-waiting-line">
      <li v-for="(row, index) in reminders" :key="index">
        <div class="flow-delay"><span>{{ index ? 'After another' : 'After' }}</span><FormControl v-model="row.after" type="number" min="1" :aria-label="`Reminder ${index + 1} waiting time`" :disabled="disabled" />
          <FormControl v-model="row.unit" type="select" :aria-label="`Reminder ${index + 1} unit`" :options="UNITS" :disabled="disabled" /><span>send reminder {{ index + 1 }}<small v-if="index"> ({{ sinceStart(step, index) }} {{ from }})</small></span>
          <Button icon="trash" variant="ghost" :aria-label="`Remove reminder ${index + 1}`" :disabled="disabled" @click="step.reminders.splice(index, 1)" /></div>
        <FormControl type="select" v-if="campaign" class="flow-reminder-kind" :model-value="row.template ? 'template' : 'text'" :label="`Reminder ${index + 1} is`" :disabled="disabled"
          :options="[{ value: 'template', label: 'An approved template (always arrives)' }, { value: 'text', label: 'A text (only to people who wrote in the last 24 hours)' }]" @update:model-value="kind(row, $event)" />
        <FlowTemplate v-if="row.template" v-model="row.template" :templates="templates" :disabled="disabled" />
        <FormControl v-else v-model="row.text" type="textarea" rows="2" label="Reminder text" maxlength="1000" :disabled="disabled" />
      </li>
      <li v-if="step.timeout" class="flow-limit">
        <div class="flow-delay"><span>{{ reminders.length ? 'After another' : 'After' }}</span><FormControl v-model="step.timeout.after" type="number" min="1" aria-label="Time limit" :disabled="disabled" />
          <FormControl v-model="step.timeout.unit" type="select" aria-label="Time limit unit" :options="UNITS" :disabled="disabled" /><span>stop waiting<small v-if="reminders.length"> ({{ sinceStart(step, reminders.length) }} {{ from }})</small></span>
          <Button v-if="!campaign" icon="trash" variant="ghost" aria-label="Remove time limit" :disabled="disabled" @click="toggle('timeout')" /></div>
        <FlowTarget v-model="step.timeout" label="Then" :steps="steps" :disabled="disabled" />
      </li>
    </ol>
    <div class="flow-waiting-add">
      <Button label="Add reminder" icon-left="plus" size="sm" :disabled="disabled || reminders.length >= MAX_REMINDERS" @click="addReminder" />
      <Button v-if="!step.timeout" label="Add time limit" icon-left="clock" size="sm" :disabled="disabled" @click="toggle('timeout', { after: 1, unit: 'hours', outcome: 'No answer' })" />
    </div>
    <h4>If the answer does not fit</h4>
    <FormControl v-model="step.error_text" type="textarea" rows="2" :label="buttons ? 'Reply to anything that is not one of the options' : 'Reply to a wrong answer (optional)'"
      :placeholder="buttons ? DEFAULT_WRONG : ''" maxlength="1000" :disabled="disabled" />
    <p class="flow-waiting-hint">The flow keeps waiting. Nothing else answers the person meanwhile.</p>
    <div v-if="step.wrong" class="flow-limit">
      <div class="flow-delay"><span>After</span><FormControl v-model="step.wrong.limit" type="number" min="1" max="20" aria-label="Wrong answers allowed" :disabled="disabled" /><span>wrong answers stop asking</span>
        <Button icon="trash" variant="ghost" aria-label="Remove limit of wrong answers" :disabled="disabled" @click="toggle('wrong')" /></div>
      <FlowTarget v-model="step.wrong" label="Then" :steps="steps" :disabled="disabled" />
    </div>
    <div v-else class="flow-waiting-add"><Button label="Limit wrong answers" icon-left="plus" size="sm" :disabled="disabled" @click="toggle('wrong', { limit: 3, outcome: 'Unclear answer' })" /></div>
  </section>
</template>

<style scoped>
.flow-waiting { display: grid; gap: 10px; padding: 12px; border-radius: 8px; background: var(--surface-gray-1); min-width: 0; }
.flow-waiting h4 { font-size: 13px; font-weight: 600; color: var(--ink-gray-8); }
.flow-waiting-line { display: grid; gap: 12px; margin: 0; padding: 0; list-style: none; }
.flow-waiting-line > li, .flow-limit { display: grid; gap: 8px; padding-left: 12px; border-left: 2px solid var(--outline-gray-3); min-width: 0; }
.flow-delay { position: relative; padding-right: 48px; min-height: 32px; display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 13px; color: var(--ink-gray-8); }
.flow-delay > :nth-child(2) { width: 76px; }
.flow-delay > .relay-field:nth-child(3) { width: 120px; }
.flow-delay small { font-size: 12px; color: var(--ink-gray-6); }
.flow-delay > :deep(button) { position: absolute; top: 0; right: 0; }
.flow-waiting-add { display: flex; flex-wrap: wrap; gap: 8px; }
.flow-waiting-hint { font-size: 12px; color: var(--ink-gray-6); }
</style>
