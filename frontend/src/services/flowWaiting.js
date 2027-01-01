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
  return Object.fromEntries(['quiet_from', 'quiet_to', 'late_text'].map(key => [key, String(settings?.[key] || '').trim()]).filter(([, value]) => value))
}

export function duration(seconds) {
  for (const [name, size] of [['day', 86400], ['hour', 3600], ['minute', 60]]) {
    if (seconds >= size && seconds % size === 0) return `${seconds / size} ${name}${seconds === size ? '' : 's'}`
  }
  const hours = Math.floor(seconds / 3600), minutes = Math.round((seconds % 3600) / 60)
  return [hours && `${hours} h`, minutes && `${minutes} min`].filter(Boolean).join(' ') || 'a moment'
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
