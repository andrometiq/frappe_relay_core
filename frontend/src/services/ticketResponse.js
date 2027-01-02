import { buildTemplateComponents } from './templateParameters.js'

const KIND_LABELS = { text: 'Message', template: 'Approved template' }
const DONE = ['Submitted', 'Queued']

// The kinds the ticket's chat allows now, as the server lists them: text while its reply window is open, a template where it has them.
export function responseKinds(chat) {
  return (chat?.kinds || []).map(value => ({ value, label: KIND_LABELS[value] }))
}

export function windowNote(chat) {
  if (!chat.kinds.length) return `The ${chat.window_hours}-hour reply window is closed. You can reply when the customer writes again.`
  if (chat.provider !== 'WhatsApp') return `Replies on ${chat.provider} · ${chat.label}`
  return chat.window?.open
    ? 'The reply window is open. You can send a message or an approved template.'
    : 'More than 24 hours since the customer wrote. You can only send an approved template.'
}

// The send button says what is missing while it cannot send.
export function responseBlocked({ chat, kind, text, template }) {
  if (!chat) return 'Loading the ticket chat'
  if (!chat.kinds.length) return 'The reply window is closed'
  if (!chat.kinds.includes(kind)) return 'Choose an approved template'
  if (kind === 'template') return template ? '' : 'Choose a template first'
  if (!text.trim()) return 'Type a response first'
  return [...text].length > 4096 ? 'The response is too long' : ''
}

export function responseData({ kind, text, template, descriptors, parameters }) {
  if (kind === 'text') return { text }
  return { name: template.name, language: template.language, components: buildTemplateComponents(descriptors, parameters) }
}

export const isDone = result => DONE.includes(result?.status)

export function responseNotice(result) {
  if (isDone(result)) return ''
  return result.error || (result.status === 'Rejected'
    ? 'Delivery was rejected. Review the response before sending another.'
    : 'The send outcome is unknown. Check delivery to follow this attempt.')
}
