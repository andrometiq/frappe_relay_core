<script setup>
// The first step of a campaign flow: the buttons of the campaign template and the step each one leads to.
import { ref } from 'vue'
import { Button, FormControl } from '@relay/ui'
import RelaySelect from '../RelaySelect.vue'
import { quickReplies } from '../../services/campaignProgress.js'
import { templateKey } from '../../services/flowWaiting.js'

const props = defineProps({ step: Object, steps: Array, templates: Array, disabled: Boolean })
const source = ref('')
function fill(key) {
  const row = props.templates.find(item => templateKey(item) === key), known = Object.fromEntries(props.step.choices.map(item => [item.label, item.next]))
  if (row) props.step.choices = quickReplies(row).map(label => ({ label, next: known[label] || '' }))
}
</script>

<template>
  <div class="flow-buttons">
    <p class="flow-buttons-hint">The campaign sends the template. This step waits until the person taps one of its buttons. The campaign can use a template with other button texts; you then match them there.</p>
    <RelaySelect v-if="templates.some(row => quickReplies(row).length)" v-model="source" label="Take the buttons from a template (optional)" :disabled="disabled"
      :options="templates.filter(row => quickReplies(row).length).map(row => ({ value: templateKey(row), label: `${row.name} (${quickReplies(row).join(', ')})` }))" @update:model-value="fill" />
    <div v-for="(row, index) in step.choices" :key="index" class="flow-button">
      <FormControl v-model="row.label" :label="`Button ${index + 1}`" maxlength="80" :disabled="disabled" />
      <RelaySelect v-model="row.next" label="Leads to" :options="steps" :disabled="disabled" />
      <Button icon="trash" variant="ghost" :aria-label="`Remove button ${index + 1}`" :disabled="disabled || step.choices.length === 1" @click="step.choices.splice(index, 1)" />
    </div>
    <div><Button label="Add button" icon-left="plus" size="sm" :disabled="disabled || step.choices.length >= 10" @click="step.choices.push({ label: '', next: '' })" /></div>
  </div>
</template>

<style scoped>
.flow-buttons { display: grid; gap: 10px; min-width: 0; }
.flow-buttons-hint { font-size: 13px; color: var(--ink-gray-6); }
.flow-button { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.4fr) auto; gap: 8px; align-items: end; }
@media (max-width: 480px) { .flow-button { grid-template-columns: minmax(0, 1fr) auto; } .flow-button > :nth-child(2) { grid-column: 1 / -1; grid-row: 2; } }
</style>
