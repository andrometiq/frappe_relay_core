<script setup>
// "After the answer" of a draft: nothing set up yet, the message has other buttons, or the lines.
import { computed } from 'vue'
import { Button, FeatherIcon, FormControl } from '@relay/ui'
import LoadingRows from '../LoadingRows.vue'
import FlowEditor from '../flows/FlowEditor.vue'
import { lead, startOptions } from '../../services/flowLines.js'

const props = defineProps({ answers: { type: Object, required: true }, busy: Boolean, readOnly: Boolean, newer: Boolean })
const emit = defineEmits(['try'])
const flow = props.answers.flow, mode = props.answers.mode, unsaved = props.answers.unsaved, stored = props.answers.stored
const open = computed(() => flow.nodes[0]?.choices.some(row => !row.next))
</script>

<template>
  <LoadingRows v-if="mode === 'loading'" label="Loading the answers" :count="3" />
  <div v-else-if="mode === 'first'" class="first" role="group" aria-label="After the answer">
    <button type="button" aria-pressed="true" :disabled="busy || readOnly"><strong>Only send</strong><span>Answers come into the chat as always.</span></button>
    <button type="button" aria-pressed="false" :disabled="busy || readOnly" @click="answers.setUp()"><strong>Set up what happens</strong><span>Say what follows each button, a reminder, and no answer.</span></button>
  </div>
  <template v-else-if="mode === 'changed' && open && !flow.opened">
    <p class="work-note"><FeatherIcon name="alert-circle" :size="18" /><span>The new message has other buttons. Say what each one does.</span></p>
    <ul class="changed"><li v-for="row in flow.nodes[0].choices" :key="row.label"><span><span class="work-answer">{{ row.label }}</span></span>
      <FormControl type="select" class="work-field" :class="{ 'is-open': !row.next }" :model-value="row.next" placeholder="Choose what happens" :aria-label="'What happens after ' + row.label" :options="startOptions(flow.nodes, answers.before.value)" :disabled="busy" @update:model-value="lead(flow.nodes, row, $event)" /></li></ul>
    <p class="work-quiet">No answer and other text stay as they were.</p>
  </template>
  <template v-else-if="mode === 'changed' || mode === 'lines'">
    <p v-if="newer && !unsaved" class="work-note"><FeatherIcon name="alert-circle" :size="18" /><span>Somebody changed these answers after this campaign was made. <button type="button" class="work-link hit-zone" :disabled="busy" @click="answers.configure(flow.draft.name)">Use the new ones</button></span></p>
    <FlowEditor :flow="flow" compact :read-only="readOnly" :disabled="busy">
      <span class="after-foot"><button type="button" class="work-link hit-zone" @click="emit('try')">Try it</button><button v-if="flow.dirty" type="button" class="work-link hit-zone" :disabled="busy" @click="answers.throwAway()">Undo</button>
        <Button v-if="unsaved" label="Save" icon-left="check" variant="solid" class="work-action" :loading="busy" @click="answers.save()" /></span>
    </FlowEditor>
    <p v-if="stored && !flow.dirty && !readOnly" class="work-quiet">There are saved changes that are not in use yet. <button type="button" class="work-link hit-zone" @click="answers.takeStored()">Show them</button></p>
  </template>
</template>

<style scoped>
.first { display:grid; grid-template-columns:1fr 1fr; gap:12px; }
.first button { padding:16px 18px; border:1px solid var(--relay-stroke-strong); border-radius:12px; text-align:left; }
.first button[aria-pressed=true] { padding:15px 17px; border:2px solid var(--relay-accent); }
.first button:hover:not(:disabled) { border-color:var(--relay-accent); }
.first button:focus-visible { outline:2px solid var(--relay-accent); outline-offset:3px; }
.first strong, .first span { display:block; }
.first strong { font-size:15px; font-weight:600; line-height:22px; }
.first span { margin-top:3px; color:var(--relay-ink-3); font-size:14px; line-height:20px; }
.changed { margin-top:-14px; }
.changed li { display:grid; grid-template-columns:130px minmax(0,1fr); gap:12px; align-items:center; padding:12px 0; border-bottom:1px solid var(--relay-stroke); }
.changed .is-open :deep(.relay-select) { border:2px solid #f76b15; }
.changed .is-open :deep(.relay-select-label) { color:var(--relay-warning-ink); }
.after-foot { display:flex; align-items:center; gap:16px; margin-left:auto; }
.work-note .work-link { color:inherit; text-decoration:underline; }
@media (max-width:820px) { .first, .changed li { grid-template-columns:minmax(0,1fr); } .changed li { gap:8px; } }
</style>
