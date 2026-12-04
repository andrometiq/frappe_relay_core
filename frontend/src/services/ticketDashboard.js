import { ticketFilterRoute } from './ticketSettings.js'

// The range control: [period, label].
export const RANGE_OPTIONS = Object.freeze([['today', 'Today'], ['7d', '7 days'], ['30d', '30 days'], ['custom', 'Custom']])

// A time in seconds as minutes, hours or days; no samples is a dash.
export function duration(seconds) {
  if (seconds === null || seconds === undefined) return '—'
  if (seconds < 3600) return Math.max(1, Math.round(seconds / 60)) + ' min'
  if (seconds < 86400) return (Math.round(seconds / 360) / 10) + ' h'
  return (Math.round(seconds / 8640) / 10) + ' d'
}

// The created and resolved filters of the dashboard range that metrics returned.
export function rangeFilters(range) {
  return {
    created: { created_after: range.start, created_before: range.end },
    resolved: { resolved_after: range.start, resolved_before: range.end },
  }
}

// The ticket lists behind one person's numbers. '' is Unassigned.
export function personRoutes(person, range) {
  const owner = { assigned_to: person.user }
  return {
    open: ticketFilterRoute({ state: 'Open', ...owner }),
    overdue: ticketFilterRoute({ state: 'Open', ...owner, created_before: range.overdue_before }),
    resolved: ticketFilterRoute({ ...owner, ...rangeFilters(range).resolved }),
  }
}

// The ticket lists behind one to-do card: `scope` is a ticket type ('' is No type), an owner ('' is Unassigned) or
// { mine: 1 }; overdue is open since before the board's cutoff, created and closed are today's.
export function todoRoutes(scope, todo) {
  const open = { state: 'Open', ...scope }
  return {
    open: ticketFilterRoute(open),
    overdue: ticketFilterRoute({ ...open, created_before: todo.overdue_before }),
    created: ticketFilterRoute({ ...scope, created_after: todo.today.start, created_before: todo.today.end }),
    closed: ticketFilterRoute({ ...scope, resolved_after: todo.today.start, resolved_before: todo.today.end }),
  }
}

// Open and created ticket lists of a business type ('' is Not linked), a group value and a ticket type.
export function groupRoutes(range, businessType, group, ticketType) {
  const scope = businessType ? { business_type: businessType } : { unlinked: 1 }
  if (group !== undefined) scope.group = group
  if (ticketType !== undefined) scope.ticket_type = ticketType
  return { open: ticketFilterRoute({ state: 'Open', ...scope }), created: ticketFilterRoute({ ...scope, ...rangeFilters(range).created }) }
}

// The inbox filtered to a reply state or unread tab, a business type ('' is Not linked) and a group value.
export function inboxRoute({ reply = '', tab = '', businessType, group } = {}) {
  const params = new URLSearchParams()
  if (reply) params.set('reply', reply)
  if (tab) params.set('tab', tab)
  if (businessType !== undefined) params.set('business_type', businessType || 'none')
  if (group !== undefined) params.set('group', group)
  return '#/messages?' + params.toString()
}

// The four message counts and the inbox each one opens.
export function messageLinks(scope = {}) {
  return [
    { key: 'needs_reply', label: 'Needs reply', route: inboxRoute({ ...scope, reply: 'needed' }) },
    { key: 'waiting', label: 'Waiting on customer', route: inboxRoute({ ...scope, reply: 'waiting' }) },
    { key: 'unread_chats', label: 'Unread chats', route: inboxRoute({ ...scope, tab: 'unread' }) },
    { key: 'unread_messages', label: 'Unread messages', route: inboxRoute({ ...scope, tab: 'unread' }) },
  ]
}

// The chat of a row that waits for a reply: its contact, or its business record.
export function chatRoute(row) {
  const params = row.kind === 'contact' ? { contact: row.contact } : { business_doctype: row.doctype, business_name: row.record }
  return '#/messages?' + new URLSearchParams(params).toString()
}

const toDate = value => value instanceof Date ? new Date(value) : new Date(String(value).replace(' ', 'T'))

// A date as "4 Dec" for range labels.
export function shortDate(value) {
  const date = toDate(value)
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
}

// The label of a date window [after, before): `before` is midnight after the last day.
export function windowLabel(after, before) {
  const last = toDate(before)
  last.setDate(last.getDate() - 1)
  return shortDate(after) + '–' + shortDate(last)
}
