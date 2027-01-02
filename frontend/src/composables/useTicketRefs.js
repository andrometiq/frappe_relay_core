import { onBeforeUnmount, watch } from 'vue'
import { coreApi } from '../services/coreApi'
import { ticketRefStore } from '../services/ticketRefs'
import { watchRealtime } from './useRealtimeRefresh'

// One store for the page, so all notes on a screen share one request.
const store = ticketRefStore(coreApi)
let watching = false

// The readable tickets among `names`, kept current while the component shows them.
export function useTicketRefs(names) {
  if (!watching) { watching = true; watchRealtime(['Relay Ticket'], ['tickets'], store.refresh) }
  watch(names, (next, previous = []) => { store.show(next); store.hide(previous) }, { immediate: true })
  onBeforeUnmount(() => store.hide(names.value))
  return store.tickets
}
