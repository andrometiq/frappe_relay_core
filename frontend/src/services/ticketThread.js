import { reactive, ref } from 'vue'
import { messageData } from '../components/messageContent.js'
import { isClosed, statusLook } from './ticketSettings.js'

// The server cuts a linked message's text here; a longer one is read in its chat.
export const MESSAGE_LIMIT = 500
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

// What a message without text is, in one word.
const KINDS = { photo: 'Photo', image: 'Photo', animation: 'Video', video: 'Video', audio: 'Audio', voice: 'Voice message', document: 'Document',
  sticker: 'Sticker', location: 'Location', contact: 'Contact', contacts: 'Contact', order: 'Order', poll: 'Poll' }
export const kindLabel = type => KINDS[type] || 'Message'

// The name of a message's file, or what kind of file it is; '' for a message without one.
const FILES = ['photo', 'image', 'animation', 'video', 'audio', 'voice', 'document']
export function fileLabel(entry, snapshot) {
  const type = snapshot ? messageData(snapshot).kind : entry.type
  if (!FILES.includes(type)) return ''
  const media = snapshot && messageData(snapshot).media
  return media?.file_name || media?.filename || kindLabel(type)
}

// The ticket's messages and internal notes, oldest first. `whole` says that the text here is all there is to the message.
export function ticketEntries(messages = [], comments = [], customer = 'Customer') {
  const { senders, hidden } = responseSenders(messages, comments)
  return [
    ...messages.map(row => {
      const incoming = row.direction === 'Incoming', sender = row.author_name ? { user: row.author, name: row.author_name } : senders.get(row.message)
      const text = row.content || '', type = row.message_type || 'text'
      return { key: row.message, kind: 'message', incoming, user: sender?.user || '', author: incoming ? customer : sender?.name || 'Team', failed: !incoming && row.status === 'Failed',
        type, text, whole: type === 'text' && Boolean(text) && text.length < MESSAGE_LIMIT, creation: row.creation, unmatched: Boolean(row.unmatched), href: '#/messages?message=' + encodeURIComponent(row.message) }
    }),
    ...comments.filter(row => !hidden.has(row.name)).map(row => ({ key: row.name, kind: 'note', user: row.author, author: row.author_name, text: row.body, whole: true, creation: row.creation })),
  ].map(entry => ({ ...entry, time: timeOf(entry.creation) || 0 })).sort((a, b) => a.time - b.time)
}

// What the page shows by itself: the customer's last message and the answer after it. Everything else is `earlier`.
export function pageEntries(entries) {
  const messages = entries.filter(entry => entry.kind === 'message')
  const last = messages.findLast(entry => entry.incoming) || messages.at(-1) || null
  const answer = last?.incoming && messages.at(-1) !== last ? messages.at(-1) : null
  return { last, answer, earlier: entries.filter(entry => entry !== last && entry !== answer) }
}

// "3 earlier messages and 1 note".
export function earlierLabel(entries, more = false) {
  const notes = entries.filter(entry => entry.kind === 'note').length, messages = entries.length - notes
  const count = (value, word) => `${value} ${word}${value === 1 ? '' : 's'}`
  return [messages && count(messages, 'earlier message').replace(/^\d+/, number => number + (more ? '+' : '')), notes && count(notes, 'note')].filter(Boolean).join(' and ')
}

// The whole messages behind shortened or file rows: read once each, at most 50 per request. One that cannot be read stays away.
export function wholeMessages(api) {
  const rows = reactive(new Map()), asked = new Set()
  let contact = ''
  function open(name) { contact = name || ''; rows.clear(); asked.clear() }
  async function show(entries) {
    const names = entries.filter(entry => entry && !entry.whole && !asked.has(entry.key)).map(entry => entry.key), of = contact
    if (!contact) return
    for (const name of names) asked.add(name)
    for (let start = 0; start < names.length; start += 50) {
      const batch = names.slice(start, start + 50)
      try {
        const { items } = await api('api.message_snapshots', { contact, names: JSON.stringify(batch) })
        if (of !== contact) return
        for (const row of items) rows.set(row.name, row)
      } catch { if (of === contact) for (const name of batch) asked.delete(name) }
    }
  }
  return { rows, open, show }
}

// The clock time of today, and the day before it for an older entry.
export function entryTime(value, now = new Date()) {
  const date = new Date(timeOf(value))
  if (Number.isNaN(date.getTime())) return { short: '', full: '' }
  const clock = date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false })
  if (date.toDateString() === now.toDateString()) return { short: clock, full: clock }
  const day = date.toLocaleDateString([], { day: 'numeric', month: 'short' })
  return { short: day, full: day + ', ' + clock }
}
