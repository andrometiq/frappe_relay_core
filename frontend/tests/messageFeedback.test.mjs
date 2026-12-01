import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { canGiveFeedback, feedbackFileURL, feedbackSubmission, isFeedbackImage, learnNote, recorderType, transcriptNote, voiceFileName } from '../src/services/messageFeedback.js'

const read = path => readFile(new URL('../src/' + path, import.meta.url), 'utf8')

test('only a message the server allows takes feedback, never a pending send', () => {
  assert.equal(canGiveFeedback({ name: 'M1', feedback_allowed: true }), true)
  assert.equal(canGiveFeedback({ name: 'M1', feedback_allowed: false }), false)
  assert.equal(canGiveFeedback({ name: 'M1' }), false, 'A row without the server flag takes none')
  assert.equal(canGiveFeedback({ name: 'pending:1', feedback_allowed: true, _pending: true }), false)
})

test('a recording names its file by the recorder format the server transcribes', () => {
  assert.equal(voiceFileName('audio/webm;codecs=opus'), 'voice-note.webm')
  assert.equal(voiceFileName('audio/ogg; codecs=opus'), 'voice-note.ogg')
  assert.equal(voiceFileName('audio/mp4'), 'voice-note.m4a')
  assert.throws(() => voiceFileName('video/x-matroska'), /cannot transcribe/)
  assert.throws(() => voiceFileName(''), /cannot transcribe/)
})

test('feedback files are read through the checked endpoint', () => {
  assert.equal(feedbackFileURL({ name: 'a b' }), '/api/method/relay_core.message_feedback.file?name=a%20b')
  assert.equal(feedbackFileURL({ name: 'F1' }, true), '/api/method/relay_core.message_feedback.file?name=F1&download=1')
  assert.equal(isFeedbackImage({ file_name: 'Screen.PNG' }), true)
  assert.equal(isFeedbackImage({ file_name: 'bill.pdf' }), false)
})

test('the submission key covers text and file names and sizes, not file content', () => {
  const files = [{ filename: 'voice-note.webm', size: 9, voice: true, file: 'raw' }, { filename: 'a.png', size: 3 }]
  assert.deepEqual(feedbackSubmission('M1', ' Shorter ', files),
    { message: 'M1', text: 'Shorter', files: [['voice-note.webm', 9, true], ['a.png', 3, false]] })
})

test('the thread offers feedback in the message menu and updates live without polling', async () => {
  const thread = await read('components/messages/MessageThread.vue'), box = await read('components/messages/MessageFeedback.vue')
  assert.match(thread, /if \(canGiveFeedback\(message\)\)\s+items\.push\(.*\{ label: "Feedback"/)
  assert.match(thread, /<MessageFeedback v-if="message\.feedback\?\.length \|\| feedbackTarget === message\.name"/)
  assert.match(box, /coreApi\('message_feedback\.add'/)
  for (const source of [thread, box]) assert.doesNotMatch(source, /setInterval|setTimeout\([^)]*message_feedback/)
})

test('a feedback notification opens its message', async () => {
  const inbox = await read('components/NotificationInbox.vue')
  assert.match(inbox, /row\.message\s*\? "\/messages\?message=" \+ encodeURIComponent\(row\.message\)/)
})

test('the recorder prefers Ogg Opus, then WebM, then the browser default', async () => {
  assert.equal(recorderType(() => true), 'audio/ogg;codecs=opus')
  assert.equal(recorderType(type => type.startsWith('audio/webm')), 'audio/webm;codecs=opus')
  assert.equal(recorderType(() => false), '')
  assert.match(await read('components/messages/MessageFeedback.vue'), /new MediaRecorder\(stream, type \? \{ mimeType: type \} : undefined\)/)
})

test('feedback that was not learned says why, after save and under the message', async () => {
  assert.equal(learnNote({ learned: false, learn_reason: 'AI features are off' }), 'Saved, but not learned: AI features are off')
  assert.equal(learnNote({ learned: true, learn_reason: null }), '')
  assert.equal(learnNote({ learned: false, learn_reason: '' }), '', 'A voice note still being transcribed has no reason yet')
  const box = await read('components/messages/MessageFeedback.vue')
  assert.match(box, /if \(learnNote\(saved\)\) toast\(learnNote\(saved\)\)/)
  assert.match(box, /<small v-if="learnNote\(item\)"/)
})

test('a voice note says when it is being transcribed or could not be', async () => {
  assert.equal(transcriptNote({ transcript_status: 'Pending' }), 'Transcribing voice note…')
  assert.equal(transcriptNote({ transcript_status: 'Unavailable' }), 'Voice note not transcribed: transcription is off')
  assert.equal(transcriptNote({ transcript_status: 'Failed' }), 'Voice note could not be transcribed')
  assert.equal(transcriptNote({ transcript_status: 'Completed', transcript: 'Say sir' }), '')
  assert.equal(transcriptNote({ transcript_status: '' }), '', 'Feedback without a voice note has no note')
  assert.match(await read('components/messages/MessageFeedback.vue'), /v-else-if="transcriptNote\(item\)"/)
})
