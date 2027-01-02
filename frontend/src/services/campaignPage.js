// The sentences of the bulk campaign screens, from what the server says about a campaign.
import { plainTitle } from './flowLines.js'
import { quickReplies } from './campaignProgress.js'
import { templateBody } from './templateList.js'

export const people = count => `${Number(count || 0).toLocaleString('en-IN')} ${count === 1 ? 'customer' : 'customers'}`
const number = count => Number(count || 0).toLocaleString('en-IN')
// The server's times are the site's clock, so "today" is the site's day too, wherever the browser is.
let zone
export const keepZone = name => { zone = name || zone }
export const siteNow = (at = Date.now()) => zone ? new Date(new Date(at).toLocaleString('sv-SE', { timeZone: zone }).replace(' ', 'T')) : new Date(at)
const dated = value => { const date = new Date(String(value || '').replace(' ', 'T')); return Number.isNaN(date.getTime()) ? null : date }
const clock = date => date.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
const daysAgo = (date, now) => Math.round((new Date(now).setHours(0, 0, 0, 0) - new Date(date).setHours(0, 0, 0, 0)) / 86400000)
function day(date, now) {
  const away = daysAgo(date, now)
  return away === 0 ? 'today' : away === 1 ? 'yesterday' : away === -1 ? 'tomorrow'
    : date.toLocaleDateString('en-GB', { day: 'numeric', month: 'long', ...(date.getFullYear() === new Date(now).getFullYear() ? {} : { year: 'numeric' }) })
}
// "today at 11:00"; an older day goes without the time in the list.
export function sentence(value, now = siteNow()) { const date = dated(value); return date ? `${/^\d/.test(day(date, now)) ? 'on ' : ''}${day(date, now)} at ${clock(date)}` : '' }
// The clock time of today, else the day with it.
export function answerTime(value, now = siteNow()) {
  const date = dated(value)
  if (!date) return ''
  return daysAgo(date, now) === 0 ? clock(date) : `${date.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })}, ${clock(date)}`
}
export function listTime(row, now = siteNow()) {
  const date = dated(row.sent_at || row.scheduled_at)
  if (!date) return { text: 'Not sent', quiet: true }
  const words = day(date, now), text = words[0].toUpperCase() + words.slice(1)
  return { text: row.sent_at && daysAgo(date, now) > 1 ? text : `${text}, ${clock(date)}`, quiet: !row.sent_at }
}
const NOW = { draft: 'Draft', planned: 'Planned', checking: 'Checking', sending: 'Sending now', paused: 'Paused', cancelled: 'Stopped', waiting: 'Waiting for answers', done: 'All done' }
export function listNow(row) {
  const { state, count } = row.now || {}
  if (state === 'attention') return { text: `${number(count)} need${count === 1 ? 's' : ''} attention`, urgent: true }
  return { text: state === 'replied' ? count ? `${number(count)} replied` : 'No reply yet' : NOW[state] || '' }
}
export const messageKind = row => row?.template_name ? plainTitle(row.template_name)
  : { text: 'A text', photo: 'A photo', image: 'A photo', video: 'A video', document: 'A document' }[row?.message?.kind] || { 'messages.send': 'A text', 'messages.media': 'A file' }[row?.operation] || ''
export const listDetail = row => [row.total_count ? people(row.total_count) : 'No customers yet', messageKind(row)].filter(Boolean).join(' · ')

const join = (items, word = 'and') => items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} ${word} ${items.at(-1)}`
// "Balance statement, with their PDF and the buttons Yes and No"
export function messageLine(campaign) {
  const template = campaign.template
  if (!template) return messageKind(campaign)
  const file = { DOCUMENT: 'their PDF', IMAGE: 'a picture', VIDEO: 'a video' }[template.header]
  const buttons = template.buttons.length ? `the button${template.buttons.length === 1 ? '' : 's'} ${join(template.buttons)}` : ''
  const extra = join([file, buttons].filter(Boolean))
  return plainTitle(template.name) + (extra ? ', with ' + extra : '')
}
// A value of the message in the words around it: 'Value 2, after “2026 is Rs”'.
export function fieldLabel(field, template) {
  if (field.key === 'header_media') return { document: 'Their PDF', image: 'Their picture', video: 'Their video' }[field.media] || 'Their file'
  const name = field.key.startsWith('body:') && String(field.name || field.key.slice(5)), text = template?.text || ''
  const place = name ? text.search(new RegExp(`\\{\\{\\s*${name.replace(/[^\w ]/g, '\\$&')}\\s*\\}\\}`)) : -1
  if (place < 0) return field.label
  const words = text.slice(0, place).split(/[\n}]/).pop().trim().split(/\s+/).filter(Boolean).slice(-3).join(' ')
  return (/^\d+$/.test(name) ? `Value ${name}` : plainTitle(name)) + (/[\p{L}\p{N}]/u.test(words) ? `, after “${words}”` : '')
}
// What the customer gets: the text in parts, so that a value of the sheet can be shown as its column.
export function preview({ template, message, mapping }) {
  const text = template ? template.text : message?.body || message?.caption || ''
  const fields = new Map((template?.fields || []).map(field => [String(field.name || field.key.split(':').pop()), field]))
  const parts = text.split(/(\{\{\s*[^{}]+?\s*\}\})/).filter(Boolean).map(part => {
    const name = part.match(/^\{\{\s*([^{}]+?)\s*\}\}$/)?.[1]
    if (!name) return { text: part }
    const field = fields.get(name)
    return { value: true, text: mapping?.fields?.[field?.key] || mapping?.fixed?.[field?.key] || (/^\d+$/.test(name) ? `value ${name}` : name) }
  })
  const files = mapping?.header_attachment, fixed = files?.mode === 'static' ? files.files?.[0]?.filename || files.files?.[0]?.name : ''
  const header = template?.header || { photo: 'IMAGE', image: 'IMAGE', video: 'VIDEO', document: 'DOCUMENT' }[message?.kind]
  const file = { DOCUMENT: ['file-text', 'Their PDF'], IMAGE: ['image', 'Picture'], VIDEO: ['video', 'Video'] }[header]
  return { parts, file: file && { icon: file[0], label: typeof fixed === 'string' && fixed || file[1] }, buttons: template?.buttons || [] }
}
// A template of the WhatsApp list in the same shape as the template of a campaign.
export function shownTemplate(row) {
  const header = (row.components || []).find(part => String(part.type).toUpperCase() === 'HEADER')
  const title = String(header?.format || 'TEXT').toUpperCase() === 'TEXT' ? header?.text : ''
  return { name: row.name, language: row.language, text: [title, templateBody(row)].filter(Boolean).join('\n'), header: header ? String(header.format || 'TEXT').toUpperCase() : '', buttons: quickReplies(row), fields: [], problem: '' }
}
// Templates by their plain name; the language shows only where a name comes twice.
export function templateOptions(rows) {
  const twice = name => rows.filter(row => row.name === name).length > 1
  return rows.map(row => ({ value: `${row.name}|${row.language}`, label: plainTitle(row.name) + (twice(row.name) ? ` (${row.language})` : '') })).sort((one, two) => one.label.localeCompare(two.label))
}
// A name for a new campaign until the person writes their own.
export const suggestedTitle = (name, now = siteNow()) => `${plainTitle(name).slice(0, 70)}, ${now.toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' })}`

// Part 3, once the sheet was checked: who is ready and who is left out.
const LEFT_OUT = [[/^Duplicate (number|row)/, 'the number is there twice'], [/^Opted out/, 'they want no campaigns'], [/^Outside the 24-hour/, 'they did not write in the last 24 hours']]
export function customersLine(campaign) {
  const { total = 0, skipped = 0 } = campaign.counts || {}, rows = campaign.error_rows || []
  const files = campaign.mapping?.header_attachment?.mode, header = campaign.template?.header
  const each = header === 'DOCUMENT' ? 'PDF' : header === 'IMAGE' ? 'picture' : header === 'VIDEO' ? 'video' : ''
  const ready = `${number(total)} ${total === 1 ? 'is' : 'are'} ready`, own = each && total ? files === 'static' ? `, with the same ${each}` : `, each with their own ${each}` : ''
  const why = reason => {
    if (reason === 'Invalid phone number') return rows.some(row => row.reason === reason) && rows.filter(row => row.reason === reason).every(row => !String(row.destination || '').trim()) ? 'no mobile number' : 'the mobile number is wrong'
    return LEFT_OUT.find(([pattern]) => pattern.test(reason))?.[1] || reason[0].toLowerCase() + reason.slice(1)
  }
  const reasons = [...new Set((campaign.issues || []).map(issue => why(issue.reason)))]
  const left = skipped ? `${number(skipped)} ${skipped === 1 ? 'row is' : 'rows are'} left out${reasons.length === 1 ? `: ${reasons[0]}` : ''}.` : ''
  return { ready, own, left }
}
// The head of the report.
export function sentLine(campaign) {
  const { total = 0, queued = 0 } = campaign.counts || {}, waiting = campaign.flow?.waiting || 0
  const sent = Math.max(0, total - queued)
  if (campaign.status === 'Running') return `Sending now: ${number(sent)} of ${people(total)}`
  if (campaign.status === 'Paused') return `Paused: ${number(sent)} of ${people(total)} sent`
  if (['Cancelling', 'Cancelled'].includes(campaign.status)) return campaign.started_at ? `Stopped: ${number(sent)} of ${people(total)} sent` : 'Thrown away. Nothing was sent.'
  return [`Sent to ${people(total)} ${sentence(campaign.started_at)}`, campaign.flow && waiting ? `${number(waiting)} can still answer` : ''].filter(Boolean).join(' · ')
}
// What one person of the report said, in one line.
export function personLine(person, kind) {
  if (kind === 'late' && person.late_answer) return person.outcome && !['Waiting', 'Finished'].includes(person.outcome) ? `Said ${person.late_answer} after “${person.outcome}”` : `Said ${person.late_answer} later`
  if (kind === 'undelivered' || person.outcome === 'Not delivered') return 'The message did not arrive'
  const said = (person.said || []).map(item => item.text).filter(Boolean).join(': '), wrote = person.wrote && `“${person.wrote}”`
  if (wrote) return said ? `${said}, then wrote ${wrote}` : `Wrote ${wrote}`
  return said || person.note || person.outcome
}
// Fresh groups under the hands of somebody: rows keep their place, new ones wait, so the list does not jump.
export function steadyGroups(current, fresh) {
  const now = new Map(fresh.groups.flatMap(group => group.items.map(item => [item.sheet_row, item]))), known = new Set()
  const groups = current.groups.map(group => ({ ...group, count: fresh.groups.find(row => row.name === group.name)?.count ?? 0,
    items: group.items.map(item => { known.add(item.sheet_row); return now.get(item.sheet_row) || item }) }))
  return { groups: { ...fresh, groups }, news: [...now.keys()].filter(row => !known.has(row)).length }
}
