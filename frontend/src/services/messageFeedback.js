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

// Ogg Opus first: the transcriber reads Ogg without ffprobe, and AI models accept it more often than WebM.
const RECORDER_TYPES = ['audio/ogg;codecs=opus', 'audio/webm;codecs=opus', 'audio/webm']
export function recorderType(isSupported) {
  return RECORDER_TYPES.find(type => isSupported(type)) || ''
}

// Feedback on an AI reply that was saved without a learned fact says why.
export function learnNote(feedback) {
  return feedback?.learn_reason ? 'Saved, but not learned: ' + feedback.learn_reason : ''
}

const TRANSCRIPT_NOTES = { Pending: 'Transcribing voice note…', Unavailable: 'Voice note not transcribed: transcription is off',
  Failed: 'Voice note could not be transcribed' }
export function transcriptNote(feedback) {
  return feedback?.transcript ? '' : TRANSCRIPT_NOTES[feedback?.transcript_status] || ''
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
