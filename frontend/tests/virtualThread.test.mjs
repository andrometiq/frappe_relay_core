import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { effectScope, nextTick, reactive, ref } from 'vue'
import {
  DEFAULT_OVERSCAN,
  ESTIMATED_HEIGHTS,
  VIRTUAL_THRESHOLD,
  buildOffsets,
  computePrependDelta,
  computeResizeDelta,
  computeScrollToIndex,
  computeVisibleRange,
  estimateRowHeight,
  findIndexAtOffset,
  useVirtualThread,
} from '../src/components/messages/useVirtualThread.js'
import { createScrollHold } from '../src/components/messages/scrollHold.js'

const textRow = (i, extra = {}) => ({ name: `M${i}`, content: `Hello message ${i}`, direction: i % 2 ? 'Outgoing' : 'Incoming', ...extra })
const emailRow = i => ({ name: `E${i}`, content: 'Subject line', provider_context: JSON.stringify({ provider: 'Email' }) })
const mediaRow = (i, kind = 'image') => ({ name: `P${i}`, message_type: kind, content: '' })
const noteRow = i => ({ name: `N${i}`, note: { body: 'Internal note', author_name: 'Asha' } })

test('small-list bypass renders all rows directly with zero spacers when rows.length <= 24', () => {
  assert.equal(VIRTUAL_THRESHOLD, 24)
  assert.equal(DEFAULT_OVERSCAN, 6)

  for (const count of [0, 1, 3, 12, 24]) {
    const rows = Array.from({ length: count }, (_, i) => textRow(i))
    const { offsets, totalHeight } = buildOffsets(rows)
    const range = computeVisibleRange({ count, offsets, scrollTop: 100, clientHeight: 400 })
    assert.equal(range.isVirtualized, false, `count=${count} must bypass virtualization`)
    assert.equal(range.startIndex, 0)
    assert.equal(range.endIndex, count)
    assert.equal(range.topPad, 0)
    assert.equal(range.bottomPad, 0)
    assert.equal(range.totalHeight, totalHeight)
  }

  // At 25 rows (> 24), virtualization activates cleanly.
  const rows25 = Array.from({ length: 25 }, (_, i) => textRow(i))
  const { offsets } = buildOffsets(rows25)
  const range25 = computeVisibleRange({ count: 25, offsets, scrollTop: 0, clientHeight: 400 })
  assert.equal(range25.isVirtualized, true)
  assert.ok(range25.endIndex < 25, 'only visible + overscan rows render at 25 rows')
})

test('estimateRowHeight returns smart defaults by row type and structural add-ons', () => {
  assert.equal(estimateRowHeight(textRow(1)), ESTIMATED_HEIGHTS.text)
  assert.equal(estimateRowHeight(emailRow(1)), ESTIMATED_HEIGHTS.email)
  assert.equal(estimateRowHeight(mediaRow(1, 'image')), ESTIMATED_HEIGHTS.media)
  assert.equal(estimateRowHeight(mediaRow(2, 'video')), ESTIMATED_HEIGHTS.media)
  assert.equal(estimateRowHeight(noteRow(1)), ESTIMATED_HEIGHTS.note)
  assert.equal(estimateRowHeight({ _divider: true }), ESTIMATED_HEIGHTS.divider)

  // Add-ons (day divider, unread divider, number tag, group header) add cleanly.
  const withExtras = estimateRowHeight(textRow(5), {
    dividers: new Map([['M5', 'Today']]),
    unread: 'M5',
    numberTags: { M5: '+91 98765' },
    starts: new Set(['M5']),
  })
  assert.equal(
    withExtras,
    ESTIMATED_HEIGHTS.text + ESTIMATED_HEIGHTS.divider + ESTIMATED_HEIGHTS.unread + ESTIMATED_HEIGHTS.numberTag + ESTIMATED_HEIGHTS.groupHead,
  )
})

test('binary search and computeVisibleRange cap rendered rows across 1,000+ variable-height messages', () => {
  const rows = Array.from({ length: 1200 }, (_, i) => {
    if (i % 15 === 0) return emailRow(i)
    if (i % 7 === 0) return mediaRow(i)
    if (i % 11 === 0) return noteRow(i)
    return textRow(i)
  })
  const { offsets, heights, totalHeight } = buildOffsets(rows)

  // Verify prefix offsets invariant.
  assert.equal(offsets.length, rows.length + 1)
  assert.equal(offsets[0], 0)
  assert.equal(offsets[rows.length], totalHeight)

  // Binary search edge cases.
  assert.equal(findIndexAtOffset(offsets, -50), 0)
  assert.equal(findIndexAtOffset(offsets, 0), 0)
  assert.equal(findIndexAtOffset(offsets, totalHeight + 100), rows.length - 1)

  // Check exact binary search lookup at every 37th row's midpoint.
  for (let i = 0; i < rows.length; i += 37) {
    const mid = offsets[i] + heights[i] / 2
    assert.equal(findIndexAtOffset(offsets, mid), i)
  }

  // Scroll through top, middle, and bottom of a 600px viewport.
  for (const scrollTop of [0, Math.floor(totalHeight * 0.5), totalHeight - 600]) {
    const range = computeVisibleRange({ count: rows.length, offsets, scrollTop, clientHeight: 600, overscan: 6 })
    const rendered = range.endIndex - range.startIndex
    assert.equal(range.isVirtualized, true)
    assert.ok(rendered >= 8 && rendered <= 26, `expected ~16-22 rendered rows at scrollTop=${scrollTop}, got ${rendered}`)
    const renderedHeight = offsets[range.endIndex] - offsets[range.startIndex]
    assert.equal(Math.round(range.topPad + renderedHeight + range.bottomPad), Math.round(totalHeight))
  }
})

test('variable height cache updates recompute offsets and computeResizeDelta adjusts only above anchor/viewport', () => {
  const rows = Array.from({ length: 50 }, (_, i) => textRow(i))
  const heightCache = new Map()
  const before = buildOffsets(rows, heightCache)
  assert.equal(before.totalHeight, 50 * 72)

  // Row M10 grows from 72px to 272px (+200px) after image loads.
  heightCache.set('M10', 272)
  const after = buildOffsets(rows, heightCache)
  assert.equal(after.totalHeight, 50 * 72 + 200)
  assert.equal(after.offsets[10], 10 * 72)
  assert.equal(after.offsets[11], 10 * 72 + 272)

  // Resize above anchor M20 -> produces exact +200 delta.
  assert.equal(
    computeResizeDelta('M10', 72, 272, 'M20', before.offsets, before.indexByKey, 1400),
    200,
  )
  // Resize AT anchor M20 or below anchor M25 -> produces 0 delta (no jump).
  assert.equal(
    computeResizeDelta('M20', 72, 272, 'M20', before.offsets, before.indexByKey, 1400),
    0,
  )
  assert.equal(
    computeResizeDelta('M25', 72, 272, 'M20', before.offsets, before.indexByKey, 1400),
    0,
  )
  // Without an explicit anchor, falls back to viewport scrollTop comparison.
  assert.equal(
    computeResizeDelta('M5', 72, 172, null, before.offsets, before.indexByKey, 500),
    100,
  )
  assert.equal(
    computeResizeDelta('M15', 72, 172, null, before.offsets, before.indexByKey, 500),
    0,
  )
})

test('computePrependDelta calculates exact height delta when older pages prepend', () => {
  const existing = Array.from({ length: 50 }, (_, i) => textRow(i + 50))
  const older = [
    ...Array.from({ length: 10 }, (_, i) => emailRow(i)),
    ...Array.from({ length: 40 }, (_, i) => textRow(i + 10)),
  ]
  const heightCache = new Map([['E0', 300], ['M10', 110]])
  const combined = [...older, ...existing]

  const expected = 300 + 9 * 220 + 110 + 39 * 72
  assert.equal(computePrependDelta(existing, combined, heightCache), expected)

  // Appending newer rows at the bottom yields 0 prepend delta.
  const appended = [...existing, textRow(100), textRow(101)]
  assert.equal(computePrependDelta(existing, appended, heightCache), 0)

  // Completely replaced row set (Go to latest) yields 0 prepend delta.
  const replaced = Array.from({ length: 50 }, (_, i) => textRow(i + 500))
  assert.equal(computePrependDelta(existing, replaced, heightCache), 0)
})

test('scroll-to-index jump and scrollHold resolveOffset jump to unmounted virtual rows', () => {
  const rows = Array.from({ length: 200 }, (_, i) => (i % 10 === 0 ? mediaRow(i) : textRow(i)))
  const { offsets, indexByKey } = buildOffsets(rows)

  // Scroll-to-index math.
  assert.equal(computeScrollToIndex(0, offsets, 20), 0)
  assert.equal(computeScrollToIndex(120, offsets, 20), offsets[120] - 20)
  assert.equal(computeScrollToIndex(-1, offsets, 20), null)
  assert.equal(computeScrollToIndex(200, offsets, 20), null)

  // scrollHold with resolveOffset jumps directly to an unmounted row, and rejects missing rows.
  let scrollTop = offsets[190]
  const mounted = new Set(['M185', 'M186', 'M190'])
  const viewport = {
    clientHeight: 600,
    scrollHeight: offsets[200],
    get scrollTop() { return scrollTop },
    set scrollTop(v) { scrollTop = Math.max(0, Math.min(v, offsets[200] - 600)) },
    getBoundingClientRect: () => ({ top: 0, bottom: 600 }),
    querySelectorAll: () => [...mounted].map(name => ({
      dataset: { message: name },
      getBoundingClientRect: () => ({ top: offsets[indexByKey.get(name)] - scrollTop, bottom: offsets[indexByKey.get(name) + 1] - scrollTop }),
    })),
  }

  const hold = createScrollHold(() => viewport, () => true, {
    resolveOffset: name => {
      const idx = indexByKey.get(name)
      return idx === undefined ? null : offsets[idx]
    },
  })

  // Missing message keeps existing bottom hold.
  assert.equal(hold.toMessage('DOES-NOT-EXIST', 20), false)
  assert.equal(hold.isAtBottom, true)

  // Unmounted message M42 resolves via offsets[] and updates scrollTop.
  assert.equal(hold.toMessage('M42', 20), true)
  assert.equal(hold.isAtBottom, false)
  assert.equal(scrollTop, offsets[indexByKey.get('M42')] - 20)
  assert.equal(hold.scrolled(), false, 'programmatic virtual jump is not treated as user scroll')

  // Once M42 mounts in DOM with slight measurement drift (+14px), apply() corrects exact pixel offset.
  mounted.clear()
  mounted.add('M42')
  const origQsa = viewport.querySelectorAll
  viewport.querySelectorAll = () => [{
    dataset: { message: 'M42' },
    getBoundingClientRect: () => ({ top: 34, bottom: 106 }), // 14px drift from target offset 20
  }]
  const beforeApply = scrollTop
  assert.equal(hold.apply(), true)
  assert.equal(scrollTop, beforeApply + 14)
  viewport.querySelectorAll = origQsa
})

test('useVirtualThread composable manages shared ResizeObserver, heightCache, and prepend delta', async t => {
  const originalRO = globalThis.ResizeObserver
  const originalGCS = globalThis.getComputedStyle
  let observerInstances = 0
  let latestCallback = null
  const observedSet = new Set()

  globalThis.ResizeObserver = class MockResizeObserver {
    constructor(cb) { observerInstances++; latestCallback = cb }
    observe(el) { observedSet.add(el) }
    unobserve(el) { observedSet.delete(el) }
    disconnect() { observedSet.clear() }
  }
  globalThis.getComputedStyle = () => ({ marginTop: '8px', marginBottom: '0px' })
  t.after(() => {
    globalThis.ResizeObserver = originalRO
    globalThis.getComputedStyle = originalGCS
  })

  const rowsRef = ref(Array.from({ length: 120 }, (_, i) => textRow(i + 50)))
  const viewportRef = ref({ scrollTop: 0, clientHeight: 500 })
  const heightsByKey = new Map([['M50', 120], ['M51', 90]])
  const elementCache = new Map()
  const contentRef = ref({
    querySelectorAll() {
      return virtual.visibleRows.value.map(row => {
        if (!elementCache.has(row.name)) {
          elementCache.set(row.name, {
            dataset: { vrowKey: row.name },
            getBoundingClientRect: () => ({ height: heightsByKey.get(row.name) ?? 72 }),
          })
        }
        return elementCache.get(row.name)
      })
    },
  })

  const heightEvents = []
  let atBottom = false
  const scope = effectScope()
  const virtual = scope.run(() => useVirtualThread({
    rows: rowsRef,
    viewport: viewportRef,
    content: contentRef,
    isAtBottom: () => atBottom,
    anchorKey: () => 'M55',
    onHeightChange: evt => heightEvents.push(evt),
  }))
  t.after(() => scope.stop())

  virtual.syncViewport()
  virtual.syncObservers()
  await nextTick()

  // Single shared ResizeObserver observing only the mounted slice (~13-16 rows, NOT all 120!).
  assert.equal(observerInstances, 1)
  assert.equal(virtual.isVirtualized.value, true)
  assert.ok(virtual.visibleRows.value.length <= 24, `expected <= 24 visible rows, got ${virtual.visibleRows.value.length}`)
  assert.equal(observedSet.size, virtual.visibleRows.value.length)

  // Measured height includes marginTop (120 + 8 = 128).
  assert.equal(virtual.heightCache.get('M50'), 128)

  // ResizeObserver callback updates heightCache when M51 grows to 192 + 8 = 200 (+102 above anchor M55).
  heightsByKey.set('M51', 192)
  latestCallback([{ target: elementCache.get('M51') }])
  assert.equal(virtual.heightCache.get('M51'), 200)
  assert.equal(heightEvents.at(-1).aboveDelta, 102)

  // Prepending 50 older rows shifts virtual scrollTop & records pendingPrependDelta so M55 stays mounted.
  const older = Array.from({ length: 50 }, (_, i) => textRow(i))
  rowsRef.value = [...older, ...rowsRef.value]
  await nextTick()
  const delta = virtual.consumePendingPrependDelta()
  assert.equal(delta, 50 * 72)
  assert.ok(virtual.visibleRows.value.some(r => r.name === 'M55'), 'anchored row M55 stays mounted across prepend')
  assert.equal(virtual.consumePendingPrependDelta(), 0, 'delta is consumed once')
})

test('MessageThread.vue supports optional initialReaders hydration without breaking reader dedup', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const source = await readFile(new URL('../src/components/messages/MessageThread.vue', import.meta.url), 'utf8')
  const script = source.split('<script setup>')[1].split('</script>')[0].replace(/^import .*\n/gm, '')

  const apiCalls = []
  const realtimeHandlers = []
  const props = reactive({
    rows: [{ name: 'M1', content: 'Hi' }, { name: 'M2', content: 'There' }],
    selected: 'CONTACT-1',
    notes: [],
    initialReaders: [{ user: 'asha@example.invalid', last_read_message: 'M2' }],
  })
  const cleanups = []
  const scope = effectScope()
  const globals = {
    ref,
    computed: (await import('vue')).computed,
    watch: (await import('vue')).watch,
    nextTick,
    defineProps: () => props,
    defineEmits: () => () => {},
    inject: (_, fallback) => fallback,
    useMobileLayout: () => ref(false),
    useRealtimeRefresh: (_a, _b, fn) => { if (typeof fn === 'function') realtimeHandlers.push(fn) },
    useLoadMore: () => ref(null),
    useMessageInfo: () => ({ close() {} }),
    coreApi: async (method, args) => { apiCalls.push([method, args]); return { readers: [{ user: 'ravi@example.invalid', last_read_message: 'M2' }] } },
    createScrollHold: () => ({ apply() {}, toBottom() {}, toMessage() { return true }, scrolled() { return false }, isAtBottom: true }),
    onMounted() {},
    onBeforeUnmount: fn => cleanups.push(fn),
    document: { visibilityState: 'hidden', removeEventListener() {} },
    window: { removeEventListener() {} },
    navigator: {},
  }
  const state = scope.run(() => new Function(...Object.keys(globals), script + '\nreturn { readersByMessage };')(...Object.values(globals)))
  t.after(() => { scope.stop(); cleanups.forEach(fn => fn()) })

  t.mock.timers.tick(200)
  await Promise.resolve()
  assert.equal(apiCalls.length, 0, 'initialReaders skips the redundant initial message_reads.cursors RPC')
  assert.equal(state.readersByMessage.value.M2?.[0]?.user, 'asha@example.invalid')

  // Realtime reads event still forces a fresh RPC.
  realtimeHandlers[0]()
  t.mock.timers.tick(200)
  await Promise.resolve()
  await Promise.resolve()
  assert.equal(apiCalls.length, 1)
  assert.equal(apiCalls[0][0], 'message_reads.cursors')
  assert.equal(state.readersByMessage.value.M2?.[0]?.user, 'ravi@example.invalid')
})
