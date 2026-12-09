import { ref } from 'vue'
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

// Reply with AI on a ticket: hidden without AI or a chat to answer; while the AI cannot reply, disabled with the reason.
export function aiReplyAction({ ticket, aiEnabled, availability, error = '' }) {
  if (!aiEnabled || !ticket.can_edit || !ticket.contact) return null
  if (error) return { disabled: true, title: error }
  if (!availability) return { disabled: true, title: 'Checking whether the AI can reply…' }
  if (!availability.available) return { disabled: true, title: availability.reason }
  return { disabled: false, title: 'Tell the AI how to reply to this customer' }
}

// Whether the AI may reply in the ticket's chat now; a check for a newer ticket drops an older answer.
export function ticketAiReplyStore(api) {
  const availability = ref(null), error = ref('')
  let reads = 0
  async function check(ticket, aiEnabled) {
    const read = ++reads
    availability.value = null; error.value = ''
    if (!aiEnabled || !ticket.can_edit || !ticket.contact) return
    try {
      const result = await api('ai_reply.availability', { contact: ticket.contact })
      if (read === reads) availability.value = result
    } catch (e) { if (read === reads) error.value = e.message }
  }
  return { availability, error, check }
}
