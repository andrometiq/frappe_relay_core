import test from 'node:test'
import assert from 'node:assert/strict'
import { cleanSettings, cleanWaiting, duration, isCampaignFlow, links, newReminder, newTemplateStep, silenceSummary, stepTitle } from '../src/services/flowWaiting.js'
import { cleanStep, flowValues, newStep, removeStep, renameStep } from '../src/services/flowEditor.js'
import { messageTypes } from '../src/services/campaignProgress.js'

test('waiting times read like speech', () => {
  assert.deepEqual([0, 60, 1800, 3600, 9000, 86400, 90000].map(duration), ['a moment', '1 minute', '30 minutes', '1 hour', '2 hours 30 minutes', '1 day', '1 day 1 hour'])
})

test('a campaign flow starts with the template answer and always has a time limit', () => {
  const step = newTemplateStep()
  assert.equal(isCampaignFlow([step]), true)
  assert.equal(isCampaignFlow([newStep('input', [])]), false)
  assert.equal(isCampaignFlow([]), false)
  assert.equal(step.timeout.outcome, 'No answer')
})

test('a new reminder is a template before the person wrote, a text later, and repeats the last delay', () => {
  const first = newReminder(newTemplateStep(), true)
  assert.deepEqual(first, { after: 30, unit: 'minutes', template: { name: '', language: '', values: {} } })
  assert.deepEqual(newReminder({ kind: 'input', reminders: [{ after: 2, unit: 'hours', text: 'x' }] }, true), { after: 2, unit: 'hours', text: '' })
  assert.equal('text' in newReminder({ kind: 'input' }, false), true)
})

test('saved waiting settings hold numbers, one way out, and no empty parts', () => {
  const step = { id: 'a', kind: 'input', reminders: [{ after: '30', unit: 'minutes', text: 'Hello?' }, { after: '1', unit: 'hours', template: { name: 't', language: 'en', values: { 1: ' ', 2: '{{row.body_1}}' } } }],
    timeout: { after: '2', unit: 'hours', next: 'b', outcome: 'left over' }, wrong: { limit: '3', outcome: ' Unclear ' }, outcome: 'x' }
  assert.deepEqual(cleanWaiting(step), { id: 'a', kind: 'input', reminders: [{ after: 30, unit: 'minutes', text: 'Hello?' }, { after: 1, unit: 'hours', template: { name: 't', language: 'en', values: { 2: '{{row.body_1}}' } } }],
    timeout: { after: 2, unit: 'hours', next: 'b' }, wrong: { limit: 3, outcome: 'Unclear' } })
  assert.deepEqual(cleanWaiting({ id: 'r', kind: 'reply', text: 'Hi', reminders: [], timeout: { after: 1 }, wrong: {} }), { id: 'r', kind: 'reply', text: 'Hi' })
  assert.deepEqual(cleanWaiting({ id: 'e', kind: 'end', text: '', outcome: 'Done' }), { id: 'e', kind: 'end', text: '', outcome: 'Done' })
  assert.deepEqual(cleanSettings({ quiet_from: '21:00', quiet_to: '08:00', late_text: '  ', other: 1 }), { quiet_from: '21:00', quiet_to: '08:00' })
})

test('a step without the new settings is saved exactly as before', () => {
  assert.deepEqual(cleanStep({ id: 'a', kind: 'input', text: 'Name?', variable: 'name', input_type: 'text' }), { id: 'a', kind: 'input', text: 'Name?', variable: 'name', input_type: 'text' })
  assert.deepEqual(flowValues({ title: 'A', nodes: [{ id: 'e', kind: 'end', text: '' }] }).nodes, [{ id: 'e', kind: 'end', text: '' }])
})

test('renaming and removing a step follow its buttons and limits', () => {
  const steps = [{ id: 'answer', kind: 'template', choices: [{ label: 'Yes', next: 'done' }, { label: 'No', next: 'why' }], timeout: { after: 1, unit: 'hours', next: 'done' } },
    { id: 'why', kind: 'input', wrong: { limit: 2, next: 'done' } }, { id: 'done', kind: 'end' }]
  assert.equal(links(steps[0]).length, 3)
  const renamed = structuredClone(steps), result = renameStep(renamed, renamed[2], 'finish') || renamed
  const after = Array.isArray(result) ? result : renamed
  assert.deepEqual([after[0].choices[0].next, after[0].timeout.next, after[1].wrong.next], ['finish', 'finish', 'finish'])
  const removed = structuredClone(steps)
  removeStep(removed, 2)
  assert.equal(removed.length, 2)
  assert.equal(JSON.stringify(removed).includes('"done"'), false)
})

test('the silence sentence and the step title say what happens', () => {
  const step = { reminders: [{ after: 30, unit: 'minutes' }, { after: 1, unit: 'hours' }], timeout: { after: 1, unit: 'hours', outcome: 'Accepted by silence' } }
  assert.equal(silenceSummary(step), 'No answer: 2 reminders (after 30 minutes, then 1 hour); after another 1 hour end as “Accepted by silence”')
  assert.equal(silenceSummary({ timeout: { after: 1, unit: 'days', next: 'b' } }, () => '2. Help'), 'No answer: after 1 day go to 2. Help')
  assert.equal(silenceSummary({}), '')
  assert.equal(stepTitle({ kind: 'end', outcome: 'Confirmed' }, 1), '2. End: Confirmed')
  assert.equal(stepTitle({ kind: 'input', text: 'x'.repeat(60) }, 0).length, 45)
})

test('the campaign type Message flow shows only where the channel offers it', () => {
  const types = flows => messageTypes([], flows).map(row => row.value)
  assert.equal(types(true).includes('flow'), true)
  assert.equal(types(false).includes('flow'), false)
  assert.equal(messageTypes([]).some(row => row.value === 'flow'), false)
})

test('a collapsed step says where it leads, what silence does and what is missing', async () => {
  const { cleanSettings, outcomes, resultTheme, sinceStart, stepGap, stepNamed, stepSummary, templateTexts, withNumber } = await import('../src/services/flowWaiting.js')
  const ask = { id: 'answer', kind: 'template', choices: [{ label: 'Yes', next: 'ok' }, { label: 'No', next: 'why' }], reminders: [{ after: 2, unit: 'hours', text: 'a' }, { after: 3, unit: 'hours', text: 'b' }], timeout: { after: 19, unit: 'hours', outcome: 'Accepted by silence' } }
  const end = { id: 'ok', kind: 'end', text: 'Thank you', outcome: 'Confirmed' }, name = id => ({ ok: 2, why: 3 })[id]
  assert.equal(stepSummary(ask, name), 'Yes → 2   No → 3 · 2 reminders, then “Accepted by silence”')
  assert.equal(stepSummary(end), 'Thank you')
  assert.deepEqual([sinceStart(ask, 0), sinceStart(ask, 1), sinceStart(ask, 2)], ['2 hours', '5 hours', '1 day'])
  assert.equal(stepGap(ask), '')
  assert.equal(stepGap({ ...ask, choices: [{ label: 'Yes', next: '' }] }), 'Choose where Yes leads.')
  assert.equal(stepGap({ ...ask, timeout: { after: 1, unit: 'hours', outcome: ' ' } }), 'Say what happens when nobody answers.')
  assert.equal(stepNamed('Step ok: wrong', [ask, end]), 1); assert.equal(stepNamed('Reminder 2 of step answer goes', [ask, end]), 0); assert.equal(stepNamed('Not permitted', [ask, end]), -1)
  assert.equal(withNumber('Reminder 2 of step answer goes', [ask, end]), 'Reminder 2 of step 1 goes')
  assert.deepEqual(outcomes([ask, end, end]), ['Accepted by silence', 'Confirmed'])
  assert.deepEqual([resultTheme('Confirmed', { Confirmed: 'green' }), resultTheme('Confirmed'), resultTheme('Waiting')], ['green', 'gray', 'blue'])
  assert.deepEqual(cleanSettings({ colors: { A: 'gray', B: 'red' } }), { colors: { B: 'red' } }); assert.deepEqual(cleanSettings({ colors: { A: 'gray' } }), {})
  assert.deepEqual(templateTexts([{ name: 'a', language: 'en', components: [{ type: 'BODY', text: 'Hi' }, { type: 'BUTTONS', buttons: [{ type: 'QUICK_REPLY', text: 'Yes' }, { type: 'URL', text: 'Go' }] }] }]), { 'a|en': { text: 'Hi', buttons: ['Yes'] } })
})
