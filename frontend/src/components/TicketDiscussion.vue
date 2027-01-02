<script setup>
import { computed, ref, watch } from 'vue'
import { Button, ErrorMessage, toast } from '@relay/ui'
import ChoiceField from './fields/ChoiceField.vue'
import TicketText from './tickets/TicketText.vue'
import { coreApi } from '../services/coreApi'
import { useRealtimeRefresh } from '../composables/useRealtimeRefresh'
import { dateTime } from './relativeTime'
import { colleagueRequest, distinctPeople, withMention } from '../services/ticketForm'
import { ticketCommentsStore } from '../services/ticketComments'

const props = defineProps({ ticket: Object })
const { comments, error, sending, open, load, add } = ticketCommentsStore(coreApi)
const body = ref(''), mentions = ref([])
const labels = new Map()
const contact = computed(() => props.ticket.messages?.[0]?.contact || '')

function mention(values) {
  if (values.length > 10) { error.value = 'Mention at most 10 colleagues'; return }
  for (const user of values.filter(user => !mentions.value.includes(user))) body.value = withMention(body.value, labels.get(user) || user)
  mentions.value = values
}
async function colleagues(query, signal) {
  const rows = distinctPeople(await coreApi(...colleagueRequest(contact.value, query, true), false, { signal }))
  for (const row of rows) labels.set(row.value, row.label)
  return rows
}
const mentionField = computed(() => ({ label: 'Notify in this comment', placeholder: 'Search colleagues…', readOnly: sending.value, search: colleagues }))
async function send() {
  if (!await add(body.value, mentions.value)) return
  body.value = ''; mentions.value = []
  toast('Comment added')
}
watch(() => props.ticket.name, name => {
  body.value = ''; mentions.value = []
  open(name)
}, { immediate: true })
useRealtimeRefresh([], ['tickets'], load)
defineExpose({ load })
</script>

<template>
  <section aria-label="Comments" class="ticket-discussion">
    <h3 class="font-semibold">Comments</h3>
    <p v-if="!comments.length" class="ticket-muted">No comments yet.</p>
    <article v-for="row in comments" :key="row.name" class="ticket-comment">
      <div class="ticket-comment-author"><strong>{{ row.author_name }}</strong><time>{{ dateTime(row.creation) }}</time></div>
      <p><TicketText :text="row.body" /></p>
    </article>
    <form class="ticket-comment-form" @submit.prevent="send">
      <textarea v-model="body" aria-label="Ticket comment" placeholder="Write a comment…" rows="3" maxlength="4000" />
      <template v-if="ticket.can_edit">
        <ChoiceField :field="mentionField" :model-value="mentions" multiple @update:model-value="mention" />
        <small class="ticket-muted">People you add here get a notification about this comment.</small>
      </template>
      <div><Button type="submit" variant="solid" label="Add comment" :disabled="sending || !body.trim()" /></div>
    </form>
    <ErrorMessage :message="error" />
  </section>
</template>

<style scoped>
.ticket-discussion { display:flex; flex-direction:column; gap:16px; border-top:1px solid var(--outline-gray-2); padding-top:24px; }
.ticket-muted { color:var(--ink-gray-6); font-size:13px; }
.ticket-comment { border-top:1px solid var(--outline-gray-2); padding-top:0.5rem; }
.ticket-comment-author { display:flex; gap:8px; align-items:baseline; flex-wrap:wrap; font-size:12px; }
.ticket-comment-author time { color:var(--ink-gray-5); font-size:12px; }
.ticket-comment p { white-space:pre-wrap; overflow-wrap:anywhere; font-size:13px; margin-top:4px; }
.ticket-comment-form { display:flex; flex-direction:column; gap:16px; }
.ticket-comment-form textarea { border:1px solid var(--outline-gray-2); background:var(--surface-gray-1); color:var(--ink-gray-8); border-radius:8px; padding:16px; resize:vertical; font-size:13px; }
</style>
