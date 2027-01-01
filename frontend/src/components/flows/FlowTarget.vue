<script setup>
// What happens next: another step, or the end of the flow with an outcome for the report.
import { computed } from 'vue'
import { FormControl } from '@relay/ui'
import RelaySelect from '../RelaySelect.vue'

const target = defineModel({ type: Object, required: true })
const props = defineProps({ label: String, steps: Array, disabled: Boolean })
const END = '_end'
const chosen = computed(() => target.value.next === undefined ? END : target.value.next)
const options = computed(() => [{ value: END, label: 'End the flow' }, ...props.steps])
function choose(value) {
  const { next, outcome, ...rest } = target.value
  target.value = value === END ? { ...rest, outcome: outcome || '' } : { ...rest, next: value }
}
</script>

<template>
  <div class="flow-target">
    <RelaySelect :model-value="chosen" :label="label" :options="options" :disabled="disabled" @update:model-value="choose" />
    <FormControl v-if="chosen === END" :model-value="target.outcome" label="End as (shown in the report)" placeholder="No answer" maxlength="80"
      :disabled="disabled" @update:model-value="target = { ...target, outcome: $event }" />
  </div>
</template>

<style scoped>
.flow-target { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 180px), 1fr)); gap: 10px; align-items: end; flex: 1 1 260px; min-width: 0; }
</style>
