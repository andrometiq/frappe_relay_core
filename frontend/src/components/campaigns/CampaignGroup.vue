<script setup>
// The customers of a campaign without a sheet: a business group, filters, or people added by hand, and how many that are.
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Button, FeatherIcon, FormControl } from '@relay/ui'
import ChoiceField from '../fields/ChoiceField.vue'
import { applyGroupPathToSegments, audienceSummary, cleanAudience, dropContact, emptyAudience, hasAudienceChoice, missingValues, pickContact, valueOptions } from '../../services/campaignAudience.js'
import { campaignError } from '../../services/campaignErrors.js'
import { fieldLabel } from '../../services/campaignPage.js'
import { coreApi } from '../../services/coreApi.js'

// `prefill`: the group that the inbox sent here.
const props = defineProps({ work: { type: Object, required: true }, campaign: { type: Object, required: true }, prefill: Object, accept: String })
const emit = defineEmits(['done', 'sheet'])
const options = ref(null), error = ref(''), audience = ref(emptyAudience()), everyone = ref(false), more = ref(false)
const mapping = ref({ fields: {}, fixed: {} }), files = ref({}), found = ref(null), counting = ref(false), names = ref({})
const busy = computed(() => props.work.busy.value)
const type = computed(() => options.value?.types.find(row => row.doctype === audience.value.doctype))
const fields = computed(() => props.campaign.fields.map(field => ({ ...field, label: fieldLabel(field, props.campaign.template) })))
const missing = computed(() => missingValues(fields.value, mapping.value))
const chosen = computed(() => hasAudienceChoice(audience.value, everyone.value))
const ready = computed(() => chosen.value && !counting.value && found.value && found.value.count > found.value.opted_out && !missing.value.length)
const person = row => row.name || '+' + row.number
const search = { label: 'Add or leave out one person', placeholder: 'Type a name or a number…',
  search: async query => (await coreApi('campaign_audience.search', { name: props.campaign.name, query })).map(row => { names.value[row.contact] = person(row); return { value: row.contact, label: person(row), description: '+' + row.number } }) }
const one = ref('')
const choices = segment => {
  const now = audience.value.segments[segment.field], values = now && !segment.options.includes(now) ? [now, ...segment.options] : segment.options
  return [{ value: '', label: 'All' }, ...values.map(value => ({ value, label: value }))]
}
function setType(doctype) { everyone.value = false; audience.value = { ...audience.value, doctype, segments: {} } }
function setSegment(field, value) {
  const { [field]: _old, ...segments } = audience.value.segments
  audience.value = { ...audience.value, segments: value ? { ...segments, [field]: value } : segments }
}
function put(list) { audience.value = pickContact(audience.value, one.value, list); one.value = '' }
function start(read) {
  const saved = props.campaign.audience, group = read.types.find(row => row.doctype === props.prefill?.doctype)
  if (saved) {
    audience.value = { ...emptyAudience(), ...saved }
    everyone.value = !hasAudienceChoice(audience.value, false)
  } else if (group) audience.value = { ...emptyAudience(), doctype: group.doctype, segments: applyGroupPathToSegments(group, props.prefill.groupPath, props.prefill.groupFields) }
  more.value = everyone.value || Object.keys(cleanAudience(audience.value)).some(key => !['doctype', 'segments'].includes(key))
}
async function load() {
  error.value = ''
  try {
    const read = await coreApi('campaign_audience.options', { name: props.campaign.name }), before = props.campaign.audience && props.campaign.mapping
    mapping.value = { fields: { ...read.mapping.fields, ...before?.fields }, fixed: { ...before?.fixed } }
    start(read); options.value = read
  } catch (e) { error.value = campaignError(e) }
}
let request = 0, timer
async function count() {
  const current = ++request
  try {
    const answer = await coreApi('campaign_audience.preview', { name: props.campaign.name, audience: cleanAudience(audience.value) }, true)
    if (current === request) { found.value = answer; error.value = '' }
  } catch (e) { if (current === request) { found.value = null; error.value = campaignError(e) } } finally { if (current === request) counting.value = false }
}
watch(() => [Boolean(options.value), chosen.value, JSON.stringify(cleanAudience(audience.value))], () => {
  clearTimeout(timer); ++request
  counting.value = Boolean(options.value && chosen.value)
  if (counting.value) timer = setTimeout(count, 250); else found.value = null
})
onBeforeUnmount(() => { clearTimeout(timer); ++request })
function source(key, value) {
  const { [key]: _old, ...rest } = mapping.value.fields
  mapping.value = { ...mapping.value, fields: value ? { ...rest, [key]: value } : rest }
}
async function everybody(field, event) {
  const [picked] = event.target.files || []
  event.target.value = ''
  const url = picked && await props.work.upload(picked, 'The media file could not be uploaded.')
  if (url) { mapping.value.fixed[field.key] = url; files.value[field.key] = picked.name }
}
async function check() { if (await props.work.write('campaign_audience.import_contacts', { audience: cleanAudience(audience.value), mapping: mapping.value })) emit('done') }
load()
</script>

<template>
  <div class="group">
    <p v-if="error" class="work-problem" role="alert">{{ error }} <button v-if="!options" type="button" class="work-link hit-zone" @click="load">Try again</button></p>
    <p v-else-if="!options" class="work-quiet" role="status">Loading the groups…</p>
    <template v-if="options">
      <div v-if="options.types.length" class="work-pair">
        <FormControl type="select" class="work-field" label="Who" :model-value="audience.doctype" :options="[{ value: '', label: 'Choose' }, ...options.types.map(row => ({ value: row.doctype, label: row.doctype }))]" :disabled="busy" @update:model-value="setType" />
        <FormControl v-for="segment in type?.segments" :key="segment.field" type="select" class="work-field" :label="segment.label" :model-value="audience.segments[segment.field] || ''" :options="choices(segment)" :disabled="busy" @update:model-value="setSegment(segment.field, $event)" />
      </div>
      <button v-if="!more" type="button" class="work-link hit-zone" @click="more = true">More ways to choose</button>
      <template v-else>
        <div class="work-pair">
          <FormControl v-if="options.tags.length" v-model="audience.tag" type="select" class="work-field" label="Tag" :options="[{ value: '', label: 'Any' }, ...options.tags.map(value => ({ value, label: value }))]" :disabled="busy" />
          <FormControl v-model="audience.number" class="work-field" label="Number has" inputmode="numeric" maxlength="20" :disabled="busy" />
          <FormControl v-model="audience.last_message_from" type="date" class="work-field" label="Last message from" :disabled="busy" />
          <FormControl v-model="audience.last_message_to" type="date" class="work-field" label="Last message to" :disabled="busy" />
        </div>
        <ChoiceField v-model="one" class="work-field" :field="search" />
        <div v-if="one" class="group__row"><Button label="Add" icon-left="plus" variant="outline" class="work-action" @click="put('include')" /><Button label="Leave out" variant="outline" class="work-action" @click="put('exclude')" /></div>
        <ul v-if="audience.include.length || audience.exclude.length" class="group__people" aria-label="Chosen by hand">
          <template v-for="list in ['include', 'exclude']" :key="list"><li v-for="name in audience[list]" :key="name"><span>{{ names[name] || name }}<small>{{ list === 'include' ? 'added' : 'left out' }}</small></span><button type="button" class="hit-zone" :aria-label="'Remove ' + (names[name] || name)" @click="audience = dropContact(audience, name, list)"><FeatherIcon name="x" :size="14" /></button></li></template>
        </ul>
        <label class="group__all"><input v-model="everyone" type="checkbox" :disabled="busy" />Everybody we have a WhatsApp number of</label>
      </template>
      <template v-if="chosen">
        <p class="group__found" role="status">{{ counting || !found ? 'Counting…' : audienceSummary(found) }}<small v-if="found?.sample.length">{{ found.sample.slice(0, 3).map(person).join(', ') }}{{ found.count > 3 ? ' and others' : '' }}</small></p>
        <div v-for="field in fields" :key="field.key" class="work-pair">
          <FormControl type="select" class="work-field" :label="field.label" :model-value="mapping.fields[field.key] || ''" :options="valueOptions(field, options.sources)" :disabled="busy" @update:model-value="source(field.key, $event)" />
          <template v-if="!mapping.fields[field.key]">
            <label v-if="field.component === 'media'" class="relay-button relay-button--outline group__file"><FeatherIcon name="upload" :size="16" />{{ files[field.key] || 'Choose the file' }}<input type="file" :accept="accept" :aria-label="field.label" :disabled="busy" @change="everybody(field, $event)" /></label>
            <FormControl v-model="mapping.fixed[field.key]" class="work-field" :label="field.media ? 'Or a link to it' : 'The value for everybody'" :placeholder="field.media ? 'https://…' : ''" :disabled="busy" />
          </template>
        </div>
      </template>
    </template>
    <div class="group__row"><Button label="Check the customers" icon-left="check" variant="solid" class="work-action" :loading="busy" :disabled="!ready" @click="check" /><button type="button" class="work-link hit-zone" :disabled="busy" @click="emit('sheet')">Use a sheet</button>
      <span v-if="chosen && missing.length" class="work-quiet">Still open: {{ missing.join(', ') }}</span></div>
  </div>
</template>

<style scoped>
.group { display:grid; gap:14px; }
.group > .work-link { justify-self:start; }
.group__row { display:flex; flex-wrap:wrap; align-items:center; gap:10px 16px; }
.group__people { display:flex; flex-wrap:wrap; gap:8px; }
.group__people li { display:inline-flex; align-items:center; gap:6px; max-width:100%; min-height:30px; padding:3px 6px 3px 12px; border-radius:15px; background:var(--relay-accent-soft); color:var(--relay-ink); font-size:14px; }
.group__people span { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.group__people small { margin-left:6px; color:var(--relay-ink-3); font-size:13px; }
.group__people button { display:grid; flex:none; place-items:center; width:20px; height:20px; border-radius:50%; }
.group__people button:focus-visible { outline:2px solid var(--relay-accent); }
.group__all { display:flex; align-items:center; gap:10px; color:var(--relay-ink); font-size:15px; line-height:22px; }
.group__found { color:var(--relay-ink); font-size:15px; font-weight:600; line-height:22px; overflow-wrap:anywhere; }
.group__found small { display:block; color:var(--relay-ink-3); font-size:14px; font-weight:400; }
.group__file { min-height:42px; cursor:pointer; }
.group__file input { position:absolute; width:1px; height:1px; opacity:0; }
.group__file:focus-within { outline:2px solid var(--relay-accent); outline-offset:2px; }
</style>
