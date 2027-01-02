<script setup>
// One approved message a step sends, and the values in it that differ from the message of the campaign.
import { computed } from 'vue'
import { FormControl } from '@relay/ui'
import { templateBody } from '../../services/templateList.js'
import { placeholders, quickReplies } from '../../services/campaignProgress.js'
import { templateOptions } from '../../services/campaignPage.js'
import { plainTitle } from '../../services/flowLines.js'
import { templateKey } from '../../services/flowWaiting.js'

const template = defineModel({ type: Object, default: null })
// `buttons`: the message must not have others. `text`: the label of the choice to write a text instead.
const props = defineProps({ templates: { type: Array, default: () => [] }, buttons: Array, text: String, part: { type: String, default: 'choice' }, label: String, disabled: Boolean })
const key = computed(() => templateKey(template.value))
const found = computed(() => props.templates.find(row => templateKey(row) === key.value))
const fits = row => !props.buttons || quickReplies(row).every(label => props.buttons.includes(label))
const options = computed(() => [...templateOptions(props.templates.filter(row => fits(row) || templateKey(row) === key.value)),
  ...(key.value && !found.value ? [{ value: key.value, label: plainTitle(template.value.name) + (props.templates.length ? ' (not approved)' : '') }] : []), ...(props.text ? [{ value: 'text', label: props.text }] : [])])
const values = computed(() => found.value ? placeholders(templateBody(found.value)) : [])
function choose(value) {
  const [name, language] = value.split('|')
  template.value = value === 'text' ? null : { name, language, values: {} }
}
const setValue = (name, value) => { template.value = { ...template.value, values: { ...template.value.values, ['body:' + name]: value } } }
</script>

<template>
  <FormControl v-if="part === 'choice'" type="select" class="work-field" :model-value="template ? key : text ? 'text' : ''" :label="label" placeholder="Choose a message" :options="options" :disabled="disabled" v-bind="$attrs" @update:model-value="choose" />
  <div v-else-if="values.length" class="work-fields">
    <p class="work-quiet">“{{ templateBody(found) }}”</p>
    <div class="work-pair"><FormControl v-for="name in values" :key="name" class="work-field" :model-value="template.values?.['body:' + name] || ''" :label="`Value ${name} of this message`" placeholder="Same as in the first message" :disabled="disabled" @update:model-value="setValue(name, $event)" /></div>
  </div>
</template>
