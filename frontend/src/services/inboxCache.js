const MAX_LISTS = 8
const lists = new Map()

// Loaded inbox rows per list, in memory: a list opens at once, then refreshes quietly in the background.
export const inboxCache = {
  get: key => lists.get(key),
  set(key, rows, next) {
    const top = lists.get(key)?.top || 0
    lists.delete(key)
    lists.set(key, { rows, next, top })
    if (lists.size > MAX_LISTS) lists.delete(lists.keys().next().value)
  },
  scroll(key, top) { const list = lists.get(key); if (list) list.top = top },
}
