<script setup>
// Part 2 of a poll: the question after the button, and later what the people chose.
import { computed, ref, watch } from 'vue'
import { Button, FormControl } from '@relay/ui'
import { pollOptions } from '../../services/campaignProgress.js'

const props = defineProps({ campaign: { type: Object, required: true }, busy: Boolean })
const emit = defineEmits(['save', 'dirty'])
const poll = computed(() => props.campaign.poll), editable = computed(() => props.campaign.status === 'Draft')
const draft = ref({}), read = () => ({ opt_in: poll.value.opt_in || '', opt_out: poll.value.opt_out || '', question: poll.value.question || '', options: (poll.value.options || []).join('\n'), thanks: poll.value.thanks || '' })
const same = computed(() => JSON.stringify(draft.value) === JSON.stringify(read()))
watch(() => JSON.stringify([props.campaign.name, read()]), () => { draft.value = read() }, { immediate: true })
watch(() => draft.value.opt_in, value => { if (draft.value.opt_out === value) draft.value.opt_out = '' })
watch(same, value => emit('dirty', !value))
const choices = computed(() => pollOptions(draft.value.options))
// WhatsApp allows 20 characters on a button (up to 3 answers) and 72 in a list (4 to 10).
const limit = computed(() => choices.value.length <= 3 ? 20 : 72)
const open = computed(() => !draft.value.opt_in ? 'Choose the button that opens the poll.' : !draft.value.question.trim() ? 'Write the question.' : choices.value.length < 2 || choices.value.length > 10 ? 'Write 2 to 10 answers.'
  : choices.value.some(row => row.length > limit.value) ? `Keep each answer to ${limit.value} letters.` : '')
const buttons = computed(() => poll.value.buttons || [])
function save() { emit('save', { ...draft.value, question: draft.value.question.trim(), options: choices.value, thanks: draft.value.thanks.trim() }) }
</script>

<template>
  <div class="work-fields">
    <template v-if="editable">
      <div class="work-pair"><FormControl v-model="draft.opt_in" type="select" class="work-field" label="This button opens the poll" placeholder="Choose the button" :options="buttons" :disabled="busy" /><FormControl v-model="draft.opt_out" type="select" class="work-field" label="This button stops campaigns to them" :options="[{ value: '', label: 'None' }, ...buttons.filter(row => row !== draft.opt_in)]" :disabled="busy" /></div>
      <FormControl v-model="draft.question" type="textarea" rows="1" class="work-field" label="We ask" maxlength="1024" :disabled="busy" />
      <FormControl v-model="draft.options" type="textarea" class="work-field" label="The answers, one per line" :disabled="busy" />
      <FormControl v-model="draft.thanks" class="work-field" label="Then we say" placeholder="Thank you, your response is recorded." maxlength="1024" :disabled="busy" />
      <div class="poll__foot"><span class="work-quiet">{{ open || 'The customer confirms the answer once; then it is final.' }}</span><Button label="Save" icon-left="check" variant="solid" class="work-action" :loading="busy" :disabled="Boolean(open) || same" @click="save" /></div>
    </template>
    <template v-else>
      <p>“{{ poll.question }}”</p>
      <table><caption class="sr-only">Answers of the poll</caption><thead><tr><th scope="col">Answer</th><th scope="col">Confirmed</th><th scope="col">Not confirmed</th></tr></thead>
        <tbody><tr v-for="row in poll.results" :key="row.label"><td>{{ row.label }}</td><td>{{ row.confirmed }}</td><td>{{ row.pending }}</td></tr></tbody></table>
      <p class="work-quiet" role="status">{{ poll.waiting }} opened the poll without an answer so far. No more campaigns: {{ poll.opted_out }}.</p>
    </template>
  </div>
</template>

<style scoped>
.poll__foot { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:12px; }
table { width:100%; border-collapse:collapse; font-size:15px; table-layout:fixed; }
th, td { padding:10px 6px 10px 0; border-bottom:1px solid var(--relay-stroke); text-align:left; overflow-wrap:anywhere; }
th { color:var(--relay-ink-3); font-size:12px; font-weight:500; }
th:first-child { width:50%; }
</style>
