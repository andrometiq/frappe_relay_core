import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { navAllowed } from '../src/services/navigation.js'

const read = path => readFile(new URL('../src/' + path, import.meta.url), 'utf8')
const skills = { name: 'Skills', ai: true, skills: true }
const manager = { enabled_channels: ['WhatsApp'], manage: true, skills: true }

test('the AI skills page shows only while AI features are on', () => {
  assert.equal(navAllowed(skills, { ...manager, ai: false }), false)
  assert.equal(navAllowed(skills, { ...manager, ai: true }), true)
  assert.equal(navAllowed({ name: 'Business events', business_events: true }, { ...manager, ai: false, business_events: true }), true)
})

test('the sidebar AI skills item carries the AI gate', async () => {
  assert.match(await read('SiteApp.vue'), /name: 'Skills'[^}]*ai: true/)
})

test('conversation summary and ticket AI controls follow the AI flag', async () => {
  const messages = await read('components/ConnectedMessages.vue')
  assert.match(messages, /<ConversationSummary v-if="[^"]*capabilities\.ai"/)
  const tickets = await read('components/TicketsWorkspace.vue')
  assert.match(tickets, /<TicketPanel [^>]*:ai-enabled="aiEnabled"/)
  const panel = await read('components/tickets/TicketPanel.vue')
  assert.match(panel, /const aiShown = computed\(\(\) => Boolean\(props\.aiEnabled && props\.ticket\.conversation_key/)
  assert.match(panel, /<TicketDetails [^>]*:ai-shown="aiShown"/)
  assert.match(await read('components/tickets/TicketDetails.vue'), /<section v-if="aiShown" aria-label="AI in this chat">/)
})

test('only a System Manager sees the AI switch in Settings', async () => {
  const settings = await read('components/SiteSettings.vue')
  assert.match(settings, /<ToggleSwitch v-if="config\.can_switch_ai"/)
  assert.match(settings, /\{ key: 'ai', label: 'AI features'/)
})


test('knowledge and events pages stay while AI is off; skills still require AI', async () => {
  const app = await read('SiteApp.vue')
  for (const [name, gate] of [['Knowledge', 'knowledge'], ['Persona', 'persona'], ['Events', 'events']]) {
    assert.match(app, new RegExp("name: '" + name + "'[^}]*" + gate + ': true'))
    assert.doesNotMatch(app, new RegExp("name: '" + name + "'[^}]*ai: true"))
    assert.equal(navAllowed({ name, [gate]: true }, { ...manager, ai: false, [gate]: true }), true)
    assert.equal(navAllowed({ name, [gate]: true }, { ...manager, ai: true, [gate]: false }), false)
  }
  const content = await read('components/AIContentWorkspace.vue')
  assert.match(content, /Boolean\(capabilities.value\[props.kind\]\)/)
  assert.match(content, /if \(!allowed.value\)/)
  assert.match(content, /ai.knowledge/)
  assert.match(content, /ai.events/)
  assert.match(content, /ai.persona/)
  assert.match(content, /v-model="draft.persona_name" label="Persona name"/)
  const editor = await read('components/AutomationWorkspace.vue')
  assert.match(editor, /capabilities.value.ai && capabilities.value.skills/)
  assert.match(editor, /Configured reports/)
  assert.doesNotMatch(editor, /label="Memory and rules"/)
})

test('flow picker and existing AI step controls follow live capabilities without dropping nodes', async () => {
  const Vue = await import('vue')
  const { compile } = await import('@vue/compiler-dom')
  const { renderToString } = await import('vue/server-renderer')
  const editor = await import('../src/services/flowEditor.js')
  const source = await read('components/FlowsWorkspace.vue')
  const template = source.match(/<ol class="flow-steps">[\s\S]*?<\/ol>/)[0]
    + source.match(/<div class="flow-add">[^\n]+/)[0]
  const render = new Function('Vue', compile(template, { prefixIdentifiers: true }).code)(Vue)
  const capabilities = Vue.ref({ flows: true, manage: true, ai: true })
  const draft = Vue.ref({ nodes: [{ ...editor.newStep('ai_skill', []), ai_skill: 'Local support' }] })
  const stepKind = Vue.ref('ai_skill'), campaign = Vue.ref(false), opened = Vue.ref(0)
  const availableStepKinds = new Function('computed', 'STEP_KINDS', 'capabilities', 'campaign',
    source.match(/const availableStepKinds = [^\n]+/)[0] + '; return availableStepKinds')(
      Vue.computed, editor.STEP_KINDS, capabilities, campaign)
  const addStep = new Function('availableStepKinds', 'draft', 'stepKind', 'newStep', 'campaign', 'opened',
    source.match(/function addStep\(\) \{[\s\S]*?\n\}/)[0] + '; return addStep')(
      availableStepKinds, draft, stepKind, editor.newStep, campaign, opened)
  const { isWaiting, stepSummary, stepTitle } = await import('../src/services/flowWaiting.js')
  const view = { ...editor, campaign, isWaiting, opened, stepSummary, stepTitle, stepName: id => id, problemsOf: () => [], nextText: index => editor.nextLabel(draft.value.nodes, index), otherSteps: () => [], templates: [], capabilities, draft, stepKind, availableStepKinds, addStep,
    stepGroup: 'Standard', canEdit: true, busy: false, stepOptions: [], stepReference: () => ({ label: 'AI skill' }) }
  const FormControl = { props: ['label', 'options'], setup: props => () => Vue.h('label', [props.label,
    ...(props.options || []).map(option => Vue.h('option', option.label || option))]) }
  const app = Vue.createSSRApp({ render, setup: () => view, components: {
    FormControl, RemoteLinkField: { setup: () => () => Vue.h('input', { 'aria-label': 'AI skill' }) },
    Button: { props: ['label'], setup: props => () => Vue.h('button', props.label) },
  } })
  assert.match(await renderToString(app), /Run AI skill/)
  assert.match(await renderToString(app), /After the skill completes/)
  for (const ai of [false, undefined]) {
    capabilities.value.ai = ai
    const html = await renderToString(app)
    assert.doesNotMatch(html, /Run AI skill|After the skill completes|aria-label="AI skill"|Repeat limit/)
    assert.match(html, /Ask a question/)
    assert.match(html, /AI features are turned off/)
    addStep() // A stale selection cannot add AI after the switch is turned off.
    assert.equal(draft.value.nodes.length, 1)
    assert.equal(draft.value.nodes[0].ai_skill, 'Local support')
  }
  capabilities.value.ai = true
  addStep()
  assert.equal(draft.value.nodes.length, 2)
  assert.match(await renderToString(app), /After the skill completes/)
})
