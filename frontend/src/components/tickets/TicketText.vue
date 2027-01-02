<script setup>
import { computed } from 'vue'
import { useMobileLayout } from '../../composables/useMobileLayout'
import { useTicketRefs } from '../../composables/useTicketRefs'
import { useTicketSettings } from '../../composables/useTicketSettings'
import { ticketLink, ticketParts } from '../../services/ticketRefs'
import { statusLook } from '../../services/ticketSettings'

// A note's text in which the ticket numbers are links with the ticket's title and status; `short` shows the number alone.
// The "@Name" of each of `people` stands out.
const props = defineProps({ text: String, short: Boolean, people: { type: Array, default: () => [] } })
const parts = computed(() => ticketParts(props.text, props.people))
const names = computed(previous => {
  const next = [...new Set(parts.value.filter(part => part.ticket).map(part => part.ticket))]
  return previous && next.join() === previous.join() ? previous : next
})
const tickets = useTicketRefs(names)
const isMobile = useMobileLayout(), { settings, load } = useTicketSettings()
if (names.value.length) load().catch(() => {})
const look = ticket => statusLook(settings.value, ticket)
</script>

<template><template v-for="(part, index) in parts" :key="index"><a v-if="short && part.ticket && tickets.get(part.ticket)" class="v1-link ticket-number" v-bind="ticketLink(part.ticket, isMobile)" :title="tickets.get(part.ticket).subject" @click.stop>{{ part.ticket }}</a><a v-else-if="part.ticket && tickets.get(part.ticket)" class="ticket-chip hit-zone" v-bind="ticketLink(part.ticket, isMobile)" :title="tickets.get(part.ticket).subject" @click.stop><b>{{ part.ticket }}</b><span>{{ tickets.get(part.ticket).subject }}</span><small :data-theme-colour="look(tickets.get(part.ticket)).theme">{{ look(tickets.get(part.ticket)).label }}</small></a><span v-else-if="part.ticket" class="ticket-number">{{ part.text }}</span><b v-else-if="part.person" class="ticket-person">{{ part.text }}</b><template v-else>{{ part.text }}</template></template></template>

<style scoped>
.ticket-number { min-height:0; font-size:inherit; white-space:nowrap; }
.ticket-person { color:var(--relay-accent-text); font-weight:500; }
.ticket-chip { display:inline-flex; align-items:center; gap:6px; max-width:min(100% - 10px,360px); height:22px; margin:1px 0; padding:0 7px; border:1px solid var(--relay-stroke-strong); border-radius:6px; background:var(--relay-layer); color:var(--relay-ink); font-size:12.5px; line-height:20px; text-decoration:none; vertical-align:middle; white-space:nowrap; }
.ticket-chip:hover { border-color:var(--relay-accent); }
.ticket-chip:focus-visible { outline:2px solid var(--relay-accent); outline-offset:1px; }
.ticket-chip b { flex:none; color:var(--relay-accent-text); font-weight:600; }
.ticket-chip span { min-width:0; overflow:hidden; text-overflow:ellipsis; }
.ticket-chip small { display:inline-flex !important; flex:none; align-items:center; gap:5px; color:var(--relay-ink-3); font-size:11.5px; }
.ticket-chip small::before { content:""; width:7px; height:7px; border-radius:50%; background:var(--relay-ink-soft); }
.ticket-chip small[data-theme-colour=blue]::before { background:var(--relay-accent); }
.ticket-chip small[data-theme-colour=green]::before { background:var(--relay-green); }
.ticket-chip small[data-theme-colour=red]::before { background:var(--relay-red); }
</style>
