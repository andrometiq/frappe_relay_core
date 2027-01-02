import { ref, watch } from 'vue'
import { coreApi } from '../services/coreApi'
import { useRealtimeRefresh } from './useRealtimeRefresh'

// The latest internal notes of one chat, shown in its thread. Socket.IO note changes reload them.
export function useThreadNotes(contact) {
  const items = ref([])
  let generation = 0, hydratedContact = ''
  async function load() {
    const current = ++generation, name = contact.value
    if (!name) return
    hydratedContact = ''
    try {
      const result = await coreApi('collaboration.comments', { contact: name })
      if (current === generation) items.value = result.items || []
    } catch {
      // The thread keeps its notes; the Internal notes panel shows load errors.
    }
  }
  function hydrate(comments, forContact = contact.value) {
    ++generation
    items.value = Array.isArray(comments) ? comments : (comments?.items || [])
    hydratedContact = forContact || ''
  }
  watch(contact, name => {
    if (name && name === hydratedContact) { hydratedContact = ''; return }
    hydratedContact = ''
    ++generation
    items.value = []
    load()
  }, { immediate: true })
  useRealtimeRefresh([], ['comments'], load)
  return { items, load, hydrate }
}
