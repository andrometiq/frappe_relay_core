<script setup>
import { computed, ref } from 'vue'
import { Button, Dialog, ErrorMessage, FormControl } from '@relay/ui'
import { coreApi } from '../../services/coreApi'
import { stableSubmission } from '../../services/submission'
import { kindLabel } from '../../services/ticketThread'
import { ticketSubject } from '../../services/ticketForm'
import { pickerOptions } from '../../services/ticketSettings'
import { dateTime } from '../relativeTime'

// A second problem in one ticket becomes a ticket of its own, with the messages that belong to it.
const MOST = 50
const open = defineModel({ type: Boolean, default: false })
const props = defineProps({ ticket: { type: Object, required: true }, entries: { type: Array, default: () => [] }, types: { type: Array, default: () => [] } })
const emit = defineEmits(['created'])
const rows = computed(() => props.entries.filter(entry => entry.kind === 'message'))
const chosen = ref([]), subject = ref(''), type = ref(''), busy = ref(false), error = ref('')
const ready = computed(() => chosen.value.length > 0 && chosen.value.length <= MOST && subject.value.trim())
// The first chosen message names the new ticket until the person writes a title.
let suggested = ''
function choose(key, checked) {
  chosen.value = rows.value.map(row => row.key).filter(name => name === key ? checked : chosen.value.includes(name))
  if (subject.value !== suggested) return
  const first = rows.value.find(row => chosen.value.includes(row.key) && row.incoming && row.text)
  subject.value = suggested = first ? ticketSubject({ content: first.text }).slice(0, 80) : ''
}
async function split() {
  if (busy.value || !ready.value) return
  busy.value = true; error.value = ''
  try {
    const payload = { name: props.ticket.name, messages: JSON.stringify(chosen.value), subject: subject.value.trim(), ...(type.value ? { ticket_type: type.value } : {}) }
    const made = await stableSubmission('relay-split', payload, key => coreApi('ticket_problems.split', { ...payload, request_key: key }, true))
    open.value = false
    emit('created', made)
  } catch (e) { error.value = e.message }
  finally { busy.value = false }
}
</script>

<template>
  <Dialog v-model="open" :options="{ title: 'Split this ticket', size: 'lg' }" :disable-outside-click-to-close="busy">
    <form id="relay-split-ticket" class="split-form" @submit.prevent="split">
      <fieldset :disabled="busy">
        <legend>Which messages are about the other problem?</legend>
        <label v-for="row in rows" :key="row.key"><input type="checkbox" :checked="chosen.includes(row.key)" @change="choose(row.key, $event.target.checked)"><span><b>{{ row.author }}</b> {{ row.text || kindLabel(row.type) }}<small>{{ dateTime(row.creation) }}</small></span></label>
      </fieldset>
      <FormControl v-model="subject" label="Title of the new ticket" maxlength="140" :disabled="busy" />
      <small class="split-hint">The AI that answers the customer can read the title.</small>
      <FormControl v-if="types.length" v-model="type" type="select" label="Type" :options="pickerOptions(types, 'No type')" :disabled="busy" />
      <ErrorMessage :message="error" />
    </form>
    <template #actions="{ close }">
      <Button label="Cancel" variant="outline" :disabled="busy" @click="close" />
      <Button type="submit" form="relay-split-ticket" label="Make the new ticket" variant="solid" :loading="busy" :disabled="!ready" />
    </template>
  </Dialog>
</template>

<style scoped>
.split-form { display:flex; flex-direction:column; gap:14px; }
fieldset { max-height:40vh; margin:0; padding:0; border:0; overflow-y:auto; }
legend { margin-bottom:6px; color:var(--relay-ink-3); font-size:12px; }
label { display:flex; gap:10px; padding:8px 4px; border-radius:6px; color:var(--relay-ink); font-size:14px; line-height:20px; cursor:pointer; }
label:hover { background:var(--relay-hover); }
label input { flex:none; width:16px; height:16px; margin-top:2px; accent-color:var(--relay-accent); }
label span { min-width:0; overflow-wrap:anywhere; }
small { color:var(--relay-ink-3); font-size:12px; }
.split-hint { margin-top:-10px; }
label small { display:block; color:var(--relay-ink-3); font-size:12px; }
</style>
