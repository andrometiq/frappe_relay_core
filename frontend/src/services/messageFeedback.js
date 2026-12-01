// Feedback on a message a person or the Relay AI wrote. The server decides the author and who may give feedback.
export const MAX_FEEDBACK_FILES = 6
const VOICE_EXTENSIONS = { 'audio/webm': 'webm', 'audio/ogg': 'ogg', 'audio/mp4': 'm4a', 'audio/mpeg': 'mp3', 'audio/wav': 'wav' }

export function canGiveFeedback(message) {
  return Boolean(message?.feedback_allowed) && !message._pending
}

// A recorder type such as "audio/webm;codecs=opus" names the voice note's file; the server transcribes these formats.
export function voiceFileName(type) {
  const extension = VOICE_EXTENSIONS[String(type || '').split(';')[0].trim().toLowerCase()]
  if (!extension) throw Error('This browser records audio in a format Relay cannot transcribe.')
  return 'voice-note.' + extension
}

export function feedbackFileURL(file, download = false) {
  return '/api/method/relay_core.message_feedback.file?name=' + encodeURIComponent(file.name) + (download ? '&download=1' : '')
}

export function isFeedbackImage(file) {
  return /\.(png|jpe?g|webp|gif)$/i.test(file.file_name || '')
}

// The submission key covers the text and the chosen files by name and size, never their content.
export function feedbackSubmission(message, text, files) {
  return { message, text: text.trim(), files: files.map(file => [file.filename, file.size, Boolean(file.voice)]) }
}
