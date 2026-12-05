import { isClosed } from './ticketSettings.js'

const STALE_AFTER_DAYS = 2

// How long a ticket has been open, as a short age such as "5m", "3h" or "12d"; stale after two days.
export function ticketAge(creation, now = Date.now()) {
  const opened = new Date(String(creation || '').replace(' ', 'T')).getTime()
  if (!Number.isFinite(opened)) return { label: '', stale: false }
  const minutes = Math.floor(Math.max(0, now - opened) / 60000)
  const label = minutes < 60 ? `${minutes}m` : minutes < 1440 ? `${Math.floor(minutes / 60)}h` : `${Math.floor(minutes / 1440)}d`
  return { label, stale: minutes >= STALE_AFTER_DAYS * 1440 }
}

// The customer column: the business record's title first, then the person, then what kind of record it is.
export function customerCell(row, typeLabel = doctype => doctype) {
  const name = row.business_title || row.contact_title || ''
  const person = row.business_title && row.contact_title !== row.business_title ? row.contact_title : ''
  const kind = row.business_doctype ? typeLabel(row.business_doctype) : 'Not linked'
  return { name, note: person || kind }
}

// Every record the ticket points at, once: its own business record first, then the contact's other links.
export function linkedRecords(ticket, contactLinks = []) {
  const seen = new Set(), records = []
  for (const { doctype, name } of [{ doctype: ticket.business_doctype, name: ticket.business_name }, ...contactLinks]) {
    const key = doctype + ':' + name
    if (!doctype || !name || seen.has(key)) continue
    seen.add(key)
    records.push({ doctype, name })
  }
  return records
}

// The one thing to do next, read from the ticket's state; empty until the ticket detail is loaded.
export function nextStep(settings, ticket, aiControls = false) {
  if (!ticket.messages || isClosed(settings, ticket)) return ''
  if (!ticket.assigned_to) return 'Assign an owner so someone follows this up.'
  if (aiControls && !ticket.ai_disabled) return 'Relay AI is replying. Take over to answer yourself.'
  if (ticket.messages?.length) return 'Reply to the customer, then close the ticket.'
  return 'Add a comment when the work is done, then close the ticket.'
}
