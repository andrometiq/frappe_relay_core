<script setup>
// The reply to an answer that does not fit, and after how many of them we stop.
import { FormControl } from '@relay/ui'
import FlowTarget from './FlowTarget.vue'
import { DEFAULT_WRONG } from '../../services/flowWaiting.js'

defineProps({ step: { type: Object, required: true }, nodes: { type: Array, required: true }, more: Boolean, disabled: Boolean })
</script>

<template>
  <div class="work-fields">
    <FormControl v-model="step.error_text" type="textarea" rows="1" class="work-field" :label="step.kind === 'template' ? 'We say' : 'To an answer that does not fit we say'" :placeholder="DEFAULT_WRONG" maxlength="1000" :disabled="disabled" />
    <p v-if="!step.wrong" class="work-quiet">We keep waiting for an answer that fits.</p>
    <template v-if="more || step.wrong">
      <FormControl type="checkbox" label="Stop after some wrong answers" :model-value="Boolean(step.wrong)" :disabled="disabled" @update:model-value="on => { if (on) step.wrong = { limit: 3, outcome: 'Unclear answer' }; else delete step.wrong }" />
      <template v-if="step.wrong"><div class="work-pair"><FormControl v-model="step.wrong.limit" type="number" min="1" max="20" class="work-field" label="Wrong answers" :disabled="disabled" /><FormControl v-if="!step.wrong.next" v-model="step.wrong.outcome" class="work-field" label="In the report this is" maxlength="80" :disabled="disabled" /></div>
        <FlowTarget :target="step.wrong" :nodes="nodes" :step="step" :disabled="disabled" /></template>
    </template>
  </div>
</template>
