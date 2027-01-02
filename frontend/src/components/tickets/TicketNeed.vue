<script setup>
import { computed, ref, watch } from 'vue'
import { FeatherIcon } from '@relay/ui'
import TicketText from './TicketText.vue'
import { factLines } from '../../services/ticketPanel'

// What the ticket asks for, with its facts. An older ticket without it shows its summary.
const props = defineProps({ ticket: { type: Object, required: true } })
const facts = computed(() => factLines(props.ticket.facts))
const LONG = 220
const long = computed(() => (props.ticket.brief || '').length > LONG), whole = ref(false)
watch(() => props.ticket.name, () => { whole.value = false })
</script>

<template>
  <section v-if="ticket.need || facts.length" class="ticket-need" aria-label="What is needed">
    <h2>What is needed</h2>
    <p v-if="ticket.need" class="ticket-need__text">{{ ticket.need }}</p>
    <ul v-if="facts.length">
      <li v-for="(fact, index) in facts" :key="index"><FeatherIcon :name="fact.note ? 'lock' : 'check'" :size="16" /><span><span v-if="fact.note" class="sr-only">Internal: </span><TicketText :text="fact.text" short /></span></li>
    </ul>
  </section>
  <section v-else-if="ticket.brief" class="ticket-need is-brief" aria-label="Summary">
    <p :class="{ 'is-cut': long && !whole }"><TicketText :text="ticket.brief" short /></p>
    <button v-if="long" type="button" class="v1-link hit-zone" :aria-expanded="whole" @click="whole = !whole">{{ whole ? 'Read less' : 'Read more' }}</button>
  </section>
</template>

<style scoped>
.ticket-need { padding:20px 24px; border-radius:16px; background:var(--relay-accent-soft); color:var(--relay-ink); overflow-wrap:anywhere; }
h2 { color:var(--relay-accent-text); font-size:13px; font-weight:600; line-height:20px; }
.ticket-need__text { margin-top:6px; font-size:19px; font-weight:600; line-height:27px; }
ul { display:flex; flex-direction:column; gap:7px; margin-top:12px; }
li { display:flex; gap:10px; font-size:15px; line-height:22px; }
li > :deep(svg) { flex:none; margin-top:3px; color:var(--relay-accent-text); }
li > span { min-width:0; }
.is-brief p { font-size:15px; line-height:23px; white-space:pre-wrap; }
.is-brief p.is-cut { display:-webkit-box; overflow:hidden; -webkit-box-orient:vertical; -webkit-line-clamp:4; }
.is-brief button { margin-top:6px; }
@media (max-width:768px) { .ticket-need { padding:16px; border-radius:12px; } .ticket-need__text { font-size:17px; line-height:25px; } }
</style>
