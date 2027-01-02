import { reactive } from 'vue'
import { ticketRoute } from './ticketForm.js'

// The same numbers as the server finds in a note; a "#" typed before one belongs to it. Numbers inside an address stay text.
const NUMBER = /#?(?<![\w/=-])TKT-[0-9]{5,12}(?![\w-])/g
const BATCH = 50

const escaped = text => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
function withPeople(text, people) {
  if (!people.length) return [{ text }]
  const pattern = new RegExp('(@(?:' + [...people].sort((a, b) => b.length - a.length).map(escaped).join('|') + ')(?![\\p{L}\\p{N}_]))', 'u')
  return text.split(pattern).map((part, index) => index % 2 ? { text: part, person: true } : { text: part }).filter(part => part.text)
}

// A note's text in parts: plain text, ticket numbers with the text they were written as, and the "@Name" of `people`.
export function ticketParts(text, people = []) {
  const value = String(text || ''), parts = []
  let end = 0
  for (const match of value.matchAll(NUMBER)) {
    if (match.index > end) parts.push(...withPeople(value.slice(end, match.index), people))
    parts.push({ text: match[0], ticket: match[0].replace('#', '') })
    end = match.index + match[0].length
  }
  if (end < value.length) parts.push(...withPeople(value.slice(end), people))
  return parts
}

// A ticket has one address; outside the phone app it opens in a new tab, so the chat stays where it is.
export function ticketLink(name, sameTab = false) {
  return { href: ticketRoute(name), ...(sameTab ? {} : { target: '_blank', rel: 'noopener' }) }
}

// The ticket list behind "#" in a note, as picker options: number and title, then the status and whose ticket it is.
export function ticketSearch(api, context, statusLabel) {
  return async (query, signal) => {
    const { items } = await api('ticket_refs.search', { query, ...context() }, false, { signal })
    return items.map(row => ({ value: row.name, label: row.name + ' · ' + row.subject,
      description: [statusLabel(row), row.same_customer && 'Same customer'].filter(Boolean).join(' · ') }))
  }
}

// The tickets that the notes on the screen name. Everything asked for in one moment is one request, and a refresh asks
// again for what still shows. A ticket the user may not open has no entry and stays a plain number.
export function ticketRefStore(api, later = callback => setTimeout(callback, 0)) {
  const tickets = reactive(new Map()), shown = new Map(), waiting = new Set()
  let planned = false

  async function flush() {
    planned = false
    const names = [...waiting].filter(name => shown.has(name))
    waiting.clear()
    for (let start = 0; start < names.length; start += BATCH) {
      const batch = names.slice(start, start + BATCH)
      try {
        const { items } = await api('ticket_refs.resolve', { names: JSON.stringify(batch) })
        const found = new Map(items.map(row => [row.name, row]))
        for (const name of batch) found.has(name) ? tickets.set(name, found.get(name)) : tickets.delete(name)
      } catch { /* The numbers stay as they are; the next ticket event asks again. */ }
    }
  }
  function ask(names) {
    for (const name of names) waiting.add(name)
    if (!planned && waiting.size) { planned = true; later(flush) }
  }
  function show(names) {
    ask(names.filter(name => !shown.has(name)))
    for (const name of names) shown.set(name, (shown.get(name) || 0) + 1)
  }
  function hide(names) {
    for (const name of names) {
      const left = shown.get(name) - 1
      if (left) shown.set(name, left)
      else { shown.delete(name); tickets.delete(name) }
    }
  }
  return { tickets, show, hide, refresh: () => ask([...shown.keys()]) }
}
