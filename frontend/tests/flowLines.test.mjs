import test from 'node:test'
import assert from 'node:assert/strict'
import { addEnd, addToLine, attentionTicks, canMove, flowLines, lineSummary, moveInLine, plainTitle, problemLine, stepChoices, takeOut, waitSummary, withButtons , plainProblem, used } from '../src/services/flowLines.js'
import { flowValues, newStep } from '../src/services/flowEditor.js'

const template = { name: 'balance_reminder', language: 'en', values: {} }
const balance = () => [
  { id: 'answer', kind: 'template', text: '', variable: 'answer', error_text: 'Please select one of the given options.', choices: [{ label: 'Yes', next: 'confirmed' }, { label: 'No', next: 'reason' }],
    reminders: [{ after: 30, unit: 'minutes', template }, { after: 1, unit: 'hours', template }], timeout: { after: 1, unit: 'hours', outcome: 'Accepted by silence' } },
  { id: 'confirmed', kind: 'end', text: 'Thank you for confirming your balance.', outcome: 'Confirmed' },
  { id: 'reason', kind: 'input', text: 'Please tell us why the balance is not correct.', variable: 'reason', input_type: 'choice', choices: ['A', 'B', 'C', 'D', 'E'],
    reminders: [{ after: 30, unit: 'minutes', text: 'Please choose' }], timeout: { after: 1, unit: 'hours', outcome: 'Not confirmed' } },
  { id: 'thanks', kind: 'end', text: 'Thank you. Our accounts team will check this.', outcome: 'Not confirmed' }]
const line = (nodes, label) => flowLines(nodes).find(item => item.label === label)
const says = (nodes, label) => lineSummary(line(nodes, label), nodes)

test('a campaign flow reads as the lines of the drawing', () => {
  const nodes = balance()
  assert.deepEqual(flowLines(nodes).map(item => item.label), ['Yes', 'No', 'No answer', 'Other text'])
  assert.deepEqual(says(nodes, 'Yes'), { text: '“Thank you for confirming your balance.”', more: '', result: 'Confirmed', quiet: '' })
  assert.deepEqual(says(nodes, 'No'), { text: '“Please tell us why the balance is not correct.”', more: '5 reasons to choose from, then a thank you', result: 'Not confirmed', quiet: '' })
  assert.deepEqual(says(nodes, 'No answer'), { text: 'Reminder after 30 minutes, another 1 hour later.', more: 'After 1 more hour we stop waiting.', result: 'Accepted by silence', quiet: '' })
  assert.deepEqual(says(nodes, 'Other text'), { text: '“Please select one of the given options.”', more: '', result: '', quiet: 'keeps waiting' })
  assert.equal(waitSummary(nodes[2], nodes), 'No reason chosen: 1 reminder, then “Not confirmed”')
  assert.equal(plainTitle('balance_statement'), 'Balance statement')
})

test('opting out, an open button, a branch and a silence that goes on have their own words', () => {
  const nodes = balance()
  nodes[0].choices.push({ label: 'Stop', next: 'STOP' }, { label: 'Later', next: '' })
  nodes[0].timeout = { after: 2, unit: 'days', next: 'thanks' }; nodes[0].reminders = []; nodes[0].wrong = { limit: 3, outcome: 'Unclear answer' }
  assert.equal(says(nodes, 'Stop').result, 'Opted out'); assert.equal(says(nodes, 'Later').open, true)
  assert.deepEqual(says(nodes, 'No answer'), { text: 'After 2 days we stop waiting.', more: '', result: 'Not confirmed', quiet: '' })
  assert.deepEqual([says(nodes, 'Other text').more, says(nodes, 'Other text').result], ['After 3 wrong answers we stop asking.', 'Unclear answer'])
  nodes.push({ id: 'split', kind: 'condition', variable: 'reason', operator: 'eq', value: 'A', then: 'thanks', otherwise: 'confirmed' }); nodes[2].next = 'split'
  assert.equal(says(nodes, 'No').result, ''); assert.match(says(nodes, 'No').more, /then it depends on the answer$/)
})

test('a chat flow has one numbered line for every step', () => {
  const nodes = [{ id: 'a', kind: 'input', text: 'Name?', input_type: 'text' }, { id: 'b', kind: 'wait', text: '', seconds: 60 }, { id: 'c', kind: 'handoff', text: 'One moment' }]
  assert.deepEqual(flowLines(nodes).map(item => item.label), ['1. We ask', '2. Wait', '3. Hand over'])
  assert.deepEqual(flowLines(nodes).map(item => lineSummary(item, nodes).text), ['“Name?”', 'We wait 1 minute', '“One moment”'])
  assert.deepEqual(stepChoices(nodes).map(row => row.label), ['1. Name?', '2. Wait', '3. One moment'])
  assert.deepEqual(stepChoices(balance()).map(row => row.value), ['confirmed', 'reason', 'thanks'])
})

test('a step is added before the last message, moved and taken out without changing the other lines', () => {
  const nodes = balance(), before = JSON.stringify(says(nodes, 'Yes'))
  const reply = addToLine(nodes, line(nodes, 'No'), { ...newStep('reply', nodes), text: 'We look into it.' })
  assert.deepEqual(line(nodes, 'No').steps.map(step => step.id), ['reason', reply.id, 'thanks'])
  const ticket = addToLine(nodes, line(nodes, 'No'), { ...newStep('ticket', nodes), text: 'Balance' })
  const steps = () => line(nodes, 'No').steps
  assert.equal(canMove(steps(), ticket, 1), false, 'Nothing goes after the last message')
  moveInLine(nodes, steps(), ticket, -1)
  assert.deepEqual(steps().map(step => step.id), ['reason', ticket.id, reply.id, 'thanks'])
  moveInLine(nodes, steps(), nodes.find(step => step.id === 'reason'), 1)
  assert.deepEqual([nodes[0].choices[1].next, ...steps().map(step => step.id)], [ticket.id, ticket.id, 'reason', reply.id, 'thanks'])
  takeOut(nodes, steps()[0]); takeOut(nodes, steps()[1])
  assert.deepEqual(steps().map(step => step.id), ['reason', 'thanks'])
  assert.equal(JSON.stringify(says(nodes, 'Yes')), before)
})

test('a branch gets two ends, an open button and no answer get their first step', () => {
  const nodes = balance()
  const split = addToLine(nodes, line(nodes, 'Yes'), newStep('condition', nodes))
  assert.deepEqual([nodes[0].choices[0].next, split.then], [split.id, 'confirmed']); assert.notEqual(split.otherwise, '')
  nodes[0].choices.push({ label: 'Later', next: '' })
  const end = addEnd(nodes, nodes[0].choices[2], 'Later')
  assert.deepEqual([nodes[0].choices[2].next, end.outcome], [end.id, 'Later'])
  const handoff = addToLine(nodes, line(nodes, 'No answer'), { ...newStep('reply', nodes), text: '', template })
  assert.equal(nodes[0].timeout.next, handoff.id); assert.equal('outcome' in nodes[0].timeout, false)
  assert.equal(says(nodes, 'No answer').result, 'Accepted by silence')
})

test('errors stand on their line and the ticks follow the colours', () => {
  const nodes = balance(), lines = flowLines(nodes), at = problem => problemLine(problem, lines)
  assert.equal(at({ step: 'answer', part: 'buttons', button: 'No' }), 'button:1')
  assert.equal(at({ step: 'answer', part: 'reminder', number: 1 }), 'silence'); assert.equal(at({ step: 'answer', part: 'text' }), 'other')
  assert.equal(at({ step: 'thanks', part: 'text' }), 'button:1'); assert.equal(at({ step: '', part: 'template' }), '')
  const ticks = Object.fromEntries(attentionTicks(nodes, { colors: { 'Not confirmed': 'orange' }, attention: { 'Not delivered': false } }).map(row => [row.name, row.attention]))
  assert.deepEqual([ticks.Confirmed, ticks['Not confirmed'], ticks['Answered late'], ticks['Wrote a message'], ticks['Not delivered'], ticks['Opted out']], [false, true, true, true, false, false])
  const saved = flowValues({ title: 'A', nodes, template_name: 't', language: 'en', settings: { attention: { 'Not delivered': false, 'Wrote a message': false, Gone: true } } })
  assert.deepEqual([saved.settings, saved.template_name], [{ attention: { 'Not delivered': false, 'Wrote a message': false } }, 't'])
})

test('another message keeps the steps of the buttons with the same text', () => {
  assert.deepEqual(withButtons(balance()[0].choices, ['yes', 'Not correct']), [{ label: 'yes', next: 'confirmed' }, { label: 'Not correct', next: '' }])
})

test('steps that no button reaches any more are left out', () => {
  const nodes = [{ id: 'start', kind: 'template', choices: [{ label: 'Ask me', next: 'why' }], timeout: { next: 'silent' } }, { id: 'yes', kind: 'end' },
    { id: 'why', kind: 'input', choices: [{ label: 'Price', next: 'no' }] }, { id: 'no', kind: 'end' }, { id: 'silent', kind: 'end' }]
  assert.deepEqual(used(nodes).map(step => step.id), ['start', 'why', 'no', 'silent'])
})

test('a refused template is named in plain words', () => {
  assert.equal(plainProblem('Template balance_reminder has a document header, but the campaign template has none of that kind'), '“Balance reminder” needs a PDF, but this message sends none. Choose another message here.')
  assert.equal(plainProblem('Template size_poll is not approved'), '“Size poll” is not approved')
})
