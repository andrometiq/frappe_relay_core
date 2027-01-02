// The steps of a flow as the lines a person reads: what follows each button, no answer and other text.
// A line holds its steps in order. Steps are the objects of the draft, so a field that changes one changes the draft.
import { DEFAULT_WRONG, duration, isCampaignFlow, links, outcomes, seconds, stepGap } from './flowWaiting.js'
import { newStep } from './flowEditor.js'

export const STOP = 'STOP'
const ENDS = ['end', 'handoff']
export const isLast = step => ENDS.includes(step.kind) || step.kind === 'ai_skill' && step.on_reply === 'Stop'
const find = (nodes, id) => nodes.find(step => step.id === id)
export function following(nodes, step) {
  if (isLast(step) || ['condition', 'template'].includes(step.kind)) return null
  return step.next ? find(nodes, step.next) || null : nodes[nodes.indexOf(step) + 1] || null
}
// The steps from `id` on, until the flow ends or divides.
export function chain(nodes, id) {
  const found = []
  for (let step = find(nodes, id); step && step.kind !== 'template' && !found.includes(step); step = following(nodes, step)) found.push(step)
  return found
}

// The steps that a customer can still reach from the first one.
export function used(nodes) {
  const mentions = value => typeof value === 'string' ? [value] : value && typeof value === 'object' ? Object.values(value).flatMap(mentions) : []
  const kept = new Set(nodes.slice(0, 1))
  for (const step of kept) for (const name of mentions({ ...step, id: '' })) { const next = find(nodes, name); if (next) kept.add(next) }
  return nodes.filter(step => kept.has(step))
}
export function flowLines(nodes) {
  const single = (step, index) => ({ key: 'step:' + step.id, kind: 'step', label: (isCampaignFlow(nodes) ? '' : `${index + 1}. `) + stepWord(step), steps: [step], first: step })
  if (!isCampaignFlow(nodes)) return nodes.map(single)
  const [first] = nodes
  const lines = [
    ...first.choices.map((row, index) => ({ key: 'button:' + index, kind: 'button', label: row.label, row, steps: chain(nodes, row.next) })),
    { key: 'silence', kind: 'silence', label: 'No answer', first, steps: chain(nodes, first.timeout?.next) },
    { key: 'other', kind: 'other', label: 'Other text', first, steps: chain(nodes, first.wrong?.next) },
  ]
  const shown = new Set([first, ...lines.flatMap(line => line.steps)])
  return [...lines, ...nodes.map((step, index) => shown.has(step) ? null : single(step, index)).filter(Boolean)]
}

const WORDS = { input: 'We ask', reply: 'We say', condition: 'Depends', action: 'Action', wait: 'Wait', ai_skill: 'AI skill', assign: 'Assign', handoff: 'Hand over', end: 'End', ticket: 'Ticket', topic: 'Topic' }
export const stepWord = step => WORDS[step.kind] || step.kind
const squeeze = text => String(text || '').replace(/\s+/g, ' ').trim()
const quoted = text => `“${squeeze(text)}”`
// A template name as people say it: balance_statement is "Balance statement".
export function plainTitle(name) {
  const text = squeeze(String(name || '').replaceAll('_', ' '))
  return text && text[0].toUpperCase() + text.slice(1)
}
// A step in a list of steps, by what it says.
export function stepName(step, index) {
  const text = squeeze(step.text || step.title || plainTitle(step.template?.name) || step.outcome)
  const short = text.length > 48 ? text.slice(0, 47) + '…' : text
  return `${index === undefined ? '' : index + 1 + '. '}${short || stepWord(step)}${ENDS.includes(step.kind) && step.outcome && step.outcome !== short ? ` (${step.outcome})` : ''}`
}
export function stepChoices(nodes) {
  const campaign = isCampaignFlow(nodes)
  return nodes.map((step, index) => ({ value: step.id, label: stepName(step, campaign ? undefined : index) })).filter((_, index) => !campaign || index)
}

export const isReason = step => /\b(why|reason)\b/i.test(step.text || '') || /^reason/.test(step.variable || '')
const choiceWord = step => `${step.choices?.length || 0} ${isReason(step) ? 'reason' : 'answer'}${step.choices?.length === 1 ? '' : 's'} to choose from`
const TYPES = { text: 'They write a text', number: 'They write a number', email: 'They write an email address', date: 'They write a date', content: 'They send a message or a file' }
function said(step) {
  if (step.template?.name) return `The message ${quoted(plainTitle(step.template.name))}`
  return squeeze(step.text) ? quoted(step.text) : ''
}
const DOES = { ticket: 'A ticket is made', topic: 'A topic is saved', assign: 'The chat is assigned', ai_skill: 'AI answers', action: 'A business action runs', handoff: 'A colleague takes over' }
const LATER = { ticket: 'a ticket', topic: 'a saved topic', assign: 'the chat is assigned', ai_skill: 'an answer of the AI', action: 'a business action', handoff: 'a colleague takes over', condition: 'it depends on the answer' }
const wait = step => `We wait ${duration(Number(step.seconds || 0))}`
function laterPart(step) {
  if (LATER[step.kind]) return 'then ' + LATER[step.kind]
  if (step.kind === 'wait') return `then we wait ${duration(Number(step.seconds || 0))}`
  if (step.kind === 'input') return squeeze(step.text) ? `then we ask ${quoted(step.text)}` : 'then a question'
  return !said(step) ? '' : /\bthank/i.test(step.text || '') ? 'then a thank you' : 'then a message'
}
const upper = text => text && text[0].toUpperCase() + text.slice(1)

// What a line says when it is closed: { text, more, result, quiet }. `result` is its word in the report.
export function lineSummary(line, nodes) {
  if (line.kind === 'silence') return silenceLine(line.first, nodes)
  if (line.kind === 'other') return { text: quoted(line.first.error_text || DEFAULT_WRONG), more: line.first.wrong ? `After ${line.first.wrong.limit} wrong answers we stop asking.` : '',
    result: line.first.wrong ? targetResult(line.first.wrong, nodes) : '', quiet: line.first.wrong ? '' : 'keeps waiting' }
  if (line.kind === 'button' && line.row.next === STOP) return { text: 'No more campaigns go to this number.', more: '', result: 'Opted out' }
  const [step, ...later] = line.steps
  if (!step) return { text: '', more: '', result: '', open: true }
  const text = step.kind === 'condition' ? conditionText(step, nodes) : step.kind === 'wait' ? wait(step) : said(step) || (step.kind === 'end' ? 'No reply, only shown in the report' : DOES[step.kind] || 'Nothing written yet')
  const own = step.kind === 'input' ? ['choice', 'multi_choice'].includes(step.input_type) ? choiceWord(step) : TYPES[step.input_type] : said(step) && DOES[step.kind] || ''
  const parts = [own, ...(line.kind === 'step' ? [] : later.map(laterPart))].filter(Boolean)
  return { text, more: upper(parts.join(', ')), result: stepsResult(line.steps), quiet: '' }
}
export function stepsResult(steps) {
  const last = steps.at(-1)
  return last && ENDS.includes(last.kind) ? squeeze(last.outcome) || (last.kind === 'handoff' ? 'Handed over' : '') : ''
}
export const targetResult = (target, nodes) => target.next ? stepsResult(chain(nodes, target.next)) : squeeze(target.outcome)
const CHECKS = { eq: 'is', ne: 'is not', contains: 'contains', gt: 'is more than', gte: 'is at least', lt: 'is less than', lte: 'is at most', is_set: 'has a value' }
function conditionText(step, nodes) {
  const name = id => find(nodes, id) ? stepName(find(nodes, id)) : '…'
  return `If ${step.variable || '…'} ${CHECKS[step.operator]}${step.operator === 'is_set' ? '' : ' ' + (step.value || '…')}: ${name(step.then)}. Else: ${name(step.otherwise)}.`
}
function silenceLine(step, nodes) {
  const reminders = step.reminders || [], [one, ...rest] = reminders
  const text = one ? `Reminder after ${duration(seconds(one))}${rest.map(row => `, another ${duration(seconds(row))} later`).join('')}.` : ''
  const stop = step.timeout ? `After ${duration(seconds(step.timeout))}${one ? ' more' : ''} we stop waiting.`.replace(/^After (\d+) (\w+) more/, 'After $1 more $2') : ''
  return { text: text || stop || 'We keep waiting.', more: text ? stop : '', result: step.timeout ? targetResult(step.timeout, nodes) : '', quiet: step.timeout ? '' : 'keeps waiting' }
}
// The line under an open question: "No reason chosen: 1 reminder, then “Not confirmed”".
export function waitSummary(step, nodes) {
  const count = (step.reminders || []).length, result = step.timeout && targetResult(step.timeout, nodes)
  const parts = [count ? `${count} reminder${count === 1 ? '' : 's'}` : '', step.timeout ? `${count ? 'then ' : ''}${result ? quoted(result) : 'the next step'}` : count ? '' : 'we keep waiting'].filter(Boolean)
  return `${isReason(step) && step.input_type === 'choice' ? 'No reason chosen' : 'No answer'}: ${parts.join(', ')}`
}

// Every step names its next one, so that a step can move without changing what follows the others.
function settle(nodes) {
  nodes.forEach((step, index) => { if (!isLast(step) && !['condition', 'template'].includes(step.kind) && !step.next && nodes[index + 1]) step.next = nodes[index + 1].id })
}
const holders = (nodes, id) => nodes.flatMap(step => links(step)).filter(([holder, key]) => holder[key] === id)
function endStep(nodes, outcome) { return { ...newStep('end', nodes), outcome } }

// A new end for a button or a time limit that leads nowhere yet.
export function addEnd(nodes, holder, outcome) {
  settle(nodes)
  const step = endStep(nodes, outcome)
  nodes.push(step)
  holder.next = step.id
  delete holder.outcome
  return nodes.at(-1)
}
// Put a step into a line, before its last message. Without a line it goes to the end, as in a chat flow.
export function addToLine(nodes, line, step) {
  if (!line) { nodes.push(step); return nodes.at(-1) }
  settle(nodes)
  const holder = line.row || line.first?.[line.kind === 'silence' ? 'timeout' : 'wrong'] || {}
  let last = line.steps.at(-1), before = line.steps.at(-2)
  if (last && !isLast(last) && last.kind !== 'condition') { before = last; last = null }
  if (!last) { const end = endStep(nodes, line.kind === 'button' ? line.label : holder.outcome || 'Finished'); nodes.push(end); last = nodes.at(-1) }
  nodes.splice(nodes.indexOf(last), 0, step)
  const added = nodes[nodes.indexOf(last) - 1]
  if (before) before.next = added.id
  else { holder.next = added.id; delete holder.outcome }
  if (ENDS.includes(added.kind)) return added
  if (added.kind === 'condition') { added.then = last.id; const other = endStep(nodes, 'Other'); nodes.push(other); added.otherwise = other.id } else added.next = last.id
  return added
}
// Take a step out: whatever led to it goes on with the step after it.
export function takeOut(nodes, step) {
  settle(nodes)
  const next = following(nodes, step)?.id || ''
  for (const [holder, key] of holders(nodes, step.id)) holder[key] = next
  nodes.splice(nodes.indexOf(step), 1)
  for (const other of nodes) if (other.next === '') delete other.next
}
const movable = step => step && !isLast(step) && step.kind !== 'condition'
export const canMove = (steps, step, delta) => movable(step) && movable(steps[steps.indexOf(step) + delta])
// Change places with the step before or after it in the same line.
export function moveInLine(nodes, steps, step, delta) {
  if (!canMove(steps, step, delta)) return
  settle(nodes)
  const at = steps.indexOf(step), [one, two] = delta > 0 ? [step, steps[at + 1]] : [steps[at - 1], step]
  for (const [holder, key] of holders(nodes, one.id)) if (holder !== two) holder[key] = two.id
  one.next = two.next
  two.next = one.id
  if (!one.next) delete one.next
}

// Results that Relay sets itself. The first six need somebody, unless the tick was taken away (relay_core/flows/attention.py).
const ALWAYS = ['Answered late', 'Wrote a message', 'Not delivered', 'Reminder not sent', 'Handed over', 'Stopped']
export function attentionTicks(nodes, settings = {}) {
  const names = [...outcomes(nodes), ...nodes.some(step => step.kind === 'handoff' && !step.outcome) ? ['Handed over'] : [], ...ALWAYS.filter(name => name !== 'Handed over'), 'Opted out']
  return [...new Set(names)].map(name => ({ name, attention: settings.attention?.[name] ?? (ALWAYS.includes(name) || ['orange', 'red'].includes(settings.colors?.[name])) }))
}

// The line an error of the server belongs to; '' is the whole flow.
// What the server says about a template, in the words of the page.
export const plainProblem = message => String(message || '').replace(/^Template ([a-z0-9_]+) has a (document|image|video) header, but .*$/, (_, name, kind) => `“${plainTitle(name)}” needs a ${{ document: 'PDF', image: 'picture' }[kind] || kind}, but this message sends none. Choose another message here.`)
  .replace(/^Template ([a-z0-9_]+) /, (_, name) => `“${plainTitle(name)}” `)
export function problemLine(problem, lines) {
  if (problem.button) { const line = lines.find(item => item.kind === 'button' && item.label === problem.button); if (line) return line.key }
  const first = lines.find(line => line.kind === 'silence')?.first
  if (first && problem.step === first.id) return { reminder: 'silence', text: 'other' }[problem.part] || (problem.part === 'template' ? '' : 'silence')
  return lines.find(line => line.steps.some(step => step.id === problem.step))?.key || ''
}

// The buttons of another message on the same steps: a button of the same text keeps its step, and a single step nobody uses goes.
export function withButtons(choices, labels) {
  const known = new Map(choices.map(row => [row.label.toLowerCase(), row.next]))
  return labels.map(label => ({ label, next: known.get(label.toLowerCase()) || '' }))
}
// What is still empty, in the shape of the errors of the server, so both stand on their line.
export function gaps(nodes) {
  return nodes.flatMap(step => {
    const open = step.kind === 'template' ? step.choices.filter(row => !row.next).map(row => ({ step: step.id, part: 'buttons', button: row.label, message: `Choose what happens after ${row.label}.` })) : []
    const message = open.length ? '' : stepGap(step)
    return [...open, ...(message ? [{ step: step.id, part: message === 'Choose the message first.' ? 'template' : step.kind !== 'template' ? '' : /wrong answers/.test(message) ? 'text' : 'reminder', message }] : [])]
  })
}
// What a button can lead to. `before` names the buttons of the message before (flow.next of a campaign).
export function startOptions(nodes, before = []) {
  const same = before.filter((row, index) => before.findIndex(other => other.next === row.next) === index).map(row => ({ value: row.next, label: `Same as ${row.label} before${row.result ? `: ${row.result}` : ''}` })), known = new Set(same.map(row => row.value))
  return [...same, { value: 'new:end', label: 'Send a message' }, { value: 'new:input', label: 'Ask a question' }, { value: STOP, label: 'No more campaigns to this number' },
    ...stepChoices(nodes).filter(row => !known.has(row.value)).map(row => ({ ...row, label: 'Go on with: ' + row.label }))]
}
export function lead(nodes, row, value) {
  if (!value.startsWith('new:')) { row.next = value; return }
  addEnd(nodes, row, row.label)
  if (value === 'new:input') addToLine(nodes, flowLines(nodes).find(line => line.row === row || line.row?.label === row.label), newQuestion(nodes))
}
export function newQuestion(nodes) {
  const step = newStep('input', nodes)
  return isCampaignFlow(nodes) ? { ...step, input_type: 'choice', choices: [], error_text: DEFAULT_WRONG, timeout: { after: 1, unit: 'hours', outcome: 'No answer' } } : step
}
// The other lines that go through a step as well, so a change there is a change for them too.
export const sharedBy = (step, line, lines) => lines.filter(other => other.key !== line.key && other.steps.includes(step)).map(other => other.label)
