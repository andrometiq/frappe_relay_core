<script setup>
import { nextTick, onMounted, ref } from 'vue'
import { Button, FormControl } from '@relay/ui'
import { factLines } from '../../services/ticketPanel'

// Changes what the ticket needs and its facts, at most three. A lock marks a fact that only the team knows.
const FACTS = 3
const props = defineProps({ ticket: { type: Object, required: true }, busy: Boolean })
const emit = defineEmits(['save', 'cancel'])
const known = factLines(props.ticket.facts)
const need = ref(props.ticket.need || ''), root = ref(null)
const facts = ref(Array.from({ length: FACTS }, (_, index) => ({ text: '', note: false, ...known[index] })))
function save() {
  const rows = facts.value.map(row => ({ text: row.text.trim(), note: row.note })).filter(row => row.text)
  emit('save', { need: need.value.trim(), facts: JSON.stringify(rows) })
}
onMounted(async () => { await nextTick(); root.value?.querySelector('textarea')?.focus() })
</script>

<template>
  <form ref="root" class="need-form" @submit.prevent="save" @keydown.esc.stop.prevent="emit('cancel')">
    <FormControl v-model="need" type="textarea" rows="2" maxlength="200" aria-label="What is needed" placeholder="One sentence" :disabled="busy" />
    <small>The AI that answers the customer can read this. Lock a fact that only the team may know.</small>
    <div v-for="(fact, index) in facts" :key="index" class="need-form__fact">
      <FormControl v-model="fact.text" maxlength="160" :aria-label="'Fact ' + (index + 1)" :placeholder="'Fact ' + (index + 1)" :disabled="busy" />
      <Button :icon="fact.note ? 'lock' : 'check'" variant="ghost" :aria-pressed="fact.note" :aria-label="'Fact ' + (index + 1) + ' is internal'" :title="fact.note ? 'Only the team knows this' : 'The customer knows this'" :disabled="busy" @click="fact.note = !fact.note" />
    </div>
    <div class="need-form__actions"><Button type="submit" label="Save" variant="solid" :loading="busy" /><Button label="Cancel" variant="ghost" :disabled="busy" @click="emit('cancel')" /></div>
  </form>
</template>

<style scoped>
.need-form { display:flex; flex-direction:column; gap:8px; width:100%; }
small { color:var(--relay-ink-3); font-size:12px; line-height:18px; }
.need-form__fact { display:flex; align-items:center; gap:6px; }
.need-form__fact > :first-child { flex:1; min-width:0; }
.need-form__fact .relay-button { color:var(--relay-accent-text); }
.need-form__actions { display:flex; gap:8px; }
</style>
