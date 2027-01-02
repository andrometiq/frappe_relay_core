import { ref, computed, watch, getCurrentScope, onScopeDispose, toValue } from 'vue'
import { messageData } from '../messageContent.js'
import { contextOf } from './threadIndex.js'

export const VIRTUAL_THRESHOLD = 24
export const DEFAULT_OVERSCAN = 6

export const ESTIMATED_HEIGHTS = {
  text: 72,
  email: 220,
  media: 260,
  note: 104,
  divider: 36,
  unread: 36,
  numberTag: 26,
  groupHead: 24,
}

const MEDIA_KINDS = new Set([
  'image',
  'photo',
  'video',
  'document',
  'audio',
  'voice',
  'sticker',
  'media',
  'file',
  'animation',
])

// Estimates the rendered height (in px) of a single thread row before ResizeObserver measures it.
export function estimateRowHeight(row, meta = {}) {
  if (!row) return ESTIMATED_HEIGHTS.text
  if (row._divider || row.type === 'divider') return ESTIMATED_HEIGHTS.divider

  let height
  if (row.note) {
    height = ESTIMATED_HEIGHTS.note
  } else {
    const data = messageData(row)
    const provider = contextOf(row).provider
    if (data.email || provider === 'Email') {
      height = ESTIMATED_HEIGHTS.email
    } else if (
      MEDIA_KINDS.has(String(data.kind || '').toLowerCase()) ||
      MEDIA_KINDS.has(String(row.message_type || '').toLowerCase()) ||
      Boolean(data.attachment || row.attachment)
    ) {
      height = ESTIMATED_HEIGHTS.media
    } else {
      height = ESTIMATED_HEIGHTS.text
      const text = typeof row.content === 'string'
        ? row.content
        : (typeof data.text === 'string' ? data.text : '')
      if (text.length > 100) {
        const newlines = (text.match(/\n/g) || []).length
        const extraLines = Math.min(8, Math.floor((text.length - 100) / 70) + newlines)
        height += extraLines * 20
      }
    }
  }

  const key = row.name
  if (key) {
    if (meta.hasDivider || meta.dividers?.has(key)) height += ESTIMATED_HEIGHTS.divider
    if (meta.isUnread || meta.unread === key) height += ESTIMATED_HEIGHTS.unread
    if (meta.hasNumberTag || meta.numberTags?.[key]) height += ESTIMATED_HEIGHTS.numberTag
    if (!row.note && (meta.isGroupStart || meta.starts?.has(key))) height += ESTIMATED_HEIGHTS.groupHead
  }
  return height
}

// Builds prefix offsets (length = rows.length + 1), per-row heights, totalHeight, and O(1) key->index lookup.
export function buildOffsets(rows, heightCache = null, meta = {}) {
  const list = rows || []
  const count = list.length
  const offsets = new Float64Array(count + 1)
  const heights = new Float64Array(count)
  const indexByKey = new Map()

  let running = 0
  for (let i = 0; i < count; i++) {
    const row = list[i]
    const key = row?.name
    if (key !== undefined && key !== null) indexByKey.set(key, i)
    const cached = heightCache && key !== undefined ? heightCache.get(key) : undefined
    const h = Number.isFinite(cached) && cached > 0 ? cached : estimateRowHeight(row, meta)
    heights[i] = h
    offsets[i] = running
    running += h
  }
  offsets[count] = running

  return {
    rows: list,
    offsets,
    heights,
    totalHeight: running,
    indexByKey,
  }
}

// Binary search: returns the index of the first row whose bottom (offsets[i + 1]) is > scrollOffset.
export function findIndexAtOffset(offsets, scrollOffset) {
  const count = offsets.length - 1
  if (count <= 0 || scrollOffset <= 0) return 0
  if (scrollOffset >= offsets[count]) return count - 1

  let low = 0
  let high = count - 1
  while (low < high) {
    const mid = (low + high) >> 1
    if (offsets[mid + 1] > scrollOffset) high = mid
    else low = mid + 1
  }
  return low
}

// Computes the rendered slice [startIndex, endIndex) and top/bottom spacer heights.
// Bypasses virtualization completely when count <= threshold (24 rows).
export function computeVisibleRange({
  count,
  offsets,
  scrollTop = 0,
  clientHeight = 0,
  overscan = DEFAULT_OVERSCAN,
  threshold = VIRTUAL_THRESHOLD,
}) {
  if (!count || count <= 0) {
    return {
      isVirtualized: false,
      startIndex: 0,
      endIndex: 0,
      topPad: 0,
      bottomPad: 0,
      totalHeight: 0,
    }
  }
  const totalHeight = offsets[count] || 0
  if (count <= threshold) {
    return {
      isVirtualized: false,
      startIndex: 0,
      endIndex: count,
      topPad: 0,
      bottomPad: 0,
      totalHeight,
    }
  }

  const viewTop = Math.max(0, Math.min(scrollTop, totalHeight))
  const viewBottom = Math.min(totalHeight, viewTop + Math.max(0, clientHeight))

  const firstVisible = findIndexAtOffset(offsets, viewTop)
  const lastVisible = findIndexAtOffset(offsets, viewBottom)
  const startIndex = Math.max(0, firstVisible - overscan)
  const endIndex = Math.min(count, lastVisible + overscan + 1)

  const topPad = offsets[startIndex]
  const bottomPad = Math.max(0, totalHeight - offsets[endIndex])

  return {
    isVirtualized: true,
    startIndex,
    endIndex,
    topPad,
    bottomPad,
    totalHeight,
  }
}

// Computes the exact scrollTop delta when older rows are prepended before prevRows[0].
export function computePrependDelta(prevRows, nextRows, heightCache = null, meta = {}) {
  if (!prevRows?.length || !nextRows?.length) return 0
  const prevFirstKey = prevRows[0]?.name
  if (prevFirstKey === undefined || prevFirstKey === null) return 0
  if (nextRows[0]?.name === prevFirstKey) return 0

  let prependCount = -1
  for (let i = 1; i < nextRows.length; i++) {
    if (nextRows[i]?.name === prevFirstKey) {
      prependCount = i
      break
    }
  }
  if (prependCount <= 0) return 0

  let delta = 0
  for (let i = 0; i < prependCount; i++) {
    const row = nextRows[i]
    const cached = heightCache && row?.name !== undefined ? heightCache.get(row.name) : undefined
    delta += Number.isFinite(cached) && cached > 0 ? cached : estimateRowHeight(row, meta)
  }
  return delta
}

// Computes the scrollTop adjustment needed when a row changes height above the current anchor/viewport.
export function computeResizeDelta(rowKey, oldHeight, newHeight, anchorKey, offsets, indexByKey, scrollTop) {
  const delta = newHeight - oldHeight
  if (!Number.isFinite(delta) || Math.abs(delta) < 0.5) return 0
  const rowIndex = indexByKey?.get(rowKey)
  if (rowIndex === undefined) return 0

  if (anchorKey !== null && anchorKey !== undefined) {
    const anchorIndex = indexByKey.get(anchorKey)
    if (anchorIndex !== undefined) {
      return rowIndex < anchorIndex ? delta : 0
    }
  }
  return offsets[rowIndex + 1] <= scrollTop ? delta : 0
}

// Computes the scrollTop target to bring row at `index` to `offset` px from the viewport top.
export function computeScrollToIndex(index, offsets, offset = 20) {
  const count = offsets.length - 1
  if (index < 0 || index >= count) return null
  return Math.max(0, offsets[index] - offset)
}

function measureOuterHeight(el) {
  const rect = el.getBoundingClientRect()
  const height = rect.height || el.offsetHeight || 0
  if (height <= 0) return 0
  let margins = 0
  if (typeof getComputedStyle === 'function') {
    const style = getComputedStyle(el)
    margins = (parseFloat(style.marginTop) || 0) + (parseFloat(style.marginBottom) || 0)
  }
  return height + margins
}

// Vue composable providing variable-height virtual scrolling for MessageThread.vue.
export function useVirtualThread({
  rows,
  viewport,
  content,
  dividers = null,
  starts = null,
  unread = null,
  numberTags = null,
  overscan = DEFAULT_OVERSCAN,
  threshold = VIRTUAL_THRESHOLD,
  isAtBottom = () => false,
  anchorKey = () => null,
  onHeightChange = null,
}) {
  const heightCache = new Map()
  const cacheVersion = ref(0)
  const scrollTop = ref(0)
  const clientHeight = ref(600)
  let pendingPrependDelta = 0
  let rowObserver = null
  const observed = new Set()

  const meta = () => ({
    dividers: toValue(dividers) || null,
    starts: toValue(starts) || null,
    unread: toValue(unread) || '',
    numberTags: toValue(numberTags) || null,
  })

  const layout = computed(() => {
    void cacheVersion.value
    return buildOffsets(toValue(rows) || [], heightCache, meta())
  })

  const range = computed(() => computeVisibleRange({
    count: layout.value.rows.length,
    offsets: layout.value.offsets,
    scrollTop: scrollTop.value,
    clientHeight: clientHeight.value,
    overscan,
    threshold,
  }))

  const isVirtualized = computed(() => range.value.isVirtualized)
  const startIndex = computed(() => range.value.startIndex)
  const endIndex = computed(() => range.value.endIndex)
  const topPad = computed(() => range.value.topPad)
  const bottomPad = computed(() => range.value.bottomPad)
  const totalHeight = computed(() => range.value.totalHeight)

  const visibleRows = computed(() => {
    if (!isVirtualized.value) return layout.value.rows
    return layout.value.rows.slice(startIndex.value, endIndex.value)
  })

  function onScroll(nextTop, nextHeight) {
    if (Number.isFinite(nextHeight) && nextHeight > 0 && nextHeight !== clientHeight.value) {
      clientHeight.value = nextHeight
    }
    if (Number.isFinite(nextTop)) {
      const clamped = Math.max(0, nextTop)
      if (clamped !== scrollTop.value) scrollTop.value = clamped
    }
  }

  function syncViewport() {
    const node = toValue(viewport)
    if (!node) return
    onScroll(node.scrollTop, node.clientHeight)
  }

  function indexOfKey(key) {
    const idx = layout.value.indexByKey.get(key)
    return idx === undefined ? -1 : idx
  }

  function offsetOfKey(key) {
    const idx = indexOfKey(key)
    return idx === -1 ? null : layout.value.offsets[idx]
  }

  function scrollOffsetForKey(key, offset = 20) {
    const idx = indexOfKey(key)
    if (idx === -1) return null
    return computeScrollToIndex(idx, layout.value.offsets, offset)
  }

  function measureMounted(filterKeys = null) {
    const container = toValue(content)
    if (!container || !isVirtualized.value || typeof container.querySelectorAll !== 'function') return 0

    const totals = new Map()
    const seenKeys = new Set()
    const nodes = container.querySelectorAll('[data-vrow-key]')
    for (let i = 0; i < nodes.length; i++) {
      const el = nodes[i]
      const key = el.dataset?.vrowKey
      if (!key) continue
      if (filterKeys && !filterKeys.has(key)) continue
      let h = measureOuterHeight(el)
      // Include a preceding day divider element belonging to this row (if rendered immediately before it).
      if (!seenKeys.has(key)) {
        seenKeys.add(key)
        const prev = el.previousElementSibling
        if (prev && !prev.dataset?.vrowKey && prev.classList?.contains('message-date-divider')) {
          h += measureOuterHeight(prev)
        }
      }
      if (h > 0) totals.set(key, (totals.get(key) || 0) + h)
    }

    if (!totals.size) return 0

    const currentLayout = layout.value
    const currentAnchor = typeof anchorKey === 'function' ? anchorKey() : null
    const atBottom = typeof isAtBottom === 'function' ? Boolean(isAtBottom()) : false
    let changed = false
    let aboveDelta = 0

    for (const [key, measured] of totals) {
      const idx = currentLayout.indexByKey.get(key)
      if (idx === undefined) continue
      const prev = heightCache.has(key) ? heightCache.get(key) : currentLayout.heights[idx]
      if (Math.abs(measured - prev) < 1) continue
      heightCache.set(key, measured)
      changed = true
      if (!atBottom) {
        aboveDelta += computeResizeDelta(
          key,
          prev,
          measured,
          currentAnchor,
          currentLayout.offsets,
          currentLayout.indexByKey,
          scrollTop.value,
        )
      }
    }

    if (changed) {
      cacheVersion.value++
      if (typeof onHeightChange === 'function') {
        onHeightChange({ aboveDelta, atBottom })
      }
    }
    return aboveDelta
  }

  function ensureObserver() {
    if (rowObserver || typeof ResizeObserver === 'undefined') return rowObserver
    rowObserver = new ResizeObserver(entries => {
      if (!isVirtualized.value || !entries.length) return
      const touched = new Set()
      for (let i = 0; i < entries.length; i++) {
        const key = entries[i].target?.dataset?.vrowKey
        if (key) touched.add(key)
      }
      if (touched.size) measureMounted(touched)
    })
    return rowObserver
  }

  function syncObservers() {
    const container = toValue(content)
    if (!container || !isVirtualized.value || typeof container.querySelectorAll !== 'function') {
      if (rowObserver && observed.size) {
        for (const el of observed) rowObserver.unobserve(el)
        observed.clear()
      }
      return
    }
    const observer = ensureObserver()
    const nodes = container.querySelectorAll('[data-vrow-key]')
    const active = new Set()
    const addedKeys = new Set()

    for (let i = 0; i < nodes.length; i++) {
      const el = nodes[i]
      active.add(el)
      if (!observed.has(el)) {
        observed.add(el)
        observer?.observe(el)
        const key = el.dataset?.vrowKey
        if (key) addedKeys.add(key)
      }
    }
    for (const el of observed) {
      if (!active.has(el)) {
        observer?.unobserve(el)
        observed.delete(el)
      }
    }
    if (addedKeys.size) measureMounted(addedKeys)
  }

  // Detect older-page prepends BEFORE Vue patches the DOM so the virtual window keeps the held row mounted.
  watch(
    () => toValue(rows),
    (nextRows, prevRows) => {
      const nextList = nextRows || []
      const prevList = prevRows || []
      if (nextList.length > threshold && prevList.length) {
        const delta = computePrependDelta(prevList, nextList, heightCache, meta())
        if (delta > 0 && !(typeof isAtBottom === 'function' && isAtBottom())) {
          pendingPrependDelta += delta
          scrollTop.value = Math.max(0, scrollTop.value + delta)
        }
      }
      // Keep heightCache bounded on very long sessions where rows were replaced/evicted.
      if (heightCache.size > nextList.length * 2 + 200) {
        const live = new Set(nextList.map(r => r?.name))
        for (const key of heightCache.keys()) {
          if (!live.has(key)) heightCache.delete(key)
        }
      }
    },
    { flush: 'pre' },
  )

  watch(
    [() => toValue(content), visibleRows, isVirtualized],
    () => syncObservers(),
    { flush: 'post' },
  )

  function consumePendingPrependDelta() {
    const delta = pendingPrependDelta
    pendingPrependDelta = 0
    return delta
  }

  if (getCurrentScope()) {
    onScopeDispose(() => {
      rowObserver?.disconnect()
      rowObserver = null
      observed.clear()
      heightCache.clear()
    })
  }

  return {
    heightCache,
    layout,
    range,
    isVirtualized,
    startIndex,
    endIndex,
    topPad,
    bottomPad,
    totalHeight,
    visibleRows,
    onScroll,
    syncViewport,
    indexOfKey,
    offsetOfKey,
    scrollOffsetForKey,
    measureNow: () => measureMounted(null),
    syncObservers,
    consumePendingPrependDelta,
  }
}
