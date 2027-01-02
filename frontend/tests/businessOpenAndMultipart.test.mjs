import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { computed, effectScope, nextTick, reactive, ref, watch } from 'vue'
import { clearReadersCache, coreApi, postForm, seedReaders } from '../src/services/coreApi.js'
import { injectCapabilities, whatsappCapabilities } from './channelCapabilities.js'
import { channelCan, composerKinds, defaultSendSource } from '../src/services/enabledChannels.js'
import { resetRecipient } from '../src/services/recipientContext.js'
import { sha256Hex } from '../src/services/crypto.js'
import { messageData, objectValue } from '../src/components/messageContent.js'
import { coordinates } from '../src/components/formValidation.js'
import { composerActions, attachmentKinds, pollProblem } from '../src/services/composerActions.js'
import { compositionScope, telegramLimit, addressList, channelStatus, emailComposition } from '../src/services/channelComposition.js'
import { useStoredDraft } from '../src/composables/useStoredDraft.js'
import { attachmentMaxBytes, sizeError, sizeLabel } from '../src/components/messages/attachmentFormats.js'
import { businessScope } from '../src/services/businessScope.js'

const read = path => readFile(new URL('../src/' + path, import.meta.url), 'utf8')
const tick = () => new Promise(resolve => setImmediate(resolve))

const useMessagesSource = (await read('composables/useMessages.js'))
  .replace(/^import .*\n/gm, '')
  .replace('export function', 'const announceOwnSend = () => {}, recordOwnMessages = () => {}, closeRoute = () => {}, openRoute = () => {}\nfunction')
const makeUseMessages = new Function(
  'ref', 'computed', 'watch', 'onMounted', 'onBeforeUnmount', 'useRealtimeRefresh', 'coreApi', 'postForm', 'seedReaders',
  'resetRecipient', 'sha256Hex', 'randomUUID', 'messageData', 'objectValue', 'coordinates', 'inject', 'composerKinds', 'defaultSendSource',
  useMessagesSource + '\nreturn useMessages;',
)

const useThreadsSource = (await read('composables/useConversationThreads.js'))
  .replace(/^import .*\n/gm, '')
  .replace('export function', 'function')
const makeUseThreads = new Function('computed', 'ref', 'watch', 'coreApi', 'useRealtimeRefresh', useThreadsSource + '\nreturn useConversationThreads;')

const useNotesSource = (await read('composables/useThreadNotes.js'))
  .replace(/^import .*\n/gm, '')
  .replace('export function', 'function')
const makeUseNotes = new Function('ref', 'watch', 'coreApi', 'useRealtimeRefresh', useNotesSource + '\nreturn useThreadNotes;')

const composerSource = (await read('components/messages/MessageComposer.vue'))
  .split('<script setup>')[1].split('</script>')[0].replace(/^import .*\n/gm, '')

const emailComposerSource = (await read('components/messages/EmailComposer.vue'))
  .split('<script setup>')[1].split('</script>')[0].replace(/^import .*\n/gm, '')

const aiDialogSource = (await read('components/messages/AiReplyDialog.vue'))
  .split('<script setup>')[1].split('</script>')[0].replace(/^import .*\n/gm, '')

test('single-round-trip business_inbox.open hydrates messages, threads, notes, readers and avoids redundant calls', async t => {
  const previous = Object.fromEntries(['document', 'window', 'sessionStorage', 'location', 'fetch'].map(k => [k, globalThis[k]]))
  const memory = {}
  globalThis.document = { visibilityState: 'visible' }
  globalThis.window = { frappe: { csrf_token: 'tok-open' }, history: { pushState() {}, replaceState() {} } }
  globalThis.location = { hash: '#/messages?business_doctype=Customer&business_name=CUST-1&thread=T1' }
  globalThis.sessionStorage = Object.assign(memory, {
    getItem: k => memory[k], setItem: (k, v) => (memory[k] = v), removeItem: k => delete memory[k],
  })
  clearReadersCache()

  const calls = []
  const sampleMessages = [
    { name: 'RELAY-MSG-0000000010', relay_contact: 'RELAY-CON-1', channel: 'CH-WA', sender_endpoint: '919000000001', direction: 'Incoming', content: 'Hi', creation: '2026-12-19 09:00:00', provider_context: { provider: 'WhatsApp' } },
    { name: 'RELAY-MSG-0000000011', relay_contact: 'RELAY-CON-1', channel: 'CH-WA', sender_endpoint: '919000000001', direction: 'Outgoing', content: 'Hello!', creation: '2026-12-19 09:01:00', provider_context: { provider: 'WhatsApp' } },
  ]
  const sampleThreads = [
    { key: 'T1', relay_contact: 'RELAY-CON-1', channel: 'CH-WA', endpoint: '919000000001', provider: 'WhatsApp', unread: 1, first_unread: 'RELAY-MSG-0000000010', last_message: 'RELAY-MSG-0000000011' },
  ]
  const openPayload = {
    context: { name: 'CUST-1', title: 'Acme Textiles', doctype: 'Customer', doctype_label: 'Customer' },
    contacts: { items: [{ value: 'CON-1', label: 'Ravi' }], has_more: false },
    threads: { items: sampleThreads },
    active_thread: sampleThreads[0],
    messages: { items: sampleMessages, has_more: true, first: 'RELAY-MSG-0000000010', last: 'RELAY-MSG-0000000011', ingestion_cursor: 'RELAY-MSG-0000000011' },
    comments: { items: [{ name: 'RELAY-NOTE-0000000001', body: 'VIP buyer', creation: '2026-12-19 09:00:30' }] },
    pending: { items: [{ name: 'pending:MA-1', action: 'MA-1', scope: 'Customer:CUST-1', channel: 'CH-WA', sender_endpoint: '919000000001', _pending: true, status: 'Failed', creation: '2026-12-19 09:02:00' }], next: 'MA-1' },
    reply_window: { open: true, remaining_seconds: 5400, ai_reply: true },
    readers: { readers: [{ user: 'agent@example.invalid', last_read_message: 'RELAY-MSG-0000000011' }], more: false },
  }

  globalThis.fetch = async (url) => {
    const parsed = new URL(url, 'http://local.invalid')
    const method = parsed.pathname.split('/api/method/relay_core.')[1]
    const values = Object.fromEntries(parsed.searchParams)
    calls.push({ method, values })
    if (method === 'business_inbox.open') return Response.json({ message: openPayload })
    if (method === 'message_reads.cursors') return Response.json({ message: { readers: [{ user: 'fresh@example.invalid', last_read_message: 'RELAY-MSG-0000000011' }], more: false } })
    if (method === 'collaboration.comments') return Response.json({ message: { items: [{ name: 'RELAY-NOTE-0000000002', body: 'Other contact note' }] } })
    throw Error('Unexpected fetch: ' + method)
  }

  const scope = effectScope()
  t.after(() => { scope.stop(); clearReadersCache(); Object.assign(globalThis, previous) })

  let threads, notes, state, initialReplyWindow, initialReaders
  scope.run(() => {
    initialReplyWindow = ref(null)
    initialReaders = ref(null)
    const useMessages = makeUseMessages(ref, computed, watch, () => {}, () => {}, () => {}, coreApi, postForm, seedReaders,
      resetRecipient, sha256Hex, () => 'uuid-1', messageData, objectValue, coordinates, injectCapabilities, composerKinds, defaultSendSource)
    const useConversationThreads = makeUseThreads(computed, ref, watch, coreApi, () => {})
    const useThreadNotes = makeUseNotes(ref, watch, coreApi, () => {})

    state = useMessages({
      threads: true,
      onBusinessOpen(res) {
        threads.hydrate(res.threads, res.active_thread)
        notes.hydrate(res.comments, conversationContact.value)
        initialReplyWindow.value = res.reply_window ? { ...res.reply_window, _channel: state.channel.value, _endpoint: state.endpoint.value } : null
        initialReaders.value = res.readers != null ? (Array.isArray(res.readers) ? res.readers : (res.readers.readers || [])) : null
      },
    })
    threads = useConversationThreads(state)
    const conversationContact = computed(() => state.source.value?.relay_contact || state.selected.value || '')
    notes = useThreadNotes(conversationContact)
  })

  await state.openBusiness('Customer', 'CUST-1', false)
  await nextTick()
  await tick()

  assert.deepEqual(calls.map(c => c.method), ['business_inbox.open'], 'Opening a business record fires ONLY business_inbox.open')
  assert.deepEqual(calls[0].values, { business_doctype: 'Customer', business_name: 'CUST-1', thread: 'T1', limit: '50' })
  assert.equal(state.businessContext.value.title, 'Acme Textiles')
  assert.equal(state.channel.value, 'CH-WA')
  assert.equal(state.endpoint.value, '919000000001')
  assert.equal(state.rows.value.length, 2)
  assert.equal(state.more.value, true)
  assert.equal(state.source.value.name, 'RELAY-MSG-0000000011')
  assert.equal(state.firstUnread.value, 'RELAY-MSG-0000000010')
  assert.equal(state.pendingCursor.value, 'MA-1')
  assert.equal(state.displayRows.value.filter(r => r._pending).length, 1)
  assert.equal(threads.ready.value, true)
  assert.equal(threads.items.value.length, 1)
  assert.equal(threads.activeThread.value.key, 'T1')
  assert.equal(notes.items.value.length, 1)
  assert.equal(notes.items.value[0].body, 'VIP buyer')
  assert.equal(initialReplyWindow.value.remaining_seconds, 5400)
  assert.deepEqual(initialReaders.value, [{ user: 'agent@example.invalid', last_read_message: 'RELAY-MSG-0000000011' }])

  // Standalone seedReaders serves the first message_reads.cursors call from cache (one-shot), then hits server on refresh
  seedReaders(['RELAY-MSG-0000000010', 'RELAY-MSG-0000000011'], openPayload.readers)
  const seeded = await coreApi('message_reads.cursors', { messages: JSON.stringify(['RELAY-MSG-0000000010', 'RELAY-MSG-0000000011']) })
  assert.deepEqual(seeded.readers, [{ user: 'agent@example.invalid', last_read_message: 'RELAY-MSG-0000000011' }])
  assert.equal(calls.length, 1, 'Seeded message_reads.cursors served from cache without HTTP request')

  const refreshed = await coreApi('message_reads.cursors', { messages: JSON.stringify(['RELAY-MSG-0000000010', 'RELAY-MSG-0000000011']) })
  assert.deepEqual(refreshed.readers, [{ user: 'fresh@example.invalid', last_read_message: 'RELAY-MSG-0000000011' }])
  assert.equal(calls.filter(c => c.method === 'message_reads.cursors').length, 1)

  // Switching to a different contact still loads notes normally
  state.source.value = { ...sampleMessages[1], relay_contact: 'RELAY-CON-2' }
  await nextTick()
  await tick()
  assert.equal(calls.filter(c => c.method === 'collaboration.comments').length, 1)
  assert.equal(notes.items.value[0].body, 'Other contact note')
})

test('business_inbox.open 404 falls back cleanly to legacy context, pending, and threads endpoints', async t => {
  const previous = Object.fromEntries(['document', 'window', 'sessionStorage', 'location'].map(k => [k, globalThis[k]]))
  globalThis.document = { visibilityState: 'visible' }
  globalThis.window = { history: { pushState() {}, replaceState() {} } }
  globalThis.location = { hash: '' }
  globalThis.sessionStorage = { getItem() {}, setItem() {}, removeItem() {} }

  const calls = []
  const api = async (method, values) => {
    calls.push({ method, values })
    if (method === 'business_inbox.open') throw Object.assign(Error('Not found'), { status: 404 })
    if (method === 'business_inbox.context') return { name: 'CUST-2', title: 'Legacy Corp' }
    if (method === 'messaging.pending_messages') return { items: [] }
    if (method === 'conversation_threads.threads') return { items: [{ key: 'T2', channel: 'CH-1', endpoint: '9111' }] }
    throw Error('Unexpected: ' + method)
  }

  const scope = effectScope()
  t.after(() => { scope.stop(); Object.assign(globalThis, previous) })

  const { state, threads } = scope.run(() => {
    const useMessages = makeUseMessages(ref, computed, watch, () => {}, () => {}, () => {}, api, postForm, seedReaders,
      resetRecipient, sha256Hex, () => 'uuid-2', messageData, objectValue, coordinates, injectCapabilities, composerKinds, defaultSendSource)
    const useConversationThreads = makeUseThreads(computed, ref, watch, api, () => {})
    const state = useMessages({ threads: true })
    const threads = useConversationThreads(state)
    return { state, threads }
  })

  await state.openBusiness('Customer', 'CUST-2', false)
  await nextTick()
  await tick()

  assert.equal(state.businessContext.value.title, 'Legacy Corp')
  assert.equal(state.loadFailed.value, null)
  assert.equal(threads.ready.value, true)
  assert.equal(threads.items.value.length, 1)
  assert.ok(calls.some(c => c.method === 'business_inbox.open'))
  assert.ok(calls.some(c => c.method === 'business_inbox.context'))
  assert.ok(calls.some(c => c.method === 'messaging.pending_messages'))
  assert.ok(calls.some(c => c.method === 'conversation_threads.threads'))
})

test('MessageComposer skips messaging.reply_window when initialReplyWindow is hydrated, then checks on live refresh', async t => {
  const old = Object.fromEntries(['document', 'sessionStorage'].map(k => [k, globalThis[k]]))
  const storage = new Map(), cleanups = []
  globalThis.document = { getElementById: () => ({ dataset: { user: 'local-u' } }), visibilityState: 'visible' }
  globalThis.sessionStorage = { getItem: k => storage.get(k), setItem: (k, v) => storage.set(k, v), removeItem: k => storage.delete(k) }

  const calls = []
  const source = ref({ name: 'MSG-1', channel: 'CH-WA', relay_contact: 'CON-1', sender_endpoint: '91900', provider_context: { provider: 'WhatsApp' } })
  const state = Object.fromEntries(Object.entries({
    selected: '', businessType: 'Customer', businessName: 'CUST-1', rows: [], attachment: null, quoting: false, kind: 'text', body: '',
    latitude: '', longitude: '', contactName: '', phone: '', pollQuestion: '', pollOptions: ['', ''], busy: false, uploading: false, sending: 0, error: '',
  }).map(([k, v]) => [k, ref(v)]))
  Object.assign(state, {
    source,
    sourceContext: computed(() => source.value.provider_context),
    kinds: computed(() => composerKinds(whatsappCapabilities, source.value.provider_context)),
    cancelReply: () => (state.quoting.value = false),
    send: () => {},
    uploadAttachment: async () => true,
  })
  const props = reactive({
    mode: 'reply',
    initialReplyWindow: { open: true, remaining_seconds: 1500, ai_reply: true, _channel: 'CH-WA', _endpoint: '91900' },
  })
  const base = {
    computed, reactive, ref, watch, nextTick, onBeforeUnmount: fn => cleanups.push(fn), onMounted: () => {}, useStoredDraft, defineAsyncComponent: () => ({}),
    defineProps: () => props, defineEmits: () => () => {}, useMobileLayout: () => ref(false), useRealtimeRefresh: () => {},
    coreApi: async (method, values) => { calls.push({ method, values }); return { open: false, ai_reply: false } },
    useWhatsAppIdentity: () => ({ identity: ref(null), load: () => {} }), channelCan, channelOffText: p => `${p} off`,
    compositionScope, telegramLimit, composerActions, attachmentKinds, pollProblem, messageData, sha256Hex,
    messagesKey: 'messages',
    inject: (key, fallback) => key === 'messages' ? state : key === 'relayCapabilities' ? ref(whatsappCapabilities) : fallback,
    setInterval: () => 0, clearInterval: () => {}, setTimeout: () => 0, clearTimeout: () => {},
    attachmentFormatError: () => '', formatBytes: () => '', attachmentMaxBytes, sizeError, sizeLabel,
  }
  const scope = effectScope()
  t.after(() => { cleanups.forEach(fn => fn()); scope.stop(); Object.assign(globalThis, old) })
  const view = scope.run(() => new Function(...Object.keys(base), composerSource + '\nreturn { windowState, windowHint, aiReply, closed, checkWindow };')(...Object.values(base)))
  await nextTick()
  await tick()

  assert.equal(calls.length, 0, 'Hydrated initialReplyWindow skips redundant messaging.reply_window call')
  assert.equal(view.windowState.value.open, true)
  assert.equal(view.aiReply.value, true)
  assert.match(view.windowHint.value, /25 min/)

  await view.checkWindow(true)
  assert.equal(calls.length, 1)
  assert.equal(calls[0].method, 'messaging.reply_window')
  assert.equal(view.closed.value, true)
})

test('postForm sends FormData with CSRF token and no manual Content-Type header', async t => {
  const previous = { fetch: globalThis.fetch, window: globalThis.window }
  t.after(() => Object.assign(globalThis, previous))
  globalThis.window = { frappe: { csrf_token: 'csrf-multipart-123' } }

  let captured
  globalThis.fetch = async (url, options) => {
    captured = { url, options }
    return Response.json({ message: { name: 'FILE-99', filename: 'invoice.pdf', size: 5 } })
  }

  const form = new FormData()
  form.append('message', 'RELAY-MSG-0000000001')
  form.append('filename', 'invoice.pdf')
  form.append('file', new File([new Uint8Array([1, 2, 3, 4, 5])], 'invoice.pdf', { type: 'application/pdf' }), 'invoice.pdf')

  const result = await postForm('attachments.upload', form)
  assert.deepEqual(result, { name: 'FILE-99', filename: 'invoice.pdf', size: 5 })
  assert.equal(captured.url, '/api/method/relay_core.attachments.upload')
  assert.equal(captured.options.method, 'POST')
  assert.equal(captured.options.credentials, 'same-origin')
  assert.equal(captured.options.headers['X-Frappe-CSRF-Token'], 'csrf-multipart-123')
  assert.equal('Content-Type' in captured.options.headers, false, 'Browser sets multipart boundary automatically')
  assert.ok(captured.options.body instanceof FormData)
  assert.equal(captured.options.body.get('message'), 'RELAY-MSG-0000000001')
  assert.equal(captured.options.body.get('filename'), 'invoice.pdf')
  assert.equal(captured.options.body.get('file').name, 'invoice.pdf')
})

test('useMessages, EmailComposer and AiReplyDialog send real File objects via multipart FormData without FileReader', async t => {
  const previous = Object.fromEntries(['document', 'window', 'sessionStorage', 'location', 'FileReader'].map(k => [k, globalThis[k]]))
  const storage = new Map()
  globalThis.document = { visibilityState: 'visible', getElementById: () => ({ dataset: { user: 'u1' } }) }
  globalThis.window = { frappe: { csrf_token: 'tok' }, history: { pushState() {}, replaceState() {} } }
  globalThis.location = { hash: '' }
  globalThis.sessionStorage = { getItem: k => storage.get(k), setItem: (k, v) => storage.set(k, v), removeItem: k => storage.delete(k) }
  globalThis.FileReader = class { readAsDataURL() { throw Error('FileReader must not be used for binary File uploads') } }

  const formCalls = []
  const fakePostForm = async (method, formData) => {
    formCalls.push({ method, entries: [...formData.entries()] })
    return { name: 'FILE-' + formCalls.length, filename: formData.get('filename'), size: formData.get('file').size }
  }
  const fakeApi = async method => {
    if (method === 'api.conversation_channels') return { items: [{ value: 'CH-1' }] }
    if (method === 'inbox.view_state') return {}
    if (method === 'messaging.pending_messages') return { items: [] }
    if (method === 'api.messages') return { items: [{ name: 'MSG-1', channel: 'CH-1', direction: 'Incoming', sender_endpoint: '9190', provider_context: { provider: 'WhatsApp' } }], first: 'MSG-1', last: 'MSG-1', ingestion_cursor: 'MSG-1', has_more: false }
    throw Error('Unexpected JSON coreApi call: ' + method)
  }

  const scope = effectScope()
  t.after(() => { scope.stop(); Object.assign(globalThis, previous) })

  const sampleFile = new File(['hello-pdf'], 'quote.pdf', { type: 'application/pdf' })

  // 1. useMessages.uploadAttachment
  const msgState = scope.run(() => makeUseMessages(
    ref, computed, watch, () => {}, () => {}, () => {}, fakeApi, fakePostForm, seedReaders,
    resetRecipient, sha256Hex, () => 'u', messageData, objectValue, coordinates, injectCapabilities, composerKinds, defaultSendSource,
  )())
  await msgState.open('CON-1')
  assert.equal(await msgState.uploadAttachment(sampleFile), true)
  assert.equal(msgState.attachment.value.name, 'FILE-1')
  assert.equal(formCalls[0].method, 'attachments.upload')
  assert.equal(formCalls[0].entries.find(([k]) => k === 'message')[1], 'MSG-1')
  assert.equal(formCalls[0].entries.find(([k]) => k === 'filename')[1], 'quote.pdf')
  assert.ok(formCalls[0].entries.find(([k]) => k === 'file')[1] instanceof File)

  // 2. EmailComposer.attach
  const anchor = { name: 'EMAIL-1', channel: 'CH-EMAIL', sender_endpoint: 'a@b.invalid', provider_context: { provider: 'Email' }, message_data: { email: { subject: 'Hi' } } }
  const emailView = scope.run(() => new Function(
    'computed', 'reactive', 'ref', 'watch', 'inject', 'onMounted', 'onBeforeUnmount', 'messagesKey',
    'coreApi', 'postForm', 'randomUUID', 'addressList', 'channelStatus', 'compositionScope', 'emailComposition', 'useStoredDraft', 'useRealtimeRefresh',
    'defineProps', 'defineEmits', 'useMobileLayout', 'sizeLabel', 'composerActions',
    emailComposerSource + '\nreturn { draft, attach, error };',
  )(
    computed, reactive, ref, watch,
    key => key === 'messages' ? { source: ref(anchor), busy: ref(false), beginEmail: () => ({}), finishEmail: async () => {} } : ref({ max_file_bytes: 1024 * 1024 }),
    () => {}, () => {}, 'messages', fakeApi, fakePostForm, () => 'r1', addressList, channelStatus, compositionScope, emailComposition, useStoredDraft, () => {},
    () => ({ mode: 'reply' }), () => () => {}, () => ref(false), sizeLabel, composerActions,
  ))
  await emailView.attach({ target: { files: [sampleFile], value: 'quote.pdf' } })
  assert.equal(emailView.error.value, '')
  assert.equal(emailView.draft.attachments.length, 1)
  assert.equal(formCalls[1].method, 'attachments.upload')
  assert.equal(formCalls[1].entries.find(([k]) => k === 'message')[1], 'EMAIL-1')
  assert.ok(formCalls[1].entries.find(([k]) => k === 'file')[1] instanceof File)

  // 3. AiReplyDialog.upload
  const aiView = scope.run(() => new Function(
    'computed', 'ref', 'watch', 'coreApi', 'postForm', 'stableSubmission', 'formatBytes', 'randomUUID', 'businessScope',
    'defineModel', 'defineProps', 'defineEmits',
    aiDialogSource + '\nreturn { files, choose, error };',
  )(
    computed, ref, watch, fakeApi, fakePostForm, async (_k, _p, fn) => fn('k'), () => '9 B', () => 'k1', businessScope,
    () => ref(true), () => ({ contact: 'RELAY-CON-1', windowOpen: true }), () => () => {},
  ))
  await aiView.choose({ target: { files: [sampleFile], value: 'quote.pdf' } })
  assert.equal(aiView.files.value.length, 1)
  assert.equal(aiView.files.value[0].status, 'done')
  assert.equal(aiView.files.value[0].name, 'FILE-3')
  assert.equal(formCalls[2].method, 'ai_reply.upload')
  assert.equal(formCalls[2].entries.find(([k]) => k === 'contact')[1], 'RELAY-CON-1')
  assert.equal(formCalls[2].entries.find(([k]) => k === 'filename')[1], 'quote.pdf')
  assert.ok(formCalls[2].entries.find(([k]) => k === 'file')[1] instanceof File)
})

test('ConnectedMessages wires onBusinessOpen hydration, initialReplyWindow and initialReaders', async () => {
  const connected = await read('components/ConnectedMessages.vue')
  assert.match(connected, /useMessages\(\{ threads: true, onBusinessOpen \}\)/)
  assert.match(connected, /threads\.hydrate\(res\.threads, res\.active_thread\)/)
  assert.match(connected, /threadNotes\.hydrate\(res\.comments, conversationContact\.value\)/)
  assert.match(connected, /:initial-reply-window="initialReplyWindow"/)
  assert.match(connected, /:initial-readers="initialReaders"/)
})
