<script setup>
// One flow of Automation: what starts it, what follows each answer, and the details.
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Button, Dialog, ErrorMessage, FeatherIcon, FormControl } from '@relay/ui'
import WorkPage from '../work/WorkPage.vue'
import FlowDetails from './FlowDetails.vue'
import FlowEditor from './FlowEditor.vue'
import FlowTemplate from './FlowTemplate.vue'
import FlowTrial from './FlowTrial.vue'
import { useFlowDraft } from '../../composables/useFlowDraft.js'
import { shownTemplate } from '../../services/campaignPage.js'
import { approvedTemplates } from '../../services/campaignProgress.js'
import { coreApi } from '../../services/coreApi.js'
import { triggerSummary } from '../../services/flowEditor.js'
import { plainTitle, withButtons } from '../../services/flowLines.js'
import { templateKey, templateTexts } from '../../services/flowWaiting.js'
import { hasManyNumbers } from '../../services/whatsappNumbers'

// `start`: the flow as read, or the first steps of a new one.
const props = defineProps({ start: { type: Object, required: true }, catalog: Array })
const emit = defineEmits(['close', 'saved'])
const capabilities = inject('relayCapabilities')
const flow = useFlowDraft()
const details = ref(false), trying = ref(false), busy = ref(false), error = ref(''), notice = ref(''), choosing = ref(false), starting = ref(false), leaving = ref(false)
flow.load(props.start)
if (!props.start.name && !flow.campaign) { flow.opened = flow.lines[0].key; starting.value = true }
const draft = computed(() => flow.draft)
const template = computed(() => {
  const row = flow.templates.find(item => templateKey(item) === `${draft.value.template_name}|${draft.value.language}`)
  return row ? shownTemplate(row) : draft.value.template
})
const counts = ['', 'one button', 'two buttons', 'three buttons', 'four buttons']
const message = computed(() => {
  const file = { DOCUMENT: 'their PDF', IMAGE: 'a picture', VIDEO: 'a video' }[template.value?.header], buttons = flow.nodes[0].choices.length
  return 'Your message' + (file ? ` with ${file}` : '') + (buttons ? `${file ? ',' : ''} ${file ? 'and' : 'with'} ${counts[buttons] || buttons + ' buttons'}` : '') + '.'
})
const state = computed(() => {
  if (!draft.value.name) return ['is-open', 'Not saved yet.']
  if (flow.dirty) return ['is-open', 'You changed something. Not saved yet.']
  if (!draft.value.enabled) return ['', draft.value.published_version ? 'Turned off' : 'Not in use yet']
  return draft.value.state === 'Changed' ? ['is-open', 'Your last changes are saved, but not in use yet.'] : ['is-on', flow.campaign ? 'On, ready to send' : 'On']
})
const ready = computed(() => Boolean(draft.value.name && !flow.dirty && draft.value.enabled && draft.value.state !== 'Changed'))
const general = computed(() => [...new Set([...flow.problemsOf(''), ...(draft.value.missing_actions?.length ? [`These business actions are not there any more: ${draft.value.missing_actions.join(', ')}.`] : [])])])
const sendTo = computed(() => `#/whatsapp?tab=campaigns&campaign=new&template=${encodeURIComponent(`${draft.value.template_name}|${draft.value.language}`)}`)

let asked = ''
watch(() => flow.campaign && draft.value?.channel, async channel => {
  asked = channel
  flow.templates = []
  if (!channel) return
  try {
    const rows = await approvedTemplates(after => coreApi('whatsapp.execute', { operation: 'templates.list', arguments: after ? { after } : {}, channel }, true))
    if (asked === channel) flow.templates = rows
  } catch (e) { error.value = e.message }
}, { immediate: true })
function choose(value) {
  if (!value) return
  draft.value.template_name = value.name; draft.value.language = value.language
  const row = flow.templates.find(item => templateKey(item) === templateKey(value))
  flow.nodes[0].choices = withButtons(flow.nodes[0].choices, shownTemplate(row).buttons)
  if (!draft.value.title) draft.value.title = plainTitle(value.name)
  choosing.value = false
}
async function run(work) {
  if (busy.value) return
  busy.value = true; error.value = ''; notice.value = ''
  try { await work() } catch (e) { error.value = e.message } finally { busy.value = false }
}
function take(read) { flow.load(read); emit('saved', read) }
function complete() {
  if (!draft.value.title?.trim()) { details.value = true; error.value = 'Give the flow a name first.'; return false }
  if (!draft.value.channel || !draft.value.execution_user) { details.value = true; error.value = draft.value.channel ? 'Choose with whose rights the flow works.' : 'Choose the number first.'; return false }
  if (!flow.campaign && !draft.value.business_doctype) { details.value = true; error.value = 'Choose the business type of the customer.'; return false }
  return flow.check()
}
const keep = () => run(async () => {
  if (complete()) { take(await coreApi('flows.service.save', { name: draft.value.name, values: flow.values() }, true)); notice.value = 'Saved. It is not in use yet.' }
})
const save = () => run(async () => {
  if (flow.campaign && !draft.value.template_name) { error.value = 'Choose the message first.'; choosing.value = true; return }
  if (!complete()) return
  if (flow.campaign) {
    const result = await coreApi('flows.service.turn_on', { values: flow.values(), name: draft.value.name, remove_unused: 1 }, true)
    if (result.saved) take(result.flow)
    if (!result.on) { flow.refuse(result.errors); notice.value = result.saved ? 'Saved, but it cannot be used yet.' : ''; return }
  } else {
    const kept = await coreApi('flows.service.save', { name: draft.value.name, values: flow.values() }, true)
    take(kept)
    if (kept.problems?.length) { error.value = kept.problems.join(' '); notice.value = 'Saved, but it cannot be used yet.'; return }
    await coreApi('flows.service.publish', { name: kept.name }, true)
    take(await coreApi('flows.service.set_enabled', { name: kept.name, enabled: 1 }, true))
  }
  notice.value = 'Saved and in use.'
})
const turnOff = () => run(async () => { const off = await coreApi('flows.service.set_enabled', { name: draft.value.name, enabled: 0 }, true); draft.value.enabled = off.enabled; draft.value.state = off.state; notice.value = 'Turned off.' })
function close() { if (flow.dirty) leaving.value = true; else emit('close') }
const unload = event => { if (flow.dirty) event.preventDefault() }
onMounted(() => window.addEventListener('beforeunload', unload))
onBeforeUnmount(() => window.removeEventListener('beforeunload', unload))
defineExpose({ isDirty: () => flow.dirty, close })
const texts = computed(() => ({ ...templateTexts(flow.templates), ...(template.value ? { campaign: { text: template.value.text, buttons: template.value.buttons } } : {}) }))
</script>

<template>
  <FlowTrial v-if="trying" :values="flow.values()" :texts="texts" :file="template?.header === 'DOCUMENT' ? 'Their PDF' : ''" :back="draft.title || 'Flow'" :missing="flow.campaign && !flow.nodes[0].choices.length ? 'Choose the message first.' : ''" @close="trying = false" />
  <WorkPage v-else v-model:details="details" :title="draft.title || 'New flow'" back="Flows" has-details :busy="busy" @close="close">
    <template #sub><p class="work-sub" role="status"><span class="work-dot" :class="state[0]" />{{ state[1] }}</p></template>
    <template #actions>
      <Button label="Try it" icon-left="play" variant="outline" class="work-action" @click="trying = true" />
      <a v-if="ready && flow.campaign" class="relay-button relay-button--solid work-action" :href="sendTo"><FeatherIcon name="send" :size="16" />Send<span class="flow-page__long"> to customers</span></a>
      <Button v-else-if="!ready" label="Save" icon-left="check" variant="solid" class="work-action" :loading="busy" @click="save" />
    </template>
    <template #details><FlowDetails :flow="flow" own :many="hasManyNumbers(capabilities)" :disabled="busy" @turn-off="turnOff" @keep="keep" /></template>
    <ErrorMessage v-if="error" :message="error" />
    <div v-if="general.length" class="work-note" role="alert"><FeatherIcon name="alert-circle" :size="18" /><span><span v-for="text in general" :key="text">{{ text }} </span></span></div>
    <p class="sr-only" role="status">{{ notice }}</p><p v-if="notice && error + general.length" class="work-quiet" aria-hidden="true">{{ notice }}</p>
    <section v-if="flow.campaign" class="work-box" aria-label="What the customer gets">
      <div class="flow-page__head"><h2>What the customer gets</h2><button v-if="draft.template_name && !choosing" type="button" class="work-link hit-zone" @click="choosing = true">Change</button></div>
      <template v-if="draft.template_name && !choosing"><p class="work-box__text">{{ message }}</p><p class="work-quiet">{{ plainTitle(draft.template_name) }}</p><div class="work-answers"><span v-for="row in flow.nodes[0].choices" :key="row.label" class="work-answer">{{ row.label }}</span></div></template>
      <FlowTemplate v-else :model-value="draft.template_name ? { name: draft.template_name, language: draft.language } : null" :templates="flow.templates.filter(row => shownTemplate(row).buttons.length)" label="The message" :disabled="busy" @update:model-value="choose" />
    </section>
    <section v-else class="work-box" aria-label="How it starts">
      <div class="flow-page__head"><h2>It starts when the customer sends</h2><button type="button" class="work-link hit-zone" :aria-expanded="starting" @click="starting = !starting">{{ starting ? 'Done' : 'Change' }}</button></div>
      <p v-if="!starting" class="work-box__text">{{ triggerSummary(draft) === 'No trigger' ? 'Nothing yet. Choose a command or a word.' : triggerSummary(draft) }}</p>
      <div v-else class="work-fields flow-page__start"><div class="work-pair"><FormControl v-model="draft.command" class="work-field" label="A command" placeholder="/help" :disabled="busy" /><FormControl v-model="draft.template_button" class="work-field" label="The payload of a template button" :disabled="busy" /></div>
        <FormControl v-model="draft.keywords" type="textarea" rows="2" class="work-field" label="One of these words, one per line. It must be the whole message." :disabled="busy" />
        <p class="work-quiet">“Exit” or “cancel” ends an open flow. “STOP” always opts out first. A flow without an answer stops after 7 days.</p></div>
    </section>
    <FlowEditor :flow="flow" :catalog="catalog" :ai="Boolean(capabilities.ai)" :disabled="busy" />
    <Dialog v-model="leaving" :options="{ title: 'Leave without saving?', size: 'sm' }"><p class="work-quiet">What you changed in this flow is lost.</p>
      <template #actions><Button label="Leave" variant="outline" @click="leaving = false; emit('close')" /><Button label="Stay here" variant="solid" autofocus @click="leaving = false" /></template></Dialog>
  </WorkPage>
</template>

<style scoped>
.flow-page__head { display:flex; align-items:center; justify-content:space-between; gap:12px; }
.flow-page__head .work-link { font-size:14px; }
.work-box { padding:20px 24px; }
.work-box .work-answers { margin-top:14px; }
.flow-page__start { margin-top:12px; }
a.work-action { text-decoration:none; }
@media (max-width:768px) { .work-box { padding:16px; } .flow-page__long { display:none; } .relay-button :deep(svg) { display:none; } }
</style>
