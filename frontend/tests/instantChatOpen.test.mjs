import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { computed, effectScope, nextTick, ref, watch } from 'vue'
import { injectCapabilities } from './channelCapabilities.js'
import { composerKinds, defaultSendSource } from '../src/services/enabledChannels.js'
import { resetRecipient } from '../src/services/recipientContext.js'
import { sha256Hex } from '../src/services/crypto.js'
import { messageData, objectValue } from '../src/components/messageContent.js'
import { coordinates } from '../src/components/formValidation.js'

const read = path => readFile(new URL('../src/' + path, import.meta.url), 'utf8')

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

const deferred = () => {
  let resolve, reject
  const promise = new Promise((done, fail) => { resolve = done; reject = fail })
  return { promise, resolve, reject }
}

const msg = (id, text, channel = 'CH-WA', endpoint = '919000000001') => ({
  name: id,
  relay_contact: 'RELAY-CON-' + endpoint,
  channel,
  sender_endpoint: endpoint,
  direction: 'Incoming',
  content: text,
  creation: '2026-12-20 10:00:00',
  provider_context: { provider: 'WhatsApp' },
})

const businessPayload = (name, title, messages) => {
  const thread = {
    key: `T-${name}`,
    relay_contact: `RELAY-CON-${name}`,
    channel: 'CH-WA',
    endpoint: '919000000001',
    provider: 'WhatsApp',
    unread: 0,
    last_message: messages.at(-1)?.name || '',
  }
  return {
    context: { name, title, doctype: 'Members', doctype_label: 'Members', grouping_value: 'South › Tirupur', groups: [{ value: 'South' }, { value: 'Tirupur' }] },
    contacts: { items: [{ value: 'CON-' + name, label: 'Owner' }] },
    threads: { items: [thread] },
    active_thread: thread,
    messages: { items: messages, has_more: false, has_newer: false, first: messages[0]?.name || null, last: messages.at(-1)?.name || null, ingestion_cursor: messages.at(-1)?.name || 'RELAY-MSG-0000000000' },
    comments: { items: [] },
    pending: { items: [], next: null },
    reply_window: { open: true, remaining_seconds: 3600, ai_reply: false },
    readers: { readers: [], more: false },
  }
}

function setup(t, handler, { threads = true, onBusinessOpen = null } = {}) {
  const previous = Object.fromEntries(['document', 'window', 'sessionStorage', 'location'].map(k => [k, globalThis[k]]))
  const memory = {}
  globalThis.document = { visibilityState: 'visible' }
  globalThis.window = { history: { pushState() {}, replaceState() {} } }
  globalThis.location = { hash: '#/messages' }
  globalThis.sessionStorage = Object.assign(memory, {
    getItem: k => memory[k], setItem: (k, v) => (memory[k] = v), removeItem: k => delete memory[k],
  })

  const calls = []
  const api = (method, values, write, options) => {
    const entry = { method, values, signal: options?.signal || null }
    calls.push(entry)
    return handler(method, values, entry)
  }

  const scope = effectScope()
  t.after(() => { scope.stop(); Object.assign(globalThis, previous) })

  const state = scope.run(() => {
    const useMessages = makeUseMessages(
      ref, computed, watch, () => {}, () => {}, () => {}, api, null, null,
      resetRecipient, sha256Hex, () => 'uuid-1', messageData, objectValue, coordinates, injectCapabilities, composerKinds, defaultSendSource,
    )
    return useMessages({ threads, onBusinessOpen })
  })
  return { state, calls, scope, api }
}

test('tapping a business row seeds optimistic header (title, doctype, group breadcrumb, channels) at 0ms before API resolves', async t => {
  const gate = deferred()
  const { state } = setup(t, (method) => {
    if (method === 'business_inbox.open') return gate.promise
    throw Error('Unexpected: ' + method)
  })

  const opening = state.openBusiness('Members', {
    name: 'MEM-00512',
    label: 'SREE SAKTHI KNITS',
    doctype_label: 'Members',
    grouping_value: 'South › Tirupur',
    groups: [{ value: 'South' }, { value: 'Tirupur' }],
    threads: [
      { channel: 'CH-WA', provider: 'WhatsApp', endpoint: '919000000001', unread: true },
      { channel: 'CH-MAIL', provider: 'Email', endpoint: 'sales@sakthi.invalid', unread: false },
    ],
  }, false)

  // Synchronously at 0ms — before any await or network response!
  assert.equal(state.businessType.value, 'Members')
  assert.equal(state.businessName.value, 'MEM-00512')
  assert.equal(state.busy.value, true)
  assert.equal(state.businessContext.value.title, 'SREE SAKTHI KNITS')
  assert.equal(state.businessContext.value.doctype_label, 'Members')
  assert.equal(state.businessContext.value.grouping_value, 'South › Tirupur')
  assert.deepEqual(state.businessContext.value.groups, [{ value: 'South' }, { value: 'Tirupur' }])
  assert.equal(state.businessContext.value.channels.length, 2)
  assert.equal(state.businessContext.value._optimistic, true)

  const payload = businessPayload('MEM-00512', 'SREE SAKTHI KNITS', [msg('RELAY-MSG-0000000001', 'Hello')])
  gate.resolve(payload)
  await opening

  assert.equal(state.busy.value, false)
  assert.equal(state.businessContext.value._optimistic, undefined)
  assert.equal(state.rows.value.length, 1)
  assert.equal(state.rows.value[0].content, 'Hello')
})

test('rapid taps between chats never block on busy, abort stale requests via AbortController, and drop late responses', async t => {
  const gates = {}
  const { state, calls } = setup(t, (method, values, entry) => {
    if (method === 'business_inbox.open') {
      const d = deferred()
      gates[values.business_name] = { ...d, signal: entry.signal }
      return d.promise
    }
    throw Error('Unexpected: ' + method)
  })

  // Tap A, then immediately tap B, then immediately tap C while A & B are still in flight
  const pA = state.openBusiness('Members', { name: 'MEM-A', label: 'Chat A' }, false)
  assert.equal(state.businessName.value, 'MEM-A')
  assert.equal(state.busy.value, true)
  assert.equal(gates['MEM-A'].signal.aborted, false)

  const pB = state.openBusiness('Members', { name: 'MEM-B', label: 'Chat B' }, false)
  assert.equal(gates['MEM-A'].signal.aborted, true, 'Chat A fetch was aborted on tapping Chat B')
  assert.equal(state.businessName.value, 'MEM-B')
  assert.equal(state.businessContext.value.title, 'Chat B')

  const pC = state.openBusiness('Members', { name: 'MEM-C', label: 'Chat C' }, false)
  assert.equal(gates['MEM-B'].signal.aborted, true, 'Chat B fetch was aborted on tapping Chat C')
  assert.equal(gates['MEM-C'].signal.aborted, false)
  assert.equal(state.businessName.value, 'MEM-C')
  assert.equal(state.businessContext.value.title, 'Chat C')
  assert.equal(state.busy.value, true)

  // Chat A rejects with AbortError, Chat B resolves LATE after Chat C
  gates['MEM-A'].reject(Object.assign(Error('Aborted'), { name: 'AbortError' }))
  await pA
  assert.equal(state.busy.value, true, 'Aborted Chat A must not clear Chat C busy state')
  assert.equal(state.error.value, '', 'AbortError must not surface as a user error')
  assert.equal(state.loadFailed.value, null)

  gates['MEM-C'].resolve(businessPayload('MEM-C', 'Chat C', [msg('RELAY-MSG-0000000030', 'From C')]))
  await pC
  assert.equal(state.busy.value, false)
  assert.equal(state.rows.value[0].content, 'From C')

  // Late response from Chat B arrives AFTER Chat C finished
  gates['MEM-B'].resolve(businessPayload('MEM-B', 'Chat B', [msg('RELAY-MSG-0000000020', 'Stale B')]))
  await pB
  assert.equal(state.businessName.value, 'MEM-C')
  assert.equal(state.businessContext.value.title, 'Chat C')
  assert.equal(state.rows.value[0].content, 'From C', 'Stale response from Chat B must never overwrite Chat C')
  assert.equal(calls.length, 3)
})

test('LRU cache (cap 10) renders re-opened recent chats at 0ms with stale-while-revalidate and evicts oldest on 11th chat', async t => {
  const pending = new Map()
  const versions = new Map()
  const hydratedEvents = []

  const { state } = setup(t, (method, values) => {
    if (method === 'business_inbox.open') {
      const key = values.business_name
      if (pending.has(key)) {
        const d = deferred()
        pending.set(key, d)
        return d.promise
      }
      const ver = versions.get(key) || 1
      const rows = [msg(`RELAY-MSG-${key}-1`, `Initial ${key}`)]
      if (ver > 1) rows.push(msg(`RELAY-MSG-${key}-2`, `Fresh ${key}`))
      return Promise.resolve(businessPayload(key, `Title ${key}`, rows))
    }
    throw Error('Unexpected: ' + method)
  }, {
    onBusinessOpen(_res, meta) { hydratedEvents.push(meta) },
  })

  // Open 10 distinct chats (fills LRU cache to capacity 10)
  for (let i = 1; i <= 10; i++) {
    await state.openBusiness('Members', { name: `MEM-${i}`, label: `Title MEM-${i}` }, false)
  }

  // Re-open MEM-1 (cache HIT): pause network to inspect 0ms synchronous state!
  versions.set('MEM-1', 2)
  pending.set('MEM-1', null)
  const reopen1 = state.openBusiness('Members', { name: 'MEM-1', label: 'Title MEM-1' }, false)

  // Synchronously at 0ms BEFORE network returns: real cached messages & header are ALREADY rendered!
  assert.equal(state.busy.value, false, 'Cache hit must not show blocking loading state')
  assert.equal(state.revalidating.value, true, 'Silent background revalidation is in flight')
  assert.equal(state.businessContext.value.title, 'Title MEM-1')
  assert.deepEqual(state.rows.value.map(r => r.content), ['Initial MEM-1'])
  assert.equal(hydratedEvents.at(-1).fromCache, true)

  // Background revalidation returns fresh message
  pending.get('MEM-1').resolve(businessPayload('MEM-1', 'Title MEM-1', [
    msg('RELAY-MSG-MEM-1-1', 'Initial MEM-1'),
    msg('RELAY-MSG-MEM-1-2', 'Fresh MEM-1'),
  ]))
  pending.delete('MEM-1')
  await reopen1
  assert.equal(state.revalidating.value, false)
  assert.deepEqual(state.rows.value.map(r => r.content), ['Initial MEM-1', 'Fresh MEM-1'])

  // Opening an 11th distinct chat evicts MEM-2 (the LRU entry, since MEM-1 was just touched!)
  await state.openBusiness('Members', { name: 'MEM-11', label: 'Title MEM-11' }, false)

  // Re-opening MEM-2 must now be a cache MISS (busy=true, empty rows until network resolves)
  pending.set('MEM-2', null)
  const reopen2 = state.openBusiness('Members', { name: 'MEM-2', label: 'Title MEM-2' }, false)
  assert.equal(state.busy.value, true, 'Evicted LRU entry MEM-2 should be a cache miss')
  assert.deepEqual(state.rows.value, [])
  pending.get('MEM-2').resolve(businessPayload('MEM-2', 'Title MEM-2', [msg('RELAY-MSG-MEM-2-1', 'Reloaded MEM-2')]))
  pending.delete('MEM-2')
  await reopen2
  assert.deepEqual(state.rows.value.map(r => r.content), ['Reloaded MEM-2'])

  // Re-opening MEM-1 is STILL a cache HIT (was kept hot by LRU touch)
  pending.set('MEM-1', null)
  const reopen1Again = state.openBusiness('Members', { name: 'MEM-1', label: 'Title MEM-1' }, false)
  assert.equal(state.busy.value, false)
  assert.deepEqual(state.rows.value.map(r => r.content), ['Initial MEM-1', 'Fresh MEM-1'])
  pending.get('MEM-1').resolve(businessPayload('MEM-1', 'Title MEM-1', [
    msg('RELAY-MSG-MEM-1-1', 'Initial MEM-1'),
    msg('RELAY-MSG-MEM-1-2', 'Fresh MEM-1'),
  ]))
  await reopen1Again
})

test('permission revocation (403) during background revalidation wipes cached messages and clears LRU cache', async t => {
  let deny = false
  const { state } = setup(t, (method, values) => {
    if (method === 'business_inbox.open') {
      if (deny) return Promise.reject(Object.assign(Error('Not permitted'), { status: 403 }))
      return Promise.resolve(businessPayload(values.business_name, 'Secret Org', [msg('RELAY-MSG-1', 'Private')]))
    }
    throw Error('Unexpected: ' + method)
  })

  await state.openBusiness('Members', { name: 'MEM-SEC', label: 'Secret Org' }, false)
  assert.equal(state.rows.value.length, 1)

  await state.openBusiness('Members', { name: 'MEM-OTHER', label: 'Other' }, false)
  deny = true
  await state.openBusiness('Members', { name: 'MEM-SEC', label: 'Secret Org' }, false)

  assert.deepEqual(state.rows.value, [], '403 revocation must clear cached messages')
  assert.equal(state.error.value, 'Not permitted')
  assert.equal(state.loadFailed.value.status, 403)
})

test('clearSelection aborts in-flight navigation and resets busy immediately', async t => {
  let activeSignal = null
  const gate = deferred()
  const { state } = setup(t, (method, _values, entry) => {
    if (method === 'business_inbox.open') {
      activeSignal = entry.signal
      return gate.promise
    }
    throw Error('Unexpected: ' + method)
  })

  const opening = state.openBusiness('Members', { name: 'MEM-BACK', label: 'Going Back' }, false)
  assert.equal(state.busy.value, true)
  assert.equal(activeSignal.aborted, false)

  state.clearSelection(false)
  assert.equal(activeSignal.aborted, true, 'Going back must abort the in-flight chat load')
  assert.equal(state.busy.value, false)
  assert.equal(state.businessName.value, '')

  gate.resolve(businessPayload('MEM-BACK', 'Going Back', [msg('RELAY-MSG-99', 'Should drop')]))
  await opening
  assert.equal(state.businessName.value, '')
  assert.deepEqual(state.rows.value, [])
})

test('useConversationThreads aborts stale requests on rapid scope switches and serves cached threads on re-open', async t => {
  const gates = {}
  const calls = []
  const api = (method, values, _write, options) => {
    calls.push({ method, values, signal: options?.signal || null })
    if (method === 'conversation_threads.threads') {
      const key = values.contact || values.name
      if (gates[key] === 'defer') {
        const d = deferred()
        gates[key] = { ...d, signal: options?.signal }
        return d.promise
      }
      return Promise.resolve({ items: [{ key: `T-${key}`, channel: 'CH-WA', endpoint: '9190' }] })
    }
    throw Error('Unexpected: ' + method)
  }

  const scope = effectScope()
  t.after(() => scope.stop())

  const selected = ref('')
  const threads = scope.run(() => {
    const useThreads = makeUseThreads(computed, ref, watch, api, () => {})
    return useThreads({ selected, businessType: ref(''), businessName: ref('') })
  })

  gates['CON-1'] = 'defer'
  selected.value = 'CON-1'
  await nextTick()
  assert.equal(gates['CON-1'].signal.aborted, false)

  selected.value = 'CON-2'
  await nextTick()
  assert.equal(gates['CON-1'].signal.aborted, true, 'Switching contact aborts stale threads request')
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(threads.items.value[0].key, 'T-CON-2')

  // Switch away and back to CON-2: cached threads render synchronously before revalidation completes!
  gates['CON-2'] = 'defer'
  selected.value = 'CON-3'
  await nextTick()
  selected.value = 'CON-2'
  await nextTick()
  assert.equal(threads.items.value[0].key, 'T-CON-2', 'Cached threads render immediately on re-open')
  assert.equal(threads.loading.value, false)
  gates['CON-2'].resolve({ items: [{ key: 'T-CON-2', channel: 'CH-WA', endpoint: '9190' }] })
})

test('UI components wire instant non-blocking tap, alternating bubble skeleton, optimistic channel badges, and idle chunk preload', async () => {
  const [connected, row, directory, thread, skeleton, businessDir] = await Promise.all([
    read('components/ConnectedMessages.vue'),
    read('components/messages/InboxRow.vue'),
    read('components/messages/InboxDirectory.vue'),
    read('components/messages/MessageThread.vue'),
    read('components/messages/ThreadSkeleton.vue'),
    read('components/messages/BusinessDirectory.vue'),
  ])

  assert.doesNotMatch(row, /:disabled="busy"/, 'InboxRow must never disable tapping chats while another chat loads')
  assert.match(row, /touch-action:manipulation/)
  assert.doesNotMatch(businessDir, /:disabled="busy"/, 'BusinessDirectory tiles must never block tapping while busy')
  assert.match(businessDir, /touch-action:manipulation/)

  assert.match(connected, /import ThreadSkeleton from "\.\/messages\/ThreadSkeleton\.vue"/)
  assert.match(connected, /<ThreadSkeleton v-else-if="!threadOpen && !noThreads"/)
  assert.match(connected, /optimisticChannels/)
  assert.match(connected, /conversation-header-channels/)
  assert.match(connected, /composer-loading-bar/)
  assert.match(connected, /scheduleChatChunkPrefetch/)
  assert.doesNotMatch(connected, /function openContact\(contact[^)]*\)\s*\{\s*if \(busy\.value\) return/)

  assert.match(thread, /import ThreadSkeleton from "\.\/ThreadSkeleton\.vue"/)
  assert.match(thread, /<ThreadSkeleton v-if="busy && !rows\.length"/)

  assert.match(skeleton, /thread-skeleton-row is-in/)
  assert.match(skeleton, /thread-skeleton-row is-out/)
  assert.match(skeleton, /prefers-reduced-motion: reduce/)

  assert.match(directory, /threads: Array\.isArray\(row\.threads\)/)
})
