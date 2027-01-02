import { ref } from 'vue'
import { isClosed } from './ticketSettings.js'

const DAY = 1440

// How long ago a time was, such as "12 min", "3 h" or "2 days"; late after a day. Null without a time.
export function waitingLook(since, now = Date.now()) {
  const start = new Date(String(since || '').replace(' ', 'T')).getTime()
  if (!Number.isFinite(start)) return null
  const minutes = Math.floor(Math.max(0, now - start) / 60000), days = Math.floor(minutes / DAY)
  const label = minutes < 60 ? `${Math.max(1, minutes)} min` : days < 1 ? `${Math.floor(minutes / 60)} h` : `${days} ${days === 1 ? 'day' : 'days'}`
  return { label, late: days >= 1 }
}

// The person and the business of a ticket, each named once.
export function customerNames(person, business) {
  return [...new Set([person, business].filter(Boolean))].join(', ')
}

// The name to address a person by: the first name of "Meena Prabhu", "Ravi" of "K. Ravi"; a longer name stays whole.
export function shortName(name) {
  const words = String(name || '').trim().split(/\s+/)
  return words.length === 2 && words.find(word => Array.from(word.replace(/[^\p{L}]/gu, '')).length > 2) || words.join(' ')
}

// The facts under "What is needed"; `note` marks one that only the team knows.
export function factLines(facts) {
  const rows = Array.isArray(facts) ? facts : String(facts || '').split('\n')
  return rows.map(row => typeof row === 'string' ? { text: row, note: false } : { text: row?.text || '', note: Boolean(row?.note) })
    .map(row => ({ ...row, text: row.text.trim() })).filter(row => row.text)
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

// The open ticket to go to after this one is closed: the next in the list, else the first.
export function nextOpenTicket(settings, rows, name) {
  const index = rows.findIndex(row => row.name === name)
  return [...rows.slice(index + 1), ...rows.slice(0, Math.max(index, 0))].find(row => row.name !== name && !isClosed(settings, row)) || null
}

// The ticket to offer next. A ticket that left the list, as an answered one does, keeps the one that came after it.
export function upcomingTicket(settings, rows, name, previous) {
  if (rows.some(row => row.name === name)) return nextOpenTicket(settings, rows, name)
  return rows.find(row => row.name === previous?.name && !isClosed(settings, row)) || nextOpenTicket(settings, rows, name)
}

// The first entry of an open assignee picker, before the colleagues: take the ticket, or leave it without an owner.
export const NO_OWNER = 'no-owner'
export function ownerChoices(people, { me, owner, query = '' }) {
  if (query.trim()) return people
  return [...(me && owner !== me ? [{ value: me, label: 'Take it' }] : []), ...(owner ? [{ value: NO_OWNER, label: 'Without owner' }] : []),
    ...people.filter(row => row.value !== me && row.value !== owner)]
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
