import { ref } from 'vue'
import { isClosed, statusLook } from './ticketSettings.js'

// The server cuts a linked message's text here; a longer one is read in its chat.
export const MESSAGE_LIMIT = 500
const GROUP_GAP = 5 * 60000
const RESPONSE = /^Responded via (?:text|template [^\n]*)\n/

const timeOf = value => new Date(String(value || '').replace(' ', 'T')).getTime()
const flat = text => String(text || '').split(/\s+/).filter(Boolean).join(' ').slice(0, MESSAGE_LIMIT)

// The server notes each reply sent from the ticket as a comment too. That comment names the sender of the linked message
// and leaves the conversation; a reply whose message is not linked keeps its comment.
function responseSenders(messages, comments) {
  const senders = new Map(), hidden = new Set()
  for (const comment of comments) {
    if (!RESPONSE.test(comment.body)) continue
    const text = flat(comment.body.replace(RESPONSE, ''))
    const sent = messages.filter(row => row.direction !== 'Incoming' && !senders.has(row.message) && flat(row.content) === text)
    if (!sent.length) continue
    const distance = row => Math.abs(timeOf(row.creation) - timeOf(comment.creation)) || 0
    const nearest = sent.reduce((best, row) => distance(row) < distance(best) ? row : best)
    senders.set(nearest.message, { user: comment.author, name: comment.author_name })
    hidden.add(comment.name)
  }
  return { senders, hidden }
}

// One line about a change of the ticket's status or owner.
export function historyText(row, settings) {
  const who = row.by_name || row.reason || 'Relay'
  if (row.field === 'assigned_to') {
    if (!row.new) return `${who} removed the owner`
    return row.new === row.by_name ? `${who} took this ticket` : `${who} assigned this ticket to ${row.new}`
  }
  const closed = isClosed(settings, { ticket_status: row.new }), wasClosed = isClosed(settings, { ticket_status: row.old })
  if (closed && !wasClosed) return `${who} closed this ticket`
  if (wasClosed && !closed) return row.by_name ? `${who} opened this ticket again` : `${who}. The ticket is open again.`
  return `${who} changed the status to ${statusLook(settings, { ticket_status: row.new }).label}`
}

// What happened on the ticket's chat and who changed the ticket. A failed load keeps what shows; a newer ticket drops an older answer.
export function ticketChatStore(api) {
  const chat = ref(null), error = ref('')
  let ticket = '', reads = 0
  function open(name) {
    ticket = name; chat.value = null
    return load()
  }
  async function load() {
    const read = ++reads
    error.value = ''
    try {
      const result = await api('ticket_chat.read', { name: ticket })
      if (read === reads) chat.value = result
    } catch (e) { if (read === reads) error.value = e.message }
  }
  return { chat, error, open, load }
}

// The ticket's messages, internal notes and changes as one conversation, oldest first. `start` opens a sender's group and
// `day` a new day. `history` are the changes with their `text`.
export function ticketConversation(messages = [], comments = [], customer = 'Contact', history = []) {
  const { senders, hidden } = responseSenders(messages, comments)
  const entries = [
    ...messages.map(row => {
      const incoming = row.direction === 'Incoming', sender = row.author_name ? { user: row.author, name: row.author_name } : senders.get(row.message)
      return { key: row.message, kind: 'message', mine: !incoming, user: sender?.user || '', author: incoming ? customer : sender?.name || 'Team', failed: !incoming && row.status === 'Failed',
        text: row.content || '', cut: (row.content || '').length >= MESSAGE_LIMIT, creation: row.creation, href: '#/messages?message=' + encodeURIComponent(row.message) }
    }),
    ...comments.filter(row => !hidden.has(row.name)).map(row => ({ key: row.name, kind: 'note', user: row.author, author: row.author_name, text: row.body, creation: row.creation })),
    ...history.map((row, index) => ({ key: 'change-' + row.creation + index, kind: 'change', text: row.text, creation: row.creation })),
  ].map(entry => ({ ...entry, time: timeOf(entry.creation) || 0 })).sort((a, b) => a.time - b.time)
  return entries.map((entry, index) => {
    const previous = entries[index - 1]
    const day = Boolean(entry.time) && (!previous || new Date(previous.time).toDateString() !== new Date(entry.time).toDateString())
    const start = day || !previous || previous.kind !== entry.kind || previous.author !== entry.author || previous.mine !== entry.mine || entry.time - previous.time > GROUP_GAP
    return { ...entry, day, start }
  })
}

// "Today", "Yesterday" or the date of a day line.
export function dayLabel(time, now = Date.now()) {
  const day = new Date(time), today = new Date(now), yesterday = new Date(now)
  yesterday.setDate(yesterday.getDate() - 1)
  if (day.toDateString() === today.toDateString()) return 'Today'
  if (day.toDateString() === yesterday.toDateString()) return 'Yesterday'
  return day.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short', ...(day.getFullYear() !== today.getFullYear() ? { year: 'numeric' } : {}) })
}
