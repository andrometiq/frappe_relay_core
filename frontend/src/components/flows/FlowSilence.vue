<script setup>
// What happens while nobody answers one question: the reminders and the end of the waiting.
import { computed } from 'vue'
import { Button, FormControl } from '@relay/ui'
import FlowTarget from './FlowTarget.vue'
import FlowTemplate from './FlowTemplate.vue'
import { MAX_REMINDERS, UNITS, newReminder } from '../../services/flowWaiting.js'
import { targetResult } from '../../services/flowLines.js'

const props = defineProps({ step: { type: Object, required: true }, nodes: { type: Array, required: true }, templates: Array, campaign: Boolean, more: Boolean, disabled: Boolean })
const reminders = computed(() => props.step.reminders || []), first = computed(() => props.step.kind === 'template')
const units = row => UNITS.map(unit => ({ ...unit, label: Number(row.after) === 1 ? unit.label.slice(0, -1) : unit.label }))
const word = index => index ? 'After another' : 'After'
const add = () => { props.step.reminders = [...reminders.value, newReminder(props.step, props.campaign)] }
function write(row, template) { if (template) { delete row.text; row.template = template } else { delete row.template; row.text = '' } }
defineExpose({ add, full: computed(() => reminders.value.length >= MAX_REMINDERS) })
</script>

<template>
  <div class="flow-silence">
    <template v-for="(row, index) in reminders" :key="index">
      <div class="flow-after"><span>{{ word(index) }}</span>
        <FormControl v-model="row.after" type="number" min="1" class="work-field flow-after__number" :aria-label="`Waiting time before reminder ${index + 1}`" :disabled="disabled" />
        <FormControl v-model="row.unit" type="select" class="work-field flow-after__unit" :aria-label="`Unit of reminder ${index + 1}`" :options="units(row)" :disabled="disabled" />
        <span class="flow-after__then">{{ campaign ? 'send' : 'ask again' }}</span>
        <FlowTemplate v-if="campaign" :model-value="row.template" class="flow-after__what" :templates="templates" :buttons="first ? step.choices.map(item => item.label) : undefined" :text="first ? 'A text, only if they wrote today' : 'A text'" :aria-label="`Reminder ${index + 1}`" :disabled="disabled" @update:model-value="write(row, $event)" />
        <FormControl v-else v-model="row.text" type="textarea" rows="1" class="work-field flow-after__what" maxlength="1000" :aria-label="`Reminder ${index + 1}`" :disabled="disabled" />
        <Button icon="trash" variant="ghost" class="flow-after__remove hit-zone" :aria-label="`Remove reminder ${index + 1}`" title="Remove" :disabled="disabled" @click="step.reminders.splice(index, 1)" /></div>
      <FormControl v-if="campaign && !row.template" v-model="row.text" type="textarea" rows="1" class="work-field" :label="`Reminder ${index + 1} says`" maxlength="1000" :disabled="disabled" />
      <FlowTemplate v-if="more && row.template" v-model="row.template" part="values" :templates="templates" :disabled="disabled" />
    </template>
    <div v-if="step.timeout" class="flow-after"><span>{{ word(reminders.length) }}</span>
      <FormControl v-model="step.timeout.after" type="number" min="1" class="work-field flow-after__number" aria-label="Waiting time before we stop" :disabled="disabled" />
      <FormControl v-model="step.timeout.unit" type="select" class="work-field flow-after__unit" aria-label="Unit before we stop" :options="units(step.timeout)" :disabled="disabled" />
      <span class="flow-after__then">finish as</span>
      <span v-if="step.timeout.next" class="flow-after__what work-quiet">{{ targetResult(step.timeout, nodes) || 'the next step' }}</span>
      <FormControl v-else v-model="step.timeout.outcome" class="work-field flow-after__what" aria-label="In the report this is" maxlength="80" :disabled="disabled" />
      <Button v-if="!campaign" icon="trash" variant="ghost" class="flow-after__remove hit-zone" aria-label="Wait without an end" title="Remove" :disabled="disabled" @click="delete step.timeout" /></div>
    <FlowTarget v-if="more && step.timeout" :target="step.timeout" :nodes="nodes" :step="step" :disabled="disabled" />
    <button v-if="!step.timeout" type="button" class="work-link hit-zone" :disabled="disabled" @click="step.timeout = { after: 1, unit: 'hours', outcome: 'No answer' }">Stop waiting after some time</button>
  </div>
</template>

<style scoped>
.flow-silence { display:grid; gap:12px; }
.flow-after { display:grid; grid-template-columns:104px 72px 112px 62px minmax(0,1fr) 28px; gap:8px; align-items:center; font-size:15px; line-height:22px; }
.flow-after__then { text-align:right; }
.flow-after__remove { width:28px; height:28px; min-height:28px; color:var(--relay-ink-3); }
@media (max-width:820px) {
  .flow-after { grid-template-columns:auto 64px minmax(96px,1fr) 32px; padding-bottom:12px; border-bottom:1px solid var(--relay-stroke); }
  .flow-after > :first-child { min-width:48px; max-width:64px; }
  .flow-after__remove { grid-column:4; grid-row:1; }
  .flow-after__then { text-align:left; }
  .flow-after__what { grid-column:2 / -1; }
}
</style>
