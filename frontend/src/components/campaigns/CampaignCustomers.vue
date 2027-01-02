<script setup>
// The customers of a campaign: a sheet with its columns, or a group of people that Relay knows.
import { computed, inject, ref, watch } from 'vue'
import { Button, FeatherIcon, FormControl } from '@relay/ui'
import { headerFilesNotice, missingMapping } from '../../services/campaignProgress.js'
import { fieldLabel } from '../../services/campaignPage.js'
import { channelFeature } from '../../services/enabledChannels'
import { attachmentMaxBytes, sizeLabel } from '../messages/attachmentFormats'
import CampaignGroup from './CampaignGroup.vue'

const props = defineProps({ work: { type: Object, required: true }, campaign: { type: Object, required: true }, prefill: Object })
const emit = defineEmits(['done', 'columns'])
const capabilities = inject('relayCapabilities')
const sheet = ref(null), mapping = ref(null), over = ref(false), file = ref(''), input = ref(null), group = ref(Boolean(props.prefill || props.campaign.audience))
const busy = computed(() => props.work.busy.value)
const header = computed(() => props.campaign.fields.find(field => field.key === 'header_media'))
const fields = computed(() => (sheet.value?.fields || []).map(field => ({ ...field, label: fieldLabel(field, props.campaign.template) })))
const missing = computed(() => sheet.value ? missingMapping(fields.value, mapping.value) : [])
const limit = computed(() => {
  const largest = capabilities.value?.max_file_bytes, image = attachmentMaxBytes(capabilities.value, 'WhatsApp', 'photo')
  return largest ? header.value?.media === 'image' ? sizeLabel(Math.min(largest, image || largest)) : sizeLabel(largest) : ''
})
watch(() => props.campaign.name, () => { sheet.value = null; group.value = Boolean(props.prefill || props.campaign.audience) })
function take(found) { sheet.value = found; mapping.value = { ...found.mapping, fields: { ...found.mapping.fields }, fixed: { ...found.mapping.fixed } } }
// A sheet whose columns explain themselves is checked at once; else the person says which column is which.
async function choose(files) {
  const [chosen] = files || []
  if (!chosen || busy.value) return
  const url = await props.work.upload(chosen, 'The file could not be uploaded. Use a .xlsx, .csv, .tsv or .zip file.')
  const found = url && await props.work.write('bulk_campaigns.inspect', { file_url: url }, () => null)
  if (!found) return
  take(found)
  if (missing.value.length) emit('columns'); else check()
}
async function check() { if (await props.work.write('bulk_campaigns.import_rows', { mapping: mapping.value })) { sheet.value = null; emit('done') } }
// The columns of the sheet that is there already. The files of its ZIP stay with it.
async function columns() {
  const before = props.campaign.mapping, found = await props.work.write('bulk_campaigns.inspect', { file_url: props.campaign.source_file }, () => null)
  if (found) { take(found); mapping.value = { ...mapping.value, ...before, fields: { ...mapping.value.fields, ...before?.fields }, fixed: { ...before?.fixed } }; emit('columns') }
}
const options = field => [{ value: '', label: field.component === 'media' ? 'One file for everybody' : field.key === 'header_media' ? 'Choose the column' : 'The same for everybody' }, ...sheet.value.columns]
function pick(key, column) { if (column) { mapping.value.fields[key] = column; delete mapping.value.fixed[key] } else delete mapping.value.fields[key] }
async function everybody(field, event) {
  const [chosen] = event.target.files || []
  event.target.value = ''
  if (!chosen) return
  const url = await props.work.upload(chosen, 'The media file could not be uploaded.')
  if (url) { mapping.value.fixed[field.key] = url; file.value = chosen.name }
}
const accept = computed(() => (channelFeature(capabilities.value, 'WhatsApp', 'media.' + props.campaign.message?.kind) || []).join(','))
defineExpose({ columns, hasSheet: computed(() => Boolean(sheet.value || group.value)) })
</script>

<template>
  <div class="customers">
    <CampaignGroup v-if="group" :work="work" :campaign="campaign" :prefill="prefill" :accept="accept" @done="emit('done')" @sheet="group = false" />
    <template v-else-if="sheet">
      <p class="work-quiet">The mobile number is in the first column, “{{ mapping.phone }}”.</p>
      <div v-for="field in fields" :key="field.key" class="customers__field">
        <FormControl type="select" class="work-field" :label="field.label" :model-value="mapping.fields[field.key] || ''" :options="options(field)" :disabled="busy" @update:model-value="pick(field.key, $event)" />
        <template v-if="!mapping.fields[field.key]">
          <label v-if="field.component === 'media'" class="relay-button relay-button--outline customers__file"><FeatherIcon name="upload" :size="16" />{{ file || 'Choose the file' }}<input type="file" :accept="accept" :aria-label="field.label" :disabled="busy" @change="everybody(field, $event)" /></label>
          <FormControl v-if="field.key !== 'header_media' || field.media" v-model="mapping.fixed[field.key]" class="work-field" :label="field.media ? 'Or a link to it' : 'The value for everybody'" :placeholder="field.media ? 'https://…' : ''" :disabled="busy" />
        </template>
        <p v-if="field.key === 'header_media'" class="work-quiet">{{ headerFilesNotice(mapping.header_attachment, field.media) }}</p>
      </div>
      <div class="customers__row"><Button label="Check the customers" icon-left="check" variant="solid" class="work-action" :loading="busy" :disabled="missing.length > 0" @click="check" /><button type="button" class="work-link hit-zone" :disabled="busy" @click="input?.click()">Another sheet</button>
        <span v-if="missing.length" class="work-quiet">Still open: {{ missing.join(', ') }}</span></div>
    </template>
    <div v-else class="customers__drop" :class="{ 'is-over': over }" @dragover.prevent="over = true" @dragleave="over = false" @drop.prevent="over = false; choose($event.dataTransfer.files)">
      <div class="customers__row"><Button label="Choose the sheet" icon-left="upload" variant="outline" class="work-action" :loading="busy" @click="input?.click()" /><Button label="Choose a group" icon-left="users" variant="outline" class="work-action" :disabled="busy" @click="group = true" />
        <button type="button" class="work-link hit-zone" :disabled="busy" @click="work.download('sample_sheet')">Download an empty sheet</button><button v-if="campaign.source_file && campaign.mapping" type="button" class="work-link hit-zone" :disabled="busy" @click="columns">Columns</button></div>
      <p v-if="header" class="work-quiet">{{ { document: 'The PDFs', image: 'The pictures', video: 'The videos' }[header.media] || 'The files' }} go with the sheet in one ZIP, up to {{ limit || '10 MB' }} each. Write the file name or an https link in each row.</p>
    </div>
    <input ref="input" class="sr-only" type="file" tabindex="-1" accept=".xlsx,.csv,.tsv,.zip" aria-label="Sheet with the customers" :disabled="busy" @change="choose($event.target.files); $event.target.value = ''" />
  </div>
</template>

<style scoped>
.customers { display:grid; gap:14px; }
.customers__drop { display:grid; gap:10px; border-radius:12px; }
.customers__drop.is-over { outline:2px dashed var(--relay-accent); outline-offset:10px; }
.customers__row { display:flex; flex-wrap:wrap; align-items:center; gap:10px 16px; }
.customers__field { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1fr); gap:8px 12px; align-items:end; }
.customers__field > p { grid-column:1 / -1; }
.customers__file { min-height:42px; cursor:pointer; }
.customers__file input { position:absolute; width:1px; height:1px; opacity:0; }
.customers__file:focus-within { outline:2px solid var(--relay-accent); outline-offset:2px; }
@media (max-width:820px) { .customers__field { grid-template-columns:minmax(0,1fr); } }
</style>
