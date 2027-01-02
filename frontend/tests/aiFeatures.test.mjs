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
  assert.match(tickets, /<TicketPage [^>]*:ai-enabled="aiEnabled"/)
  const panel = await read('components/tickets/TicketPage.vue')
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

test('an AI step is offered only with AI, and one that is there already stays', async () => {
  const { computed, reactive } = await import('vue')
  const { STEP_KINDS, newStep } = await import('../src/services/flowEditor.js')
  const editor = await read('components/flows/FlowEditor.vue'), step = await read('components/flows/FlowStep.vue')
  const props = reactive({ ai: true, flow: { campaign: false, nodes: [{ ...newStep('ai_skill', []), ai_skill: 'Local support' }] } })
  const kinds = new Function('computed', 'STEP_KINDS', 'props', editor.match(/const kinds = [^\n]+/)[0] + '; return kinds')(computed, STEP_KINDS, props)
  const offered = () => kinds.value.map(row => row.value)
  assert.ok(offered().includes('ai_skill'))
  for (const ai of [false, undefined]) {
    props.ai = ai
    assert.ok(!offered().includes('ai_skill') && offered().includes('input'))
    assert.equal(props.flow.nodes[0].ai_skill, 'Local support')
  }
  Object.assign(props, { ai: true, flow: { campaign: true } })
  assert.ok(!offered().includes('ai_skill'), 'A campaign never answers with AI')
  assert.match(step, /AI features are turned off/)
})
