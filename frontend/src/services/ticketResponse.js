import { attachmentAccept, attachmentFormatError, attachmentMaxBytes, sizeError } from '../components/messages/attachmentFormats.js'
import { channelFeature } from './enabledChannels.js'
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
export function responseBlocked({ chat, kind, text, template, file }) {
  if (!chat) return 'Loading the ticket chat'
  if (!chat.kinds.includes(kind)) return 'Choose an approved template'
  if (kind === 'template') return template ? '' : 'Choose a template first'
  if (file) return fileProblem(file, text)
  if (!text.trim()) return 'Type an answer first'
  return [...text].length > 4096 ? 'The answer is too long' : ''
}

export function responseData({ kind, text, template, descriptors, parameters }) {
  if (kind === 'text') return { text }
  return { name: template.name, language: template.language, components: buildTemplateComponents(descriptors, parameters) }
}

const FILE_KINDS = ['photo', 'video', 'audio', 'document']
// An email carries its files in the mail itself, which the chat writes.
const formats = (capabilities, provider) => channelFeature(capabilities, provider, 'email_threading') ? [] : FILE_KINDS.filter(kind => channelFeature(capabilities, provider, 'media.' + kind))

// The file types the chat's channel takes, for the file picker; null when it takes none.
export function fileAccept(capabilities, provider) {
  const kinds = formats(capabilities, provider)
  return kinds.length ? kinds.map(kind => attachmentAccept(capabilities, provider, kind)).filter(Boolean).join(',') : null
}

// How a chosen file goes out, or why it cannot.
export function fileChoice(capabilities, provider, file) {
  const kinds = formats(capabilities, provider)
  const fitting = kinds.filter(kind => !attachmentFormatError(capabilities, provider, kind, file.name))
  if (!fitting.length) return { error: `${provider} does not take this type of file.` }
  const limit = kind => attachmentMaxBytes(capabilities, provider, kind)
  const kind = fitting.find(kind => !sizeError(file.size, limit(kind)))
  return kind ? { kind } : { error: sizeError(file.size, limit(fitting.at(-1)), 'The file') }
}

// The text goes with the file as its caption.
function fileProblem(file, text) {
  if (!text.trim()) return ''
  if (file.kind === 'audio') return 'An audio file goes without text. Send the text on its own.'
  return [...text].length > 1024 ? 'With a file, the text may have 1,024 characters' : ''
}

export const isDone = result => DONE.includes(result?.status)

export function responseNotice(result) {
  if (isDone(result)) return ''
  return result.error || (result.status === 'Rejected'
    ? 'Delivery was rejected. Read the answer again before sending another.'
    : 'The send outcome is unknown. Check delivery to follow this attempt.')
}
