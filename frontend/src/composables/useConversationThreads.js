import { computed, ref, watch } from 'vue'
import { coreApi } from '../services/coreApi'
import { useRealtimeRefresh } from './useRealtimeRefresh'

/** Threads of the open chat or business record: one per contact endpoint on one of our channels.
 * Read once on open and again only on socket events, a reconnect or a return to the tab. */
export function useConversationThreads(state) {
  const { selected, businessType, businessName } = state
  const items = ref([]), activeThread = ref(null), loading = ref(false), error = ref(''), loadedScope = ref('')
  const scope = computed(() => businessName.value ? JSON.stringify([businessType.value, businessName.value]) : selected.value ? JSON.stringify([selected.value]) : '')
  let generation = 0

  function hydrate(threadsData, active = null) {
    const current = scope.value
    if (!current) return
    ++generation
    const list = Array.isArray(threadsData) ? threadsData : (threadsData?.items || [])
    items.value = list
    activeThread.value = typeof active === 'string'
      ? (list.find(thread => thread.key === active) || null)
      : (active || null)
    error.value = ''
    loading.value = false
    loadedScope.value = current
  }

  async function load() {
    const current = scope.value, ticket = ++generation
    if (!current) { items.value = []; activeThread.value = null; loadedScope.value = ''; return }
    loading.value = true
    try {
      const values = businessName.value ? { doctype: businessType.value, name: businessName.value } : { contact: selected.value }
      const result = await coreApi('conversation_threads.threads', values)
      if (ticket !== generation) return
      items.value = result.items || []
      error.value = ''
      loadedScope.value = current
    } catch (e) {
      if (ticket === generation) error.value = e.message
    } finally {
      if (ticket === generation) loading.value = false
    }
  }
  watch(scope, current => {
    if (current && loadedScope.value === current) return
    ++generation
    items.value = []
    activeThread.value = null
    loadedScope.value = ''
    error.value = ''
    if (!current) { loading.value = false; return }
    if (state.openingBusiness?.value === current) { loading.value = true; return }
    load()
  }, { immediate: true })
  if (state.openingBusiness) {
    watch(state.openingBusiness, opening => {
      if (opening === scope.value) return
      if (scope.value && loadedScope.value !== scope.value) {
        if (state.loadFailed?.value) { loading.value = false; return }
        load()
      }
    })
  }
  useRealtimeRefresh([], ['messages', 'reads', 'chats', 'contacts'], () => { if (scope.value) return load() })
  useRealtimeRefresh([], ['own_reads'], ({ ownReads } = {}) => {
    if (!scope.value || !ownReads?.length) return
    for (const event of ownReads) {
      const values = event?.values || {}
      const matches = businessName.value
        ? (values.doctype || values.business_doctype) === businessType.value && (values.name || values.business_name) === businessName.value
        : values.contact === selected.value
      if (!matches) continue
      if (event.method === 'message_reads.mark_chat' && !Number(values.read)) return load()
      const markAll = event.method === 'message_reads.mark_chat'
      items.value = items.value.map(thread => (
        markAll || (thread.channel === state.channel?.value && (thread.endpoint || '') === (state.endpoint?.value || ''))
      ) ? { ...thread, unread: 0, first_unread: '' } : thread)
    }
  })

  // True once the threads of the open conversation have arrived, so a caller can pick one.
  const ready = computed(() => !!scope.value && loadedScope.value === scope.value)
  return { items, activeThread, loading, error, ready, load, hydrate }
}
