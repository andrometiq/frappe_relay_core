<script setup>
// The settings of a whole flow that nobody needs every day. A campaign and the flow page show the same ones.
import { computed, ref } from 'vue'
import { Badge, Button, FormControl } from '@relay/ui'
import RemoteLinkField from '../fields/RemoteLinkField.vue'
import { coreApi } from '../../services/coreApi.js'
import { linkedTitle } from '../../services/linkedTitle'
import { COLORS, outcomes, resultTheme } from '../../services/flowWaiting.js'
import { dateTime } from '../relativeTime'

// `own`: the flow page, where the name, the number and the switch belong to the flow. In a campaign they are the campaign's.
const props = defineProps({ flow: { type: Object, required: true }, own: Boolean, many: Boolean, disabled: Boolean })
const emit = defineEmits(['turn-off', 'keep'])
const draft = computed(() => props.flow.draft), settings = computed(() => draft.value.settings)
const colored = computed(() => new Set(outcomes(props.flow.nodes)))
const pick = (key, name, value) => { settings.value[key] = { ...settings.value[key], [name]: value } }
const field = (kind, label) => ({ label, method: 'flows.service.references', kind, readOnly: props.disabled, errorMessage: 'The list could not be loaded. Try again.',
  initialOptions: draft.value[kind] ? [{ value: draft.value[kind], label: kind === 'business_doctype' ? draft.value[kind] : linkedTitle(kind === 'channel' ? 'Relay Channel' : 'User', draft.value[kind], draft.value[kind]) }] : [] })
const runs = ref(null), answers = ref(null), open = ref(''), error = ref('')
async function people() {
  if (runs.value) { runs.value = null; return }
  try { error.value = ''; runs.value = (await coreApi('flows.service.runs', { flow: draft.value.name })).items } catch (e) { error.value = e.message }
}
async function show(row) {
  if (open.value === row.name) { open.value = ''; return }
  open.value = row.name; answers.value = null
  try { const found = await coreApi('flows.service.responses', { name: row.name }); if (open.value === row.name) answers.value = found.responses } catch (e) { error.value = e.message }
}
const said = value => Array.isArray(value) ? value.join(', ') : typeof value === 'object' ? [value?.type, value?.text].filter(Boolean).join(': ') : value
</script>

<template>
  <div>
    <section v-if="own" class="work-section"><FormControl v-model="draft.title" class="work-field" label="Name" maxlength="140" :disabled="disabled" /></section>
    <section v-if="own && (many || !draft.channel || !flow.campaign)" class="work-section"><RemoteLinkField v-model="draft.channel" class="work-field" :field="field('channel', flow.campaign ? 'WhatsApp number' : 'Channel')" /></section>
    <section class="work-section"><RemoteLinkField v-model="draft.execution_user" class="work-field" :field="field('execution_user', 'Works with the rights of')" /></section>
    <section v-if="!flow.campaign" class="work-section"><RemoteLinkField v-model="draft.business_doctype" class="work-field" :field="field('business_doctype', 'Business type of the customer')" /></section>
    <section class="work-section"><h3>No reminders at night</h3><div class="flow-night"><FormControl v-model="settings.quiet_from" type="time" class="work-field" aria-label="No reminders from" :disabled="disabled" /><span>to</span><FormControl v-model="settings.quiet_to" type="time" class="work-field" aria-label="No reminders until" :disabled="disabled" /></div></section>
    <template v-if="flow.campaign">
      <section class="work-section"><FormControl v-model="settings.late_text" type="textarea" rows="1" class="work-field" label="Answer that comes too late" placeholder="No reply, only shown in the report" maxlength="1000" :disabled="disabled" /></section>
      <section class="work-section"><h3>Colours in the report</h3>
        <div v-for="row in flow.ticks.filter(item => colored.has(item.name))" :key="row.name" class="flow-result"><Badge class="work-pill" :label="row.name" :theme="resultTheme(row.name, settings.colors)" /><FormControl type="select" class="work-field" :model-value="resultTheme(row.name, settings.colors)" :options="COLORS" :aria-label="'Colour of ' + row.name" :disabled="disabled" @update:model-value="pick('colors', row.name, $event)" /></div></section>
      <section class="work-section"><h3>Needs your attention</h3><FormControl v-for="row in flow.ticks" :key="row.name" type="checkbox" :label="row.name" :model-value="row.attention" :disabled="disabled" @update:model-value="pick('attention', row.name, $event)" /></section>
    </template>
    <section v-if="own && draft.name" class="work-section"><h3>This flow</h3>
      <div class="work-answers"><Button :label="flow.campaign ? 'Customers so far' : 'Chats so far'" variant="outline" :aria-expanded="Boolean(runs)" @click="people" /><Button v-if="draft.enabled" label="Turn off" variant="outline" :disabled="disabled" @click="emit('turn-off')" /></div>
      <p v-if="error" class="work-problem" role="alert">{{ error }}</p>
      <p v-if="runs && !runs.length" class="work-quiet">Nobody yet.</p>
      <ul v-if="runs?.length"><li v-for="row in runs" :key="row.name"><button type="button" :aria-expanded="open === row.name" @click="show(row)"><span>{{ row.display_name || row.destination || 'Customer' }}<small>{{ dateTime(row.creation) }}</small></span><Badge class="work-pill" :label="row.outcome || row.status" :theme="resultTheme(row.outcome || row.status, settings.colors)" /></button>
        <dl v-if="open === row.name && answers"><template v-for="item in answers" :key="item.field"><dt>{{ item.question }}</dt><dd>{{ said(item.answer) }}</dd></template><dd v-if="!answers.length">No answer yet.</dd></dl></li></ul>
    </section>
    <section v-if="own && (flow.dirty || !draft.name)" class="work-section"><button type="button" class="work-link hit-zone" :disabled="disabled" @click="emit('keep')">Save without using it yet</button></section>
  </div>
</template>

<style scoped>
.flow-night { display:grid; grid-template-columns:1fr auto 1fr; gap:8px; align-items:center; font-size:14px; }
.flow-result { display:grid; grid-template-columns:minmax(0,1fr) 130px; gap:8px; align-items:center; justify-items:start; }
.flow-result > :last-child { width:100%; }
li { border-top:1px solid var(--relay-stroke); }
li button { display:flex; align-items:center; justify-content:space-between; gap:8px; width:100%; padding:9px 0; font-size:14px; text-align:left; }
li button:focus-visible { outline:2px solid var(--relay-accent); }
li small { display:block; color:var(--relay-ink-3); font-size:12px; }
dl { padding:0 0 10px; font-size:13px; line-height:20px; overflow-wrap:anywhere; }
dt { color:var(--relay-ink-3); }
</style>
