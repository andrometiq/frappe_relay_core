import { ref } from 'vue'
import { randomUUID } from './crypto.js'

// Write it with AI: why the button is off, or what it does. Hidden without AI or a chat to answer.
export function aiDraftAction({ ticket, aiEnabled, state, error = '' }) {
  if (!aiEnabled || !ticket.can_edit || !ticket.contact) return null
  if (error) return { disabled: true, title: error }
  if (!state) return { disabled: true, title: 'Checking whether the AI can write…' }
  if (!state.available) return { disabled: true, title: state.reason }
  return { disabled: false, title: 'The AI writes a draft here. You check it and press Send. What you typed tells it what to say.' }
}

// The text with the draft below it.
export function addBelow(text, draft) {
  return text.trim() ? text.trimEnd() + '\n\n' + draft : draft
}

const LATE = 'The AI took too long. Nothing was sent. Try again, or write it yourself.'
const GONE = 'The draft is not there any more. Nothing was sent. Try again.'

// The draft of one ticket. The server writes it and says so by Socket.IO; `onText` gets the text once. Make one store per
// ticket and dispose it with its screen: an answer that comes later is dropped.
export function ticketDraftStore(api, name, { onText, newKey = randomUUID, later = setTimeout, never = clearTimeout }) {
  const state = ref(null), checkError = ref(''), writing = ref(''), error = ref('')
  let gone = false, timer
  function settle(message = '') { never(timer); writing.value = ''; error.value = message }
  function take(draft) {
    if (gone || !writing.value) return
    if (!draft || draft.id !== writing.value) return settle(GONE)
    never(timer)
    if (draft.status === 'Writing') {
      // One timer for a worker that never answers. It asks the server nothing but to drop the draft.
      timer = later(() => cancel(LATE), (draft.seconds + 5) * 1000)
      return
    }
    settle(draft.status === 'Failed' ? draft.error : '')
    if (draft.status === 'Ready') onText(draft.text)
  }
  // The state of the server: when the ticket opens, when its draft changed and once after a reconnect.
  async function read() {
    const asked = writing.value
    try {
      const result = await api('ticket_drafts.read', { name })
      if (gone) return
      state.value = { available: result.available, reason: result.reason }; checkError.value = ''
      if (asked && asked === writing.value) take(result.draft)
    } catch (e) { if (!gone) checkError.value = e.message }
  }
  async function start(hint) {
    if (writing.value) return
    const key = newKey()
    writing.value = key; error.value = ''
    try {
      const draft = await api('ticket_drafts.start', { name, draft: key, hint }, true)
      if (writing.value !== key) return
      writing.value = draft.id // Another window of the same person may have asked already.
      take(draft)
    } catch (e) { if (!gone && writing.value === key) settle(e.message) }
  }
  function cancel(message = '') {
    const draft = writing.value
    settle(message)
    if (draft) api('ticket_drafts.cancel', { name, draft }, true).catch(() => { /* It is dropped here in any case. */ })
  }
  function changed(event) {
    if (!writing.value) return
    if (event?.kind === 'reconnect' || event?.kind === 'ticket_draft' && event.ticket === name) read()
  }
  return { state, checkError, writing, error, read, start, cancel, changed, dispose() { gone = true; never(timer) } }
}
