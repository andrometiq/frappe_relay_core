<script setup>
// What happens when a time or a number of wrong answers is over: finish with a word for the report, or go on with a step.
import { computed } from 'vue'
import { FormControl } from '@relay/ui'
import { addEnd, stepChoices } from '../../services/flowLines.js'

const props = defineProps({ target: { type: Object, required: true }, nodes: { type: Array, required: true }, step: { type: Object, required: true }, disabled: Boolean })
const options = computed(() => [{ value: '', label: 'Finish, without a message' }, { value: 'new', label: 'Send a last message' }, ...stepChoices(props.nodes).filter(row => row.value !== props.step.id).map(row => ({ ...row, label: 'Go on with: ' + row.label }))])
function choose(value) {
  if (value === 'new') addEnd(props.nodes, props.target, props.target.outcome || 'No answer')
  else if (value) { props.target.next = value; delete props.target.outcome }
  else { delete props.target.next; props.target.outcome = 'No answer' }
}
</script>

<template><FormControl type="select" class="work-field" :model-value="target.next || ''" label="When it is over" :options="options" :disabled="disabled" @update:model-value="choose" /></template>
