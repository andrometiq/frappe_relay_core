import { windowLabel } from './ticketDashboard.js'
import { emptyTicketFilters, isClosed } from './ticketSettings.js'
import { waitingLook } from './ticketPanel.js'

// The tabs of the ticket list. `own` tabs fix the owner, so the owner filter does not apply there.
export const TICKET_TABS = Object.freeze([
  { key: 'answer', label: 'To answer', filters: { state: 'Open', reply: 'needed' }, count: counts => counts.needs_reply },
  { key: 'mine', label: 'Mine', filters: { state: 'Open', mine: 1 }, own: true, count: counts => counts.mine },
  { key: 'waiting', label: 'Waiting for customer', filters: { state: 'Open', reply: 'waiting' }, count: counts => counts.waiting },
  { key: 'unowned', label: 'Without owner', filters: { state: 'Open', assigned_to: '' }, own: true, count: counts => counts.unassigned },
  { key: 'done', label: 'Done', filters: { state: 'Closed' }, count: () => null },
])

// An empty value of these is a filter of its own: no owner, no type, no group value.
const EMPTY_COUNTS = ['assigned_to', 'ticket_type', 'group']
const isSet = ([key, value]) => (value && value !== '0') || (value === '' && EMPTY_COUNTS.includes(key))
// Narrowing a tab keeps it active.
const isNarrowing = ([key, value]) => ['query', 'ticket_type', 'tags', 'business_type', 'group_path'].includes(key) || (key === 'assigned_to' && value !== '')
// What narrows every tab alike, for the numbers on the tabs.
export const narrowing = filters => Object.fromEntries(Object.entries(filters).filter(isSet).filter(isNarrowing))
const same = entries => JSON.stringify(entries.map(([key, value]) => [key, String(value)]).sort())

export function activeTab(filters) {
  const base = same(Object.entries(filters).filter(isSet).filter(entry => !isNarrowing(entry)))
  const tab = TICKET_TABS.find(row => same(Object.entries(row.filters)) === base)
  return tab?.own && filters.assigned_to ? undefined : tab
}

// A list without any filter starts with the tickets to answer.
export function startFilters(filters) {
  return Object.entries(filters).some(isSet) ? filters : { ...emptyTicketFilters(), ...TICKET_TABS[0].filters }
}

// Another tab keeps the search and the chosen filters.
export function tabFilters(tab, filters) {
  const { assigned_to: owner, ...kept } = narrowing(filters)
  return { ...emptyTicketFilters(), ...kept, ...(owner && !tab.own ? { assigned_to: owner } : {}), ...tab.filters }
}

// The values of a list filter: a JSON list, or one plain value as in links of the dashboard.
export function listValues(value) {
  if (!value) return []
  if (!String(value).startsWith('[')) return [value]
  try { return JSON.parse(value).map(String) } catch { return [] }
}
// The chosen business group, from the widest level down: [{ field, value }].
export function groupLevels(value) {
  try { return JSON.parse(value || '[]').filter(row => row?.field && row.value) } catch { return [] }
}
const typeValue = names => names.length > 1 ? JSON.stringify(names) : names[0]

// `filters` with the chosen types and tags as the list takes them; an empty choice is no filter.
export function pickFilters(filters, { types, tags, ...values }) {
  const next = { ...filters, ...values, ...(types ? { ticket_type: typeValue(types) } : {}), ...(tags ? { tags: tags.length ? JSON.stringify(tags) : undefined } : {}) }
  if ('business_type' in values || 'group_path' in values) delete next.group
  if ('business_type' in values && !('group_path' in values)) delete next.group_path
  return startFilters(Object.fromEntries(Object.entries(next).filter(([key, value]) => value !== undefined && (value !== '' || key in emptyTicketFilters() || EMPTY_COUNTS.includes(key)))))
}

// The filters beyond the tab as removable chips; `patch` is what removing one changes. `names` gives the words.
export function filterChips(filters, names) {
  const tab = activeTab(filters), chips = [], types = listValues(filters.ticket_type), tags = listValues(filters.tags)
  const add = (key, label, patch = { [key]: undefined }) => chips.push({ key, label, patch })
  const { state, reply, mine, assigned_to: owner, created_after: after, created_before: before } = filters
  if (!tab) {
    if (reply) add('reply', reply === 'needed' ? 'To answer' : 'Waiting for customer')
    else if (state) add('state', state === 'Closed' ? 'All done' : 'All open')
    if (Number(mine)) add('mine', 'Mine', { mine: 0 })
    if (owner === '') add('assigned_to', 'Without owner')
  }
  if (filters.ticket_status) add('ticket_status', 'Status: ' + names.status(filters.ticket_status), { ticket_status: '' })
  if (filters.ticket_type === '') add('ticket_type', 'No type')
  for (const type of types) add('type:' + type, names.type(type), { types: types.filter(row => row !== type) })
  for (const tag of tags) add('tag:' + tag, names.tag(tag), { tags: tags.filter(row => row !== tag) })
  if (owner) add('owner', names.person(owner), { assigned_to: undefined })
  if (filters.business_type) add('business_type', names.business(filters.business_type))
  const levels = groupLevels(filters.group_path)
  if (levels.length) add('group_path', levels.map(row => row.value).join(' › '))
  if (filters.group !== undefined) add('group', 'Group: ' + (filters.group || 'not set'))
  if (filters.unlinked) add('unlinked', 'Without a business record')
  if (filters.assigned) add('assigned', 'With an owner')
  if (filters.exclude_assignees) add('exclude_assignees', 'Other owners')
  if (filters.mentioned) add('mentioned', 'Mentions me')
  if (filters.resolved_today) add('resolved_today', 'Done today')
  if (filters.resolved_after) add('resolved', 'Done ' + windowLabel(filters.resolved_after, filters.resolved_before), { resolved_after: undefined, resolved_before: undefined })
  if (after) add('created', 'Opened ' + windowLabel(after, before), { created_after: undefined, created_before: undefined })
  else if (before) add('created', 'Overdue', { created_before: undefined })
  if (!tab && !chips.length) add('all', 'All tickets', TICKET_TABS[0].filters)
  return chips
}

// The last column: how long the customer waits; a ticket without a chat waits since it was opened. The tabs where nobody
// waits for the team show the last change.
export function rowTime(row, settings, now = Date.now()) {
  if (isClosed(settings, row)) return { ...waitingLook(row.modified, now), late: false }
  if (row.reply === 'waiting') return { ...waitingLook(row.modified, now), late: false, answered: true }
  return waitingLook(row.waiting_since || row.creation, now)
}

// At most two tags of a row, and how many more it has.
export function shownTags(tags = [], limit = 2) {
  return { shown: tags.slice(0, limit), more: tags.slice(limit) }
}

// The tags a ticket can still get; a name that no tag has can be made into one.
export function tagOptions(tags, query, chosen = [], create = false) {
  const text = query.trim().split(/\s+/).join(' '), wanted = text.toLowerCase()
  const free = tags.filter(tag => tag.enabled && !chosen.includes(tag.label) && tag.label.toLowerCase().includes(wanted)).map(tag => ({ value: tag.label, label: tag.label }))
  const known = tags.some(tag => tag.label.toLowerCase() === wanted) || chosen.some(label => label.toLowerCase() === wanted)
  return create && text && !known ? [...free, { value: text, label: text, description: 'New tag', icon: 'plus' }] : free
}
