import { coreApi } from '../services/coreApi'
import { ticketSearch } from '../services/ticketRefs'
import { statusLook } from '../services/ticketSettings'
import { useTicketSettings } from './useTicketSettings'

// The "#" lookup of a note box; `context` names the chat or the ticket, whose customer's tickets come first.
export function useNoteTickets(context) {
  const { settings, load } = useTicketSettings()
  load().catch(() => {})
  return ticketSearch(coreApi, context, row => statusLook(settings.value, row).label)
}
