import { reactive } from 'vue'
import { coreApi } from './coreApi.js'
import { onRealtime } from './realtime.js'
import { readableName } from './recordTitle.js'

const titles = reactive(new Map()), pending = new Map(), inFlight = new Set()
let timer, generation = 0
onRealtime(event => {
  if (!['permissions', 'reconnect', 'contacts', 'teams'].includes(event?.kind)) return
  generation++; clearTimeout(timer); timer = null; pending.clear(); inFlight.clear(); titles.clear()
})
async function resolve() {
  timer = null
  const current = generation
  const batch = [...pending.entries()].filter(([key]) => !inFlight.has(key)).slice(0, 50)
  for (const [key] of batch) { pending.delete(key); inFlight.add(key) }
  if (!batch.length) return
  try {
    const result = await coreApi('display.titles', { records: JSON.stringify(batch.map(([, value]) => value)) })
    if (current !== generation) return
    for (const row of result.items) titles.set(JSON.stringify([row.doctype, row.name]), row.title)
  } catch { /* Permission changes and missing links retain a neutral caption. */ }
  finally {
    if (current === generation) {
      for (const [key] of batch) inFlight.delete(key)
    }
  }
  if (pending.size && !timer) timer = setTimeout(resolve, 20)
}

export function linkedTitle(doctype, name, fallback = doctype || 'Record') {
  if (!doctype || !name) return fallback
  const key = JSON.stringify([doctype, name])
  if (!titles.has(key)) {
    titles.set(key, '')
    if (!inFlight.has(key)) {
      pending.set(key, { doctype, name })
      if (!timer) timer = setTimeout(resolve, 20)
    }
  }
  const title = titles.get(key)
  return readableName(title, fallback)
}
