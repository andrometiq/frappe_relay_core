import { buildTemplateComponents } from './templateParameters.js'

const DONE = ['Submitted', 'Queued']

// Why a text cannot go out now, in the words of the chat's own channel: its window, and a template only where it has them.
export function closedWindow(chat) {
  if (!chat || chat.kinds.includes('text')) return null
  const template = chat.kinds.includes('template')
  return { title: chat.window_hours ? `${chat.window_hours}-hour reply window closed` : `${chat.provider} takes no reply now`, template,
    text: template ? 'Send an approved template to continue.' : 'You can reply when the customer writes again.' }
}

// The send button says what is missing while it cannot send.
export function responseBlocked({ chat, kind, text, template }) {
  if (!chat) return 'Loading the ticket chat'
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
