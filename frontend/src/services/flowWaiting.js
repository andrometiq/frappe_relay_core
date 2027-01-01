// Waiting steps in the flow editor: reminders, time limit, wrong answers and outcomes (relay_core/flows/waiting.py).
export const UNITS = [{ value: 'minutes', label: 'minutes' }, { value: 'hours', label: 'hours' }, { value: 'days', label: 'days' }]
export const MAX_REMINDERS = 5
export const DEFAULT_WRONG = 'Please select one of the given options.'

export const isWaiting = step => ['input', 'template'].includes(step?.kind)
export const isCampaignFlow = nodes => nodes?.[0]?.kind === 'template'

export function newTemplateStep() {
  return { id: 'answer', kind: 'template', text: '', variable: 'answer', error_text: DEFAULT_WRONG,
    choices: [{ label: 'Yes', next: '' }, { label: 'No', next: '' }], timeout: { after: 1, unit: 'hours', outcome: 'No answer' } }
}

export function newReminder(step, campaign) {
  const last = step.reminders?.at(-1)
  const reminder = { after: last?.after || 30, unit: last?.unit || 'minutes' }
  // The person may not have written yet, so a reminder of the campaign message is a template.
  return step.kind === 'template' && campaign ? { ...reminder, template: { name: '', language: '', values: {} } } : { ...reminder, text: '' }
}

// Every place of a step that names another step, as [holder, key].
export function links(step) {
  return [...['next', 'then', 'otherwise'].filter(key => step[key]).map(key => [step, key]),
    ...(step.kind === 'template' ? step.choices || [] : []).map(row => [row, 'next']),
    ...['timeout', 'wrong'].filter(key => step[key]?.next).map(key => [step[key], 'next'])]
}

export const templateKey = template => template?.name ? `${template.name}|${template.language}` : ''

function cleanTemplate(template) {
  const values = Object.fromEntries(Object.entries(template.values || {}).filter(([, value]) => String(value || '').trim()))
  return { name: template.name, language: template.language, values }
}

function cleanTarget(target, numbers) {
  const result = { ...Object.fromEntries(numbers.map(key => [key, Number(target[key])])), ...(target.unit ? { unit: target.unit } : {}) }
  return target.next ? { ...result, next: target.next } : { ...result, outcome: String(target.outcome || '').trim() }
}

// The waiting settings of a step as the server accepts them; other steps lose them.
export function cleanWaiting(step) {
  const result = { ...step }
  for (const key of ['reminders', 'timeout', 'wrong']) if (!isWaiting(step) || !step[key] || step[key].length === 0) delete result[key]
  if (result.reminders) result.reminders = result.reminders.map(row => ({ after: Number(row.after), unit: row.unit,
    ...(row.template ? { template: cleanTemplate(row.template) } : { text: row.text }) }))
  if (result.timeout) result.timeout = cleanTarget(result.timeout, ['after'])
  if (result.wrong) result.wrong = cleanTarget(result.wrong, ['limit'])
  if (!['end', 'handoff'].includes(step.kind) || !String(step.outcome || '').trim()) delete result.outcome
  if (step.kind !== 'reply' || !step.template) delete result.template
  else result.template = cleanTemplate(step.template)
  if (step.kind === 'template') result.choices = (step.choices || []).map(row => ({ label: String(row.label || '').trim(), next: row.next || '' }))
  return result
}

export function cleanSettings(settings) {
  const texts = ['quiet_from', 'quiet_to', 'late_text'].map(key => [key, String(settings?.[key] || '').trim()]).filter(([, value]) => value)
  const colors = Object.entries(settings?.colors || {}).filter(([, color]) => color && color !== 'gray')
  return { ...Object.fromEntries(texts), ...(colors.length ? { colors: Object.fromEntries(colors) } : {}) }
}

export const COLORS = [['gray', 'Grey'], ['green', 'Green'], ['orange', 'Orange'], ['red', 'Red'], ['blue', 'Blue']].map(([value, label]) => ({ value, label }))
// Results that Relay sets itself have a colour; the words of the flow are gray until its author chooses one.
const OWN_RESULTS = { Waiting: 'blue', 'Not delivered': 'red', 'Reminder not sent': 'red', 'Opted out': 'orange' }
export const resultTheme = (name, colors) => colors?.[name] || OWN_RESULTS[name] || 'gray'

// Every result the steps can end with, once.
export function outcomes(nodes) {
  const found = nodes.flatMap(step => [['end', 'handoff'].includes(step.kind) ? step.outcome : '',
    ...(isWaiting(step) ? ['timeout', 'wrong'].map(key => step[key]?.next === undefined ? step[key]?.outcome : '') : [])])
  return [...new Set(found.map(name => String(name || '').trim()).filter(Boolean))]
}

export function duration(seconds) {
  let left = Math.round(seconds / 60)
  const parts = []
  for (const [name, minutes] of [['day', 1440], ['hour', 60], ['minute', 1]]) {
    const count = Math.floor(left / minutes)
    left -= count * minutes
    if (count) parts.push(`${count} ${name}${count === 1 ? '' : 's'}`)
  }
  return parts.join(' ') || 'a moment'
}

const size = { minutes: 60, hours: 3600, days: 86400 }
export const seconds = row => Number(row.after || 0) * size[row.unit]

// What happens when nobody answers, in one sentence.
export function silenceSummary(step, name = id => id) {
  const reminders = step.reminders || [], parts = []
  if (reminders.length) parts.push(`${reminders.length === 1 ? 'a reminder' : reminders.length + ' reminders'} (after ${reminders.map(row => duration(seconds(row))).join(', then ')})`)
  if (step.timeout) parts.push(`after ${reminders.length ? 'another ' : ''}${duration(seconds(step.timeout))} ` + (step.timeout.next ? `go to ${name(step.timeout.next)}` : `end as “${step.timeout.outcome || '…'}”`))
  return parts.length ? 'No answer: ' + parts.join('; ') : ''
}

const KINDS = { template: 'Answer to the campaign message', condition: 'Branch', action: 'Business action', wait: 'Wait', ai_skill: 'AI skill', assign: 'Assign', handoff: 'Hand over', end: 'End', ticket: 'Ticket', topic: 'Topic' }
// A step by what it says, so nobody has to remember step names.
export function stepTitle(step, index) {
  const text = String(step.outcome || step.text || step.title || step.template?.name || '').replace(/\s+/g, ' ').trim()
  const short = text.length > 42 ? text.slice(0, 41) + '…' : text
  return `${index + 1}. ${step.kind === 'end' && short ? 'End: ' : ''}${short || KINDS[step.kind] || step.id}`
}

const quoted = name => `“${name}”`
const count = (number, word) => `${number} ${word}${number === 1 ? '' : 's'}`

// Time from the start of the step to a reminder, or to the limit after the last one.
export function sinceStart(step, index) {
  const rows = (step.reminders || []).slice(0, index + 1)
  return duration([...rows, ...(index >= (step.reminders || []).length && step.timeout ? [step.timeout] : [])].reduce((total, row) => total + seconds(row), 0))
}

// One collapsed step in a few words: where its buttons lead, and what silence does.
export function stepSummary(step, name = id => id, next = '') {
  const parts = []
  if (step.kind === 'template') parts.push((step.choices || []).map(row => `${row.label || '…'} → ${name(row.next)}`).join('   '))
  else if (['choice', 'multi_choice'].includes(step.input_type) && step.kind === 'input') parts.push(count((step.choices || []).length, 'choice'))
  if (step.kind === 'condition') parts.push(`Yes → ${name(step.then)}   No → ${name(step.otherwise)}`)
  if (isWaiting(step)) {
    const reminders = (step.reminders || []).length
    const limit = step.timeout && (step.timeout.next === undefined ? quoted(step.timeout.outcome || '…') : name(step.timeout.next))
    if (reminders || limit) parts.push([reminders ? count(reminders, 'reminder') : '', limit ? `${reminders ? 'then' : 'No answer:'} ${limit}` : ''].filter(Boolean).join(', '))
  }
  if (['end', 'handoff'].includes(step.kind)) parts.push(step.text?.trim() ? (step.outcome ? step.text.replace(/\s+/g, ' ').trim() : 'Sends this message') : 'Sends no message')
  else if (next && !['template', 'condition'].includes(step.kind)) parts.push(next)
  return parts.filter(Boolean).join(' · ')
}

const empty = value => !String(value ?? '').trim()
// What a step still needs before the server can take it; '' when nothing is missing.
export function stepGap(step) {
  if (step.kind === 'template') {
    if (!step.choices?.length || step.choices.some(row => empty(row.label))) return 'Write the text of each button.'
    const open = step.choices.find(row => !row.next)
    if (open) return `Choose where ${open.label} leads.`
  }
  if (step.kind === 'input' && empty(step.text)) return 'Write the question.'
  if (step.kind === 'input' && ['choice', 'multi_choice'].includes(step.input_type) && !step.choices?.length) return 'Add the choices.'
  if (step.kind === 'reply' && !step.template && empty(step.text)) return 'Write the message.'
  if (step.kind === 'reply' && step.template && !step.template.name) return 'Choose the template.'
  if (step.kind === 'condition' && (empty(step.variable) || !step.then || !step.otherwise)) return 'Choose what to check and where each way leads.'
  if (step.kind === 'action' && !step.action) return 'Choose the business action.'
  if (step.kind === 'ai_skill' && !step.ai_skill) return 'Choose the AI skill.'
  if (isWaiting(step)) {
    const index = (step.reminders || []).findIndex(row => row.template ? !row.template.name : empty(row.text))
    if (index >= 0) return step.reminders[index].template ? `Choose the template of reminder ${index + 1}.` : `Write reminder ${index + 1}.`
    for (const key of ['timeout', 'wrong']) if (step[key] && !(step[key].next === undefined ? String(step[key].outcome || '').trim() : step[key].next))
      return key === 'timeout' ? 'Say what happens when nobody answers.' : 'Say what happens after too many wrong answers.'
  }
  return ''
}

// The step a message of the server names, as its place in the list; -1 for none.
export function stepNamed(text, nodes) {
  const id = String(text || '').match(/\bstep ([a-z][a-z0-9_]{0,39})\b/i)?.[1]
  return id ? nodes.findIndex(step => step.id === id) : -1
}
// The same message with the number the screen shows instead of the internal name.
export const withNumber = (text, nodes) => String(text || '').replace(/\b(step) ([a-z][a-z0-9_]{0,39})\b/gi,
  (whole, word, id) => { const index = nodes.findIndex(step => step.id === id); return index < 0 ? whole : `${word} ${index + 1}` })

// Texts of approved templates for the trial, by template name and language.
export const templateTexts = templates => Object.fromEntries(templates.map(row => {
  const part = type => (row.components || []).find(item => String(item.type).toUpperCase() === type)
  return [templateKey(row), { text: part('BODY')?.text || '', buttons: (part('BUTTONS')?.buttons || []).filter(item => item.type === 'QUICK_REPLY').map(item => item.text) }]
}))
