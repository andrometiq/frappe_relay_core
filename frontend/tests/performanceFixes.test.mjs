import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { computed, effectScope, nextTick, reactive, ref, watch } from 'vue'
import { createScrollHold } from '../src/components/messages/scrollHold.js'
import { heldRefresh, listRefresh, realtimeRefreshQueue, scheduleEvent } from '../src/services/realtimeRefreshQueue.js'
import { sharedQueueCounts } from '../src/services/queueCounts.js'

test('Bottleneck #5: style.css bundles InterLatin and drops the 338 KB InterVariable fallback', async () => {
  const css = await readFile(new URL('../src/style.css', import.meta.url), 'utf8')
  assert.match(css, /InterLatin\.woff2/)
  assert.doesNotMatch(css, /InterVariable\.woff2/)
})

test('Bottleneck #2: linkedTitle and userCard coalesce staggered requests and dedupe in-flight calls', async t => {
  const previous = { fetch: globalThis.fetch, window: globalThis.window, document: globalThis.document, localStorage: globalThis.localStorage, matchMedia: globalThis.matchMedia, addEventListener: globalThis.addEventListener }
  const calls = []
  globalThis.localStorage = { getItem: () => null, setItem() {} }
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {} })
  globalThis.addEventListener = () => {}
  globalThis.window = { frappe: { csrf_token: 'local-fixture' }, matchMedia: globalThis.matchMedia, addEventListener() {} }
  globalThis.document = { documentElement: { dataset: {}, style: {} }, getElementById: () => null }
  globalThis.fetch = async url => {
    const method = url.split('/api/method/relay_core.')[1].split('?')[0]
    calls.push({ method, url })
    if (method === 'display.titles') {
      const records = JSON.parse(new URL(url, 'http://local').searchParams.get('records'))
      return Response.json({ message: { items: records.map(r => ({ ...r, title: r.name + ' Title' })) } })
    }
    if (method === 'user_profiles.cards') {
      const users = JSON.parse(new URL(url, 'http://local').searchParams.get('users'))
      return Response.json({ message: { items: users.map(u => ({ user: u, full_name: u })) } })
    }
    return Response.json({ message: {} })
  }
  t.after(() => Object.assign(globalThis, previous))

  const { linkedTitle } = await import('../src/services/linkedTitle.js')
  const { userCard } = await import('../src/services/userProfiles.js')

  linkedTitle('User', 'Administrator')
  userCard('Administrator')
  await new Promise(resolve => setTimeout(resolve, 5))
  linkedTitle('User', 'Administrator')
  linkedTitle('Customer', 'Acme')
  userCard('Administrator')
  userCard('agent@example.invalid')
  await new Promise(resolve => setTimeout(resolve, 40))

  const titleCalls = calls.filter(c => c.method === 'display.titles')
  const cardCalls = calls.filter(c => c.method === 'user_profiles.cards')
  assert.equal(titleCalls.length, 1, 'Staggered display.titles calls within 20ms coalesce into 1 HTTP request')
  assert.equal(cardCalls.length, 1, 'Staggered user_profiles.cards calls within 20ms coalesce into 1 HTTP request')
})

test('Bottleneck #1: own_reads updates queue counts and list optimistically without full reload', async () => {
  assert.equal(listRefresh(new Set(['own_reads'])), 'own_reads')
  assert.equal(listRefresh(new Set(['receipts', 'own_reads'])), 'own_reads')
  assert.equal(listRefresh(new Set(['own_reads', 'messages'])), 'loaded')

  const batches = []
  const queue = realtimeRefreshQueue(async batch => batches.push(batch), () => true, 5)
  scheduleEvent(queue, ['messages', 'reads', 'own_reads'], {
    kind: 'own_reads',
    method: 'business_inbox.mark_visible',
    values: { doctype: 'Customer', name: 'CUST-1' },
    result: { marked: ['RELAY-MSG-1'] },
  })
  await new Promise(resolve => setTimeout(resolve, 25))
  queue.dispose()
  assert.equal(batches.length, 1)
  assert.deepEqual([...batches[0].kinds], ['own_reads'])
  assert.equal(batches[0].ownReads.length, 1)
  assert.equal(batches[0].ownReads[0].method, 'business_inbox.mark_visible')

  let loading = true
  const delivered = []
  const held = heldRefresh(() => loading, batch => delivered.push(batch))
  held.refresh(batches[0])
  assert.equal(delivered.length, 0)
  loading = false
  held.release()
  assert.equal(delivered.length, 1)
  assert.equal(delivered[0].ownReads.length, 1)

  let reads = 0
  const acquire = sharedQueueCounts(async () => { reads++; return { unread: 3 } }, () => () => {})
  const lease = acquire('all', { rows: 'business' })
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(lease.counts.value.unread, 3)
  lease.adjustUnread(-1)
  assert.equal(lease.counts.value.unread, 2)
  assert.equal(reads, 1, 'Optimistic unread decrement triggers zero extra queue_counts.read calls')
  lease.release()
})

test('Bottleneck #1: scrollHold distinguishes programmatic resize scroll from user scroll', () => {
  const rows = Array.from({ length: 20 }, (_, i) => ({ name: 'M' + i, height: 50 }))
  let top = 0
  const node = {
    clientHeight: 300,
    get scrollHeight() { return rows.reduce((s, r) => s + r.height, 0) },
    get scrollTop() { return top },
    set scrollTop(v) { top = Math.max(0, Math.min(v, node.scrollHeight - 300)) },
    getBoundingClientRect: () => ({ top: 0, bottom: 300 }),
    querySelectorAll: () => rows.map((r, i) => {
      const start = rows.slice(0, i).reduce((s, x) => s + x.height, 0) - top
      return { dataset: { message: r.name }, getBoundingClientRect: () => ({ top: start, bottom: start + r.height }) }
    }),
  }
  const hold = createScrollHold(() => node)
  hold.toBottom()
  assert.equal(hold.scrolled(), false, 'Programmatic scroll from apply/toBottom is not a user scroll')
  rows[5].height += 120
  hold.apply()
  assert.equal(hold.scrolled(), false, 'ResizeObserver re-layout apply is not a user scroll')
  node.scrollTop = 200
  assert.equal(hold.scrolled(), true, 'Actual user scroll up returns true')
})

test('Bottleneck #1: useConversationPresence skips presence HTTP calls when no other viewers are present and ignores already-marked messages', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const original = { document: globalThis.document, window: globalThis.window }
  globalThis.document = { visibilityState: 'visible', hasFocus: () => true, getElementById: () => null }
  globalThis.window = { addEventListener() {}, removeEventListener() {} }
  t.after(() => Object.assign(globalThis, original))

  const source = (await readFile(new URL('../src/composables/useConversationPresence.js', import.meta.url), 'utf8'))
    .replace(/^import .*\n/gm, '').replace('export function', 'function')
  const calls = []
  const api = async (method, values) => {
    calls.push(method)
    if (method === 'business_inbox.mark_visible') return { marked: JSON.parse(values.messages) }
    return { users: [] }
  }
  const mounted = [], unmounted = []
  const make = new Function('useRealtimeRefresh', 'watchRoom', 'subscribeRoom', 'watchDocumentViewers', 'ref', 'watch', 'onMounted', 'onBeforeUnmount', 'coreApi',
    source + '\nreturn useConversationPresence;')
  const use = make(() => {}, watch, () => () => {}, () => () => {}, ref, watch, fn => mounted.push(fn), fn => unmounted.push(fn), api)

  const props = reactive({ contact: '', businessDoctype: 'Customer', businessName: 'CUST-1', visibleMessages: [], lastVisible: '' })
  const scope = effectScope()
  scope.run(() => use(props, () => {}))
  mounted.forEach(fn => fn())
  await Promise.resolve()
  assert.deepEqual(calls, [], 'Opening a business chat with no other viewers makes 0 presence calls')

  props.visibleMessages = ['RELAY-MSG-1', 'RELAY-MSG-2']
  props.lastVisible = 'RELAY-MSG-2'
  await nextTick()
  t.mock.timers.tick(1200)
  for (let i = 0; i < 5; i++) await Promise.resolve()
  assert.deepEqual(calls, ['business_inbox.mark_visible'], 'Marks visible without redundant presence call')

  // Simulate drawer toggle re-emitting a fresh array with the same already-marked message IDs
  props.visibleMessages = ['RELAY-MSG-1', 'RELAY-MSG-2']
  await nextTick()
  t.mock.timers.tick(2000)
  for (let i = 0; i < 5; i++) await Promise.resolve()
  assert.deepEqual(calls, ['business_inbox.mark_visible'], 'Re-emitting already-marked messages triggers zero extra calls')

  unmounted.forEach(fn => fn())
  scope.stop()
})
