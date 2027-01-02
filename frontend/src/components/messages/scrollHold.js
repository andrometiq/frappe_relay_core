// Keeps the thread at the newest message, or keeps one message at the same place,
// while bubbles above or below change size (media, transcripts, async parts, paging).
const BOTTOM_SLACK = 80

// Rows run in page order, so the first row that ends below a line is found by bisection, not by measuring every row.
export function firstRowBelow(rows, line) {
  let low = 0, high = rows.length
  while (low < high) {
    const middle = (low + high) >> 1
    if (rows[middle].getBoundingClientRect().bottom > line) high = middle
    else low = middle + 1
  }
  return low
}

// `isEnd` says whether the loaded rows reach the newest message; only then does the bottom follow new rows.
// Optional `options.resolveOffset(name)` supplies a virtualized row's offset when it is not yet in the DOM.
export function createScrollHold(viewport, isEnd = () => true, options = {}) {
  let hold = 'bottom', expectedTop = null

  const rows = () => [...(viewport()?.querySelectorAll('[data-message]') || [])]
  const offsetOf = (node, row) => row.getBoundingClientRect().top - node.getBoundingClientRect().top
  const isNearBottom = node => node.scrollHeight - node.scrollTop - node.clientHeight < BOTTOM_SLACK

  function apply() {
    const node = viewport()
    if (!node || !hold) return false
    // With newer rows not loaded, pinning to the bottom would page newer rows in again and again.
    if (hold === 'bottom' && !isEnd()) return false
    if (hold === 'bottom') node.scrollTop = node.scrollHeight
    else {
      const row = rows().find(item => item.dataset.message === hold.name)
      if (row) {
        // The browser's own scroll anchoring usually keeps the row in place; writing scrollTop then would stop a fling.
        const drift = offsetOf(node, row) - hold.offset
        if (Math.abs(drift) >= 1) node.scrollTop += drift
      } else if (typeof options.resolveOffset === 'function') {
        const virtualOffset = options.resolveOffset(hold.name)
        if (!Number.isFinite(virtualOffset)) return false
        node.scrollTop = Math.max(0, virtualOffset - hold.offset)
      } else {
        return false
      }
    }
    expectedTop = node.scrollTop
    return true
  }

  return {
    apply,
    get isAtBottom() { return hold === 'bottom' },
    get anchor() { return hold },
    adjustBy(delta) {
      const node = viewport()
      if (!node || !Number.isFinite(delta) || Math.abs(delta) < 0.5) return false
      node.scrollTop += delta
      expectedTop = node.scrollTop
      return true
    },
    holdMessage(name, offset = 20, targetTop = null) {
      hold = { name, offset }
      const node = viewport()
      if (node && targetTop !== null && Number.isFinite(targetTop)) {
        node.scrollTop = Math.max(0, targetTop)
        expectedTop = node.scrollTop
      }
      return true
    },
    toBottom() { hold = 'bottom'; return apply() },
    toMessage(name, offset = 20) {
      const previous = hold
      hold = { name, offset }
      if (apply()) return true
      hold = previous
      return false
    },
    // A scroll the code did not make is the reader's: follow the end or keep their first visible message.
    scrolled() {
      const node = viewport()
      if (!node || (expectedTop !== null && Math.abs(node.scrollTop - expectedTop) <= 1)) return false
      // Scroll anchoring moves the view down when a bubble grows; only an upward scroll leaves the end.
      if (hold === 'bottom' && isEnd() && expectedTop !== null && node.scrollTop > expectedTop) { apply(); return false }
      expectedTop = null
      if (isEnd() && isNearBottom(node)) { hold = 'bottom'; return true }
      const top = node.getBoundingClientRect().top
      const all = rows(), row = all[firstRowBelow(all, top + 20)]
      hold = row ? { name: row.dataset.message, offset: offsetOf(node, row) } : null
      return true
    },
  }
}
