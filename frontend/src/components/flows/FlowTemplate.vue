<script setup>
// One approved template a step sends, and values that differ from the campaign message.
import { computed } from 'vue'
import { FormControl } from '@relay/ui'
import RelaySelect from '../RelaySelect.vue'
import { templateBody } from '../../services/templateList.js'
import { placeholders } from '../../services/campaignProgress.js'
import { templateKey } from '../../services/flowWaiting.js'

const template = defineModel({ type: Object, required: true })
const props = defineProps({ templates: Array, disabled: Boolean, label: { type: String, default: 'Approved template' } })
const key = computed(() => templateKey(template.value))
const found = computed(() => props.templates.find(row => templateKey(row) === key.value))
const options = computed(() => [...props.templates.map(row => ({ value: templateKey(row), label: `${row.name} (${row.language})` })),
  ...(key.value && !found.value ? [{ value: key.value, label: `${template.value.name} (not approved yet)` }] : [])])
const values = computed(() => found.value ? placeholders(templateBody(found.value)) : [])
function choose(value) {
  const [name, language] = value.split('|')
  template.value = { name, language, values: {} }
}
const setValue = (name, value) => { template.value = { ...template.value, values: { ...template.value.values, ['body:' + name]: value } } }
</script>

<template>
  <div class="flow-template">
    <RelaySelect :model-value="key" :label="label" :options="options" :disabled="disabled" @update:model-value="choose" />
    <p v-if="found" class="flow-template-text">{{ templateBody(found) }}</p>
    <details v-if="values.length">
      <summary>Values: same as in the campaign message</summary>
      <div class="flow-template-values"><FormControl v-for="name in values" :key="name" :model-value="template.values?.['body:' + name] || ''" :label="`Value ${name}`"
        placeholder="Same as the campaign" :disabled="disabled" @update:model-value="setValue(name, $event)" /></div>
    </details>
  </div>
</template>

<style scoped>
.flow-template { display: grid; gap: 8px; min-width: 0; flex: 1 1 220px; }
.flow-template-text { font-size: 13px; white-space: pre-wrap; overflow-wrap: anywhere; padding: 8px 10px; border-radius: 8px; background: var(--surface-gray-1); color: var(--ink-gray-7); }
.flow-template summary { font-size: 12px; color: var(--ink-gray-6); cursor: pointer; min-height: 24px; }
.flow-template-values { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 160px), 1fr)); gap: 8px; margin-top: 6px; }
</style>
