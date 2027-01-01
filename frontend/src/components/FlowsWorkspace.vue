<script setup>
import { useDebouncedSearch } from '../composables/useDebouncedSearch'
import { useLoadMore } from '../composables/useLoadMore'
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Badge, Button, ErrorMessage, FormControl } from '@relay/ui'
import { coreApi } from '../services/coreApi'
import { linkedTitle } from '../services/linkedTitle'
import { CONTENT_TYPES, INPUT_TYPES, OPERATORS, STEP_KINDS, choicesText, flowValues, hasUnpublished, moveStep, newFlow, newStep, nextLabel, parseChoices, removeStep, renameStep, stepLabel, triggerSummary } from '../services/flowEditor'
import { approvedTemplates } from '../services/campaignProgress'
import { DEFAULT_WRONG, isCampaignFlow, isWaiting, newTemplateStep, silenceSummary, stepTitle } from '../services/flowWaiting'
import { useRealtimeRefresh } from '../composables/useRealtimeRefresh'
import FlowButtons from './flows/FlowButtons.vue'
import FlowTemplate from './flows/FlowTemplate.vue'
import FlowTrial from './flows/FlowTrial.vue'
import FlowWaiting from './flows/FlowWaiting.vue'
import RemoteLinkField from './fields/RemoteLinkField.vue'
import WorkspaceHeading from './WorkspaceHeading.vue'
import WorkspaceState from './WorkspaceState.vue'
import LoadingRows from './LoadingRows.vue'
import { dateTime } from './relativeTime'

const capabilities = inject('relayCapabilities')
const canEdit = computed(() => Boolean(capabilities.value.manage))
// A flow that starts from a campaign waits first for a button of the campaign's template. AI steps stay out of it.
const campaign = computed(() => isCampaignFlow(draft.value?.nodes))
const campaignChannel = computed(() => Object.values(capabilities.value.channels || {}).some(features => features.campaign_flows))
const availableStepKinds = computed(() => STEP_KINDS.filter(item => item.value !== 'template' && (item.value !== 'ai_skill' || capabilities.value.ai && !campaign.value)))
const rows = ref([]), next = ref(null), query = ref(''), filter = ref('all')
const draft = ref(null), saved = ref(''), catalog = ref([]), runs = ref([]), responses = ref(null)
const busy = ref(false), error = ref(''), notice = ref(''), stepKind = ref('input'), stepGroup = ref('Standard'), editor = ref(null)
const visible = computed(() => rows.value.filter(row => filter.value === 'all' || Boolean(row.enabled) === (filter.value === 'enabled')))
const snapshot = () => JSON.stringify(draft.value && flowValues(draft.value))
const dirty = computed(() => Boolean(draft.value) && snapshot() !== saved.value)
const stepOptions = computed(() => (draft.value?.nodes || []).map((step, index) => ({ value: step.id, label: stepTitle(step, index) })))
const stepName = id => stepOptions.value.find(option => option.value === id)?.label || 'a step you still choose'
const otherSteps = step => stepOptions.value.filter(option => option.value !== step.id && option.value !== (campaign.value ? draft.value.nodes[0].id : ''))
const nextText = index => nextLabel(draft.value.nodes, index).replace(/^Then (.+)$/, (_, id) => 'Then ' + stepName(id))
const variables = computed(() => [...new Set((draft.value?.nodes || []).filter(step => ['input', 'action'].includes(step.kind) && step.variable).map(step => step.variable).concat('last_input'))])
const stepReference = (kind, value) => ({ label: { ai_skill: 'AI skill', team: 'Team', user: 'User' }[kind], method: 'flows.service.references', kind, readOnly: busy.value || !canEdit.value, initialOptions: value ? [{ value, label: value }] : [] })
const templates = ref([]), choosing = ref(false), examples = ref([])
const reference = kind => ({ label: { channel: 'Channel', execution_user: 'Run as user', business_doctype: 'Business type' }[kind],
  method: 'flows.service.references', kind, required: kind !== 'business_doctype' || !campaign.value, readOnly: busy.value,
  errorMessage: 'Could not load permitted choices. Try again or ask your administrator to check access.',
  initialOptions: draft.value?.[kind] ? [{ value: draft.value[kind], label: kind === 'business_doctype' ? draft.value[kind] : linkedTitle(kind === 'channel' ? 'Relay Channel' : 'User', draft.value[kind]) }] : [] })
let generation = 0

async function run(work) {
  busy.value = true; error.value = ''; notice.value = ''
  try { await work() } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function load(append = false) {
  const request = ++generation
  await run(async () => {
    const page = await coreApi('flows.service.directory', { after: append ? next.value : null, query: query.value })
    if (request !== generation) return
    rows.value = append ? [...rows.value, ...page.items] : page.items; next.value = page.next
  })
}
function edit(flow) {
  const nodes = typeof flow.nodes === 'string' ? JSON.parse(flow.nodes) : flow.nodes
  for (const step of nodes) if (step.kind === 'action') step._arguments = JSON.stringify(step.arguments || {})
  const settings = typeof flow.settings === 'string' ? JSON.parse(flow.settings || '{}') : flow.settings || {}
  choosing.value = false
  draft.value = { ...flow, nodes, settings }; saved.value = snapshot(); responses.value = null; runs.value = []
  if (flow.name) coreApi('flows.service.runs', { flow: flow.name }).then(page => { if (draft.value?.name === flow.name) runs.value = page.items }).catch(() => {})
  nextTick(() => editor.value?.scrollIntoView?.({ block: 'start' }))
}
// A new flow starts from the chat, from a campaign, or from a ready example.
function create() {
  if (!campaignChannel.value) return edit(newFlow())
  draft.value = null; choosing.value = true
  coreApi('flows.examples.directory').then(rows => { examples.value = rows }).catch(() => {})
}
const createCampaignFlow = () => edit({ ...newFlow(), nodes: [newTemplateStep()] })
const createExample = name => run(async () => { const { title, nodes, settings } = await coreApi('flows.examples.read', { name }); edit({ ...newFlow(), title, nodes, settings }) })
async function loadTemplates() {
  const channel = draft.value?.channel
  templates.value = []
  if (!campaign.value || !channel) return
  try {
    const found = await approvedTemplates(after => coreApi('whatsapp.execute', { operation: 'templates.list', arguments: after ? { after } : {}, channel }, true))
    if (draft.value?.channel === channel) templates.value = found
  } catch (e) { error.value = e.message }
}
watch(() => [draft.value?.name, draft.value?.channel, campaign.value], loadTemplates)
const open = row => run(async () => edit(await coreApi('flows.service.read', { name: row.name })))
function argumentsOf(step) {
  try { step.arguments = JSON.parse(step._arguments || '{}'); return true } catch { error.value = 'Step ' + step.id + ': arguments must be JSON, such as {"title": {"var": "title"}}'; return false }
}
async function save() {
  if (!draft.value.nodes.filter(step => step.kind === 'action').every(argumentsOf)) return
  await run(async () => {
    const values = flowValues(draft.value)
    if (!draft.value.name) delete values.enabled
    edit(await coreApi('flows.service.save', { name: draft.value.name, values }, true)); notice.value = 'Saved.'
    await load()
  })
}
const publish = () => run(async () => { edit(await coreApi('flows.service.publish', { name: draft.value.name }, true)); notice.value = 'Published. New conversations use this version.'; await load() })
const toggle = () => run(async () => { edit(await coreApi('flows.service.set_enabled', { name: draft.value.name, enabled: draft.value.enabled ? 0 : 1 }, true)); await load() })
const showResponses = row => run(async () => { responses.value = await coreApi('flows.service.responses', { name: row.name }) })
function addStep() {
  if (availableStepKinds.value.some(item => item.value === stepKind.value)) {
    const step = newStep(stepKind.value, draft.value.nodes)
    if (campaign.value && step.kind === 'input') Object.assign(step, { input_type: 'choice', error_text: DEFAULT_WRONG, timeout: { after: 1, unit: 'hours', outcome: 'No answer' } })
    draft.value.nodes.push(step)
  }
}
function sendAs(step, value) {
  if (value === 'template') { step.text = ''; step.template = { name: '', language: '', values: {} } } else delete step.template
}
const trialValues = computed(() => { const { nodes, settings } = flowValues(draft.value); return { nodes, settings } })
function toggleType(step, type) {
  const accept = new Set(step.accept || CONTENT_TYPES)
  accept.has(type) ? accept.delete(type) : accept.add(type)
  step.accept = CONTENT_TYPES.filter(item => accept.has(item))
}
// A #/flows?legacy=<old flow> link from WhatsApp Core opens the flow it was imported as.
async function openLegacy() {
  const legacy = new URLSearchParams(location.hash.split('?')[1] || '').get('legacy')
  if (!legacy) return
  const page = await coreApi('flows.service.directory', { query: legacy })
  const row = page.items.find(item => String(item.legacy_key || '').endsWith(':' + legacy))
  if (row) await open(row)
}
useDebouncedSearch(query, () => load(), () => { ++generation; rows.value = []; next.value = null })
onMounted(async () => { if (!capabilities.value.flows) return; await load(); coreApi('flows.actions.catalog').then(rows => { catalog.value = rows }).catch(() => {}); openLegacy().catch(() => {}) })
onBeforeUnmount(() => { ++generation })
useRealtimeRefresh(['Relay Flow'], ['flows'], () => load())
const moreSentinel = useLoadMore({ loading: busy, hasMore: next, error, load: () => load(true) })
</script>
<template>
  <section class="v1-screen flow-workspace"><div class="v1-content space-y-4">
    <p v-if="!capabilities.flows">Flows are turned off, or your role cannot manage them. A System Manager turns them on in Settings.</p>
    <template v-else>
      <WorkspaceHeading description="Guide customers through questions, answers and business actions on WhatsApp, Telegram or Email. A flow starts from a slash command, a keyword, a template button or a campaign."><Button label="New flow" variant="solid" icon-left="plus" :disabled="!canEdit || busy" @click="create" /></WorkspaceHeading>
      <div class="workspace-toolbar flow-toolbar"><div class="automation-chips" role="group" aria-label="Enabled state"><button v-for="value in ['all', 'enabled', 'disabled']" :key="value" type="button" class="automation-chip" :aria-pressed="filter === value" @click="filter = value">{{ value === 'all' ? 'All' : value === 'enabled' ? 'Enabled' : 'Disabled' }}</button></div><FormControl v-model="query" placeholder="Search flows" aria-label="Search flows" /></div>
      <ErrorMessage v-if="error" :message="error" /><p v-if="notice" role="status" class="workspace-success">{{ notice }}</p>
      <div class="v1-detail-grid" :class="{ 'v1-detail-grid--browse': !draft && !choosing, 'flow-detail-open': draft || choosing }">
        <div class="flow-list">
          <LoadingRows v-if="busy && !rows.length" label="Loading flows…" />
          <button v-for="row in visible" :key="row.name" type="button" class="v1-list-card" :aria-pressed="draft?.name === row.name" :disabled="!canEdit || busy" @click="open(row)">
            <div class="automation-card-heading"><strong>{{ row.title }}</strong><Badge :label="row.enabled ? 'Enabled' : 'Disabled'" :theme="row.enabled ? 'green' : 'gray'" /></div>
            <span>{{ campaignChannel && triggerSummary(row) === 'No trigger' ? 'Starts from a campaign' : triggerSummary(row) }} · {{ linkedTitle('Relay Channel', row.channel, 'Channel') }}<template v-if="row.legacy_key"> · Imported</template><template v-if="!row.published_version"> · Not published</template></span>
          </button>
          <WorkspaceState v-if="!visible.length && !busy && !error" :title="rows.length ? 'No matching flows' : 'No flows yet'" :description="rows.length ? 'Change the filter or search.' : 'Create a flow, or import WhatsApp Core flows with relay-import-whatsapp-flows. New flows start disabled.'" icon="git-branch"><Button label="New flow" variant="solid" icon-left="plus" @click="create" /></WorkspaceState>
          <div v-if="next" ref="moreSentinel" class="h-px" aria-hidden="true" />
        </div>
        <section v-if="choosing" class="workflow-card min-w-0" aria-label="New flow">
          <div class="automation-card-heading"><h2 class="font-semibold">How does the flow start?</h2><Button icon="x" aria-label="Close" @click="choosing = false" /></div>
          <button type="button" class="v1-list-card" @click="createCampaignFlow"><strong>From a campaign</strong><span>You send a template to many people. The flow goes on with the button each person taps, sends reminders and reports the result.</span></button>
          <button type="button" class="v1-list-card" @click="edit(newFlow())"><strong>From a chat</strong><span>A person sends a command or a keyword, or taps a template button.</span></button>
          <template v-if="examples.length"><h3 class="font-semibold">Or start from an example</h3>
            <button v-for="row in examples" :key="row.name" type="button" class="v1-list-card" :disabled="busy" @click="createExample(row.name)"><strong>{{ row.title }}</strong><span>{{ row.summary }}</span></button></template>
        </section>
        <div v-if="draft" class="flow-column">
        <form ref="editor" class="workflow-card min-w-0 flow-editor" @submit.prevent="save">
          <div class="automation-card-heading"><h2 class="font-semibold">{{ draft.name ? draft.title || 'Flow' : 'New flow' }}</h2>
            <div class="flow-badges"><Badge v-if="draft.name" :label="draft.enabled ? 'Enabled' : 'Disabled'" :theme="draft.enabled ? 'green' : 'gray'" /><Badge v-if="draft.name && hasUnpublished(draft)" label="Unpublished changes" theme="gray" /><Badge v-if="draft.legacy_key" label="Imported" theme="blue" /></div>
            <Button icon="x" aria-label="Close flow editor" title="Close flow editor" :disabled="!canEdit || busy" @click="draft = null" /></div>
          <p v-if="draft.missing_actions?.length" class="flow-warning" role="alert">Register these business actions before you enable the flow: {{ draft.missing_actions.join(', ') }}</p>
          <div v-if="draft.problems?.length" class="flow-warning" role="alert"><strong>Fix before you publish:</strong><ul><li v-for="text in draft.problems" :key="text">{{ text }}</li></ul></div>
          <fieldset class="automation-section"><legend>Details</legend>
            <FormControl v-model="draft.title" label="Title" required maxlength="140" :disabled="!canEdit || busy" />
            <div class="grid gap-3 sm:grid-cols-3"><RemoteLinkField v-for="kind in campaign ? ['channel', 'execution_user'] : ['channel', 'execution_user', 'business_doctype']" :key="kind" v-model="draft[kind]" :field="reference(kind)" /></div>
            <p class="text-sm">The flow reads and acts with the run-as user's permissions, only for the business record of the chat.</p>
          </fieldset>
          <p v-if="campaign" class="flow-start"><strong>Starts from a campaign.</strong> Create a campaign of the type “Message flow” and choose this flow there. The flow begins for each person when the template is delivered.</p>
          <fieldset v-else class="automation-section"><legend>Starts when the customer sends</legend>
            <div class="grid gap-3 sm:grid-cols-2"><FormControl v-model="draft.command" label="Slash command" placeholder="/help" :disabled="!canEdit || busy" /><FormControl v-model="draft.template_button" label="Template button payload" :disabled="!canEdit || busy" /></div>
            <FormControl v-model="draft.keywords" type="textarea" rows="2" label="Keywords (one per line, the whole message must match)" :disabled="!canEdit || busy" />
            <p class="text-sm">Exit or cancel closes an open flow. STOP is a consent opt-out: it takes precedence and gets no automatic reply. A flow left unanswered for 7 days stops waiting.</p>
          </fieldset>
          <fieldset class="automation-section"><legend>Steps</legend>
            <datalist id="flow-variables"><option v-for="name in variables" :key="name" :value="name" /></datalist>
            <ol class="flow-steps">
              <li v-for="(step, index) in draft.nodes" :key="index" class="flow-step" :data-kind="step.kind">
                <p v-if="!capabilities.ai && step.kind === 'ai_skill'">AI features are turned off.</p>
                <template v-else>
                <div class="flow-step-heading"><span class="flow-step-number">{{ index + 1 }}</span><strong>{{ stepLabel(step.kind) }}</strong><span class="flow-step-next">{{ nextText(index) }}</span></div>
                <FlowButtons v-if="step.kind === 'template'" :step="step" :steps="otherSteps(step)" :templates="templates" :disabled="!canEdit || busy" />
                <FormControl v-if="campaign && step.kind === 'reply'" :model-value="step.template ? 'template' : 'text'" type="select" label="Send" :options="[{ value: 'text', label: 'A text' }, { value: 'template', label: 'An approved template' }]" :disabled="!canEdit || busy" @update:model-value="sendAs(step, $event)" />
                <FlowTemplate v-if="step.template" v-model="step.template" :templates="templates" :disabled="!canEdit || busy" />
                <FormControl v-if="!['condition', 'action', 'wait', 'ai_skill', 'assign', 'template'].includes(step.kind) && !step.template" v-model="step.text" type="textarea" rows="2" :label="step.kind === 'input' ? 'Question' : step.kind === 'end' ? 'Final message (optional)' : step.kind === 'topic' ? 'Summary' : 'Message'" :disabled="!canEdit || busy" />
                <template v-if="step.kind === 'input'">
                  <FormControl v-model="step.input_type" type="select" label="Answer type" :options="INPUT_TYPES" :disabled="!canEdit || busy" />
                  <FormControl v-if="['choice', 'multi_choice'].includes(step.input_type)" :model-value="choicesText(step.choices)" type="textarea" :rows="Math.max(3, (step.choices || []).length + 1)" label="Choices, one per line (Label = value)" :disabled="!canEdit || busy" @update:model-value="step.choices = parseChoices($event)" />
                  <div v-if="step.input_type === 'text'" class="grid gap-3 sm:grid-cols-2"><FormControl v-model="step.min_length" type="number" min="1" label="Shortest answer" :disabled="!canEdit || busy" /><FormControl v-model="step.max_length" type="number" min="1" max="4096" label="Longest answer" :disabled="!canEdit || busy" /></div>
                  <div v-if="step.input_type === 'number'" class="grid gap-3 sm:grid-cols-3"><FormControl v-model="step.minimum" type="number" label="Minimum" :disabled="!canEdit || busy" /><FormControl v-model="step.maximum" type="number" label="Maximum" :disabled="!canEdit || busy" /><FormControl v-model="step.integer_only" type="checkbox" label="Whole numbers only" :disabled="!canEdit || busy" /></div>
                  <div v-if="step.input_type === 'content'" class="flow-types" role="group" aria-label="Accepted messages"><button v-for="type in CONTENT_TYPES" :key="type" type="button" class="automation-chip" :aria-pressed="(step.accept || CONTENT_TYPES).includes(type)" @click="toggleType(step, type)">{{ type }}</button></div>
                  <FormControl v-model="step.optional" type="checkbox" label="Customer can reply skip" :disabled="!canEdit || busy" />
                </template>
                <FlowWaiting v-if="isWaiting(step)" :step="step" :steps="otherSteps(step)" :templates="templates" :campaign="campaign" :disabled="!canEdit || busy" />
                <FormControl v-if="['end', 'handoff'].includes(step.kind)" v-model="step.outcome" label="Result in the report (optional)" placeholder="Confirmed" maxlength="80" :disabled="!canEdit || busy" />
                <div v-if="step.kind === 'condition'" class="grid gap-3 sm:grid-cols-3">
                  <FormControl v-model="step.variable" label="Answer or result" list="flow-variables" placeholder="customer.authorized" :disabled="!canEdit || busy" /><FormControl v-model="step.operator" type="select" label="Check" :options="OPERATORS" :disabled="!canEdit || busy" /><FormControl v-if="step.operator !== 'is_set'" v-model="step.value" label="Value" :disabled="!canEdit || busy" />
                  <FormControl v-model="step.then" type="select" label="When true, go to" :options="stepOptions" :disabled="!canEdit || busy" /><FormControl v-model="step.otherwise" type="select" label="Otherwise go to" :options="stepOptions" :disabled="!canEdit || busy" />
                </div>
                <template v-if="step.kind === 'action'">
                  <div class="grid gap-3 sm:grid-cols-2"><FormControl v-model="step.action" type="select" label="Business action" :options="[...catalog.map(row => ({ value: row.key, label: row.label })), ...(step.action && !catalog.some(row => row.key === step.action) ? [{ value: step.action, label: step.action + ' (not registered)' }] : [])]" :disabled="!canEdit || busy" /><FormControl v-model="step.variable" label="Save result as (optional)" :disabled="!canEdit || busy" /></div>
                  <FormControl v-model="step._arguments" type="textarea" rows="3" label="Arguments (JSON; {&quot;var&quot;: &quot;answer&quot;} uses an answer)" class="flow-code" :disabled="!canEdit || busy" />
                </template>
                <div v-if="step.kind === 'ai_skill'" class="grid gap-3 sm:grid-cols-2"><RemoteLinkField v-model="step.ai_skill" :field="stepReference('ai_skill', step.ai_skill)" /><FormControl v-model="step.on_reply" type="select" label="After the skill completes" :options="['Continue', 'Stop']" :disabled="!canEdit || busy" /></div>
                <div v-if="step.kind === 'assign'" class="grid gap-3 sm:grid-cols-2"><RemoteLinkField v-model="step.user" :field="stepReference('user', step.user)" /></div>
                <FormControl v-if="step.kind === 'wait'" v-model="step.seconds" type="number" min="1" max="86400" label="Seconds" :disabled="!canEdit || busy" />
                <div v-if="step.kind === 'topic'" class="grid gap-3 sm:grid-cols-3"><FormControl v-model="step.title" label="Topic title" :disabled="!canEdit || busy" /><FormControl v-model="step.category" label="Category" :disabled="!canEdit || busy" /><FormControl v-model="step.status" type="select" label="Status" :options="['Open', 'Waiting', 'Resolved', 'Archived']" :disabled="!canEdit || busy" /></div>
                <div class="flow-step-footer">
                  <FormControl v-if="!['end', 'handoff', 'condition', 'template'].includes(step.kind) && !(step.kind === 'ai_skill' && step.on_reply === 'Stop')" v-model="step.next" type="select" label="Then go to" :options="[{ value: '', label: 'The following step' }, ...stepOptions.filter(option => option.value !== step.id)]" :disabled="!canEdit || busy" />
                  <details class="flow-more"><summary>More</summary><div>
                    <label class="flow-more-field"><span>Step name</span><input class="flow-step-id" :value="step.id" aria-label="Step name" :disabled="!canEdit || busy" @change="renameStep(draft.nodes, step, $event.target.value.trim())" /></label>
                    <FormControl v-if="isWaiting(step)" v-model="step.variable" label="Save answer as" :disabled="!canEdit || busy" />
                    <FormControl v-model="step.max_visits" type="number" min="1" max="100" label="Repeat limit" placeholder="20" :disabled="!canEdit || busy" /></div></details>
                  <div v-if="step.kind !== 'template'" class="flow-step-buttons"><Button icon="arrow-up" aria-label="Move step up" :disabled="!canEdit || busy || index === (campaign ? 1 : 0)" @click="moveStep(draft.nodes, index, -1)" /><Button icon="arrow-down" aria-label="Move step down" :disabled="!canEdit || busy || index === draft.nodes.length - 1" @click="moveStep(draft.nodes, index, 1)" /><Button icon="trash" aria-label="Remove step" :disabled="!canEdit || busy || draft.nodes.length === 1" @click="removeStep(draft.nodes, index)" /></div>
                </div>
                <p v-if="isWaiting(step) && silenceSummary(step)" class="flow-silence">{{ silenceSummary(step, stepName) }}</p>
                </template>
              </li>
            </ol>
            <div class="flow-add"><FormControl v-model="stepGroup" type="select" label="Step group" :options="['Standard', 'Advanced']" :disabled="!canEdit || busy" @update:model-value="stepKind = $event === 'Advanced' ? 'action' : 'input'" /><FormControl v-model="stepKind" type="select" label="New step" :options="availableStepKinds.filter(item => (item.group || 'Standard') === stepGroup)" :disabled="!canEdit || busy" /><Button label="Add step" icon-left="plus" :disabled="!canEdit || busy || draft.nodes.length >= 30" @click="addStep" /></div>
            <p class="text-sm">Use <code v-pre>{{answer}}</code> in a message to insert an answer, or <code v-pre>{{result.field}}</code> for a business action result. A loop must stop at a question.<template v-if="campaign">&#32;<code v-pre>{{row.body_1}}</code> inserts value 1 of the campaign message.</template></p>
          </fieldset>
          <fieldset class="automation-section"><legend>For the whole flow</legend>
            <div class="grid gap-3 sm:grid-cols-2"><FormControl v-model="draft.settings.quiet_from" type="time" label="No reminders from (optional)" :disabled="!canEdit || busy" /><FormControl v-model="draft.settings.quiet_to" type="time" label="until" :disabled="!canEdit || busy" /></div>
            <FormControl v-if="campaign" v-model="draft.settings.late_text" type="textarea" rows="2" label="Reply to an answer after the flow has ended (optional)" placeholder="Empty: no reply, but the report shows the late answer" maxlength="1000" :disabled="!canEdit || busy" />
          </fieldset>
          <div class="flow-actions"><Button type="submit" label="Save draft" variant="solid" :loading="busy" :disabled="!canEdit || (!dirty && Boolean(draft.name))" />
            <Button v-if="draft.name" label="Publish" :disabled="!canEdit || busy || dirty || draft.problems?.length > 0 || !hasUnpublished(draft)" @click="publish" />
            <Button v-if="draft.name" :label="draft.enabled ? 'Disable' : 'Enable'" :disabled="!canEdit || busy || dirty || !draft.published_version" @click="toggle" />
            <span v-if="draft.name && !dirty && campaign && draft.enabled" class="text-sm" role="status">Ready to choose in a campaign</span>
            <span v-if="dirty" class="text-sm" role="status">Unsaved changes</span></div>
          <div v-if="draft.name" class="automation-section"><h3 class="font-semibold">Recent runs</h3>
            <p v-if="!runs.length" class="text-sm">No runs yet.</p>
            <button v-for="row in runs" :key="row.name" type="button" class="flow-run" @click="showResponses(row)"><span>{{ row.display_name || row.relay_contact || row.destination }}</span><Badge :label="row.outcome || row.status" :theme="row.status === 'Completed' ? 'green' : row.status === 'Cancelled' ? 'gray' : 'blue'" /><small>{{ dateTime(row.creation) }}</small></button>
            <dl v-if="responses" class="flow-responses"><template v-for="item in responses.responses" :key="item.field"><dt>{{ item.question }}</dt><dd>{{ Array.isArray(item.answer) ? item.answer.join(', ') : typeof item.answer === 'object' ? item.answer?.type + (item.answer?.text ? ': ' + item.answer.text : '') : item.answer }}</dd></template><p v-if="!responses.responses.length">No answers collected.</p></dl>
          </div>
        </form>
        <FlowTrial :values="trialValues" />
        </div>
      </div>
    </template>
  </div></section>
</template>

<style scoped>
.flow-toolbar { display:flex; flex-wrap:wrap; gap:12px; align-items:center; justify-content:space-between; }
.flow-list { display:flex; flex-direction:column; gap:8px; }
.flow-list > * { flex-shrink:0; }
.flow-badges { display:flex; flex-wrap:wrap; gap:6px; margin-left:auto; }
.flow-warning { color:var(--relay-warning-ink); background:var(--relay-warning-bg); border-radius:8px; padding:8px 12px; font-size:13px; }
.flow-steps { display:flex; flex-direction:column; gap:12px; margin:0; padding:0; list-style:none; counter-reset:none; }
.flow-step { display:grid; gap:10px; padding:12px; border:1px solid var(--outline-gray-2); border-left:3px solid var(--outline-gray-3); border-radius:8px; background:var(--surface-white); min-width:0; }
.flow-step[data-kind=input],.flow-step[data-kind=template] { border-left-color:#4377b9; }
.flow-step[data-kind=condition] { border-left-color:var(--relay-accent); }
.flow-step[data-kind=action] { border-left-color:#7a5bc2; }
.flow-step[data-kind=end],.flow-step[data-kind=handoff] { border-left-color:#2f8f5b; }
.flow-step-heading { display:flex; align-items:center; gap:8px; flex-wrap:wrap; }
.flow-step-number { display:grid; place-items:center; width:22px; height:22px; border-radius:50%; background:var(--surface-gray-2); font-size:12px; font-weight:600; }
.flow-step-id { font:12px ui-monospace, monospace; padding:6px 8px; border:1px solid var(--outline-gray-2); border-radius:6px; background:var(--surface-gray-1); max-width:180px; }
.flow-step-next { margin-left:auto; font-size:12px; color:var(--ink-gray-6); }
.flow-step-footer { display:flex; flex-wrap:wrap; gap:10px; align-items:end; }
.flow-step-footer > :first-child:not(details) { flex:1 1 220px; }
.flow-step-footer > .flow-step-buttons { margin-left:auto; }
.flow-column { display:grid; gap:20px; min-width:0; }
.flow-start { font-size:13px; color:var(--ink-gray-7); padding:10px 12px; border-radius:8px; background:var(--surface-gray-1); }
.flow-silence { font-size:12px; color:var(--ink-gray-6); }
.flow-warning ul { margin:4px 0 0; padding-left:18px; list-style:disc; }
.flow-more { font-size:12px; color:var(--ink-gray-6); }
.flow-more[open] { flex:1 1 100%; order:3; }
.flow-more summary { min-height:32px; display:flex; align-items:center; cursor:pointer; text-decoration:underline; }
.flow-more > div { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,150px),1fr)); gap:10px; align-items:end; }
.flow-more-field { display:grid; gap:6px; }
.flow-step-buttons { display:flex; gap:6px; }
.flow-types { display:flex; flex-wrap:wrap; gap:6px; }
.flow-add { display:flex; gap:10px; align-items:end; flex-wrap:wrap; }
.flow-actions { display:flex; flex-wrap:wrap; gap:10px; align-items:center; }
.flow-run { display:flex; align-items:center; gap:8px; width:100%; text-align:left; padding:8px 0; border-bottom:1px solid var(--outline-gray-2); }
.flow-run small { margin-left:auto; color:var(--ink-gray-6); }
.flow-responses { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1fr); gap:6px 12px; font-size:13px; }
.flow-responses dt { color:var(--ink-gray-6); }
.flow-code :deep(textarea) { font:12px ui-monospace, monospace; }
@media(max-width:900px) {
  .flow-detail-open > .flow-list { display:none; }
}
</style>
