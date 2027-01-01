<script setup>
// Plays the steps on screen with the server's own rules. Nothing is sent or saved.
import { computed, nextTick, ref, watch } from 'vue'
import { Badge, Button, ErrorMessage, FormControl } from '@relay/ui'
import { coreApi } from '../../services/coreApi.js'
import { duration, resultTheme } from '../../services/flowWaiting.js'

const props = defineProps({ values: Object, texts: Object })
const moves = ref([]), result = ref(null), text = ref(''), error = ref(''), busy = ref(false), moved = ref(null)
const waiting = computed(() => result.value?.status === 'Waiting')
const options = computed(() => waiting.value ? result.value.lines.findLast(line => line.buttons)?.buttons || [] : [])
async function play(next) {
  busy.value = true; error.value = ''
  try {
    result.value = await coreApi('flows.trial.run', { nodes: props.values.nodes, settings: props.values.settings || {}, moves: next, texts: props.texts }, true)
    moves.value = next
    await nextTick(); moved.value?.scrollIntoView?.({ block: 'nearest' })
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
const answer = value => { if (value.trim()) { text.value = ''; play([...moves.value, { answer: value.trim() }]) } }
// A change of the steps starts the test again, so it always shows the steps on screen.
watch(() => JSON.stringify(props.values), () => { result.value = null; moves.value = []; error.value = '' })
</script>

<template>
  <section class="flow-trial" aria-label="Try the flow">
    <div class="flow-trial-heading"><div><h3>Try it</h3><p>You play the customer. Nothing is sent or saved.</p></div>
      <Button :label="result ? 'Start again' : 'Start'" icon-left="play" :loading="busy" @click="play([])" /></div>
    <ErrorMessage v-if="error" :message="error" />
    <div v-if="result" class="flow-trial-chat" role="log" aria-label="Test chat">
      <div v-for="(line, index) in result.lines" :key="index" class="flow-line" :class="'flow-line--' + line.from">
        <small v-if="index && line.after !== result.lines[index - 1].after" class="flow-line-time">{{ duration(line.after) }} after the start</small>
        <div class="flow-line-text">
          <em v-if="line.reminder">Reminder {{ line.reminder }}</em>
          <span v-if="line.template">{{ line.template === 'campaign' ? 'Your campaign message' : `Template “${line.template}”` }}</span>
          <span v-if="line.text">{{ line.text }}</span>
          <span v-if="line.buttons" class="flow-line-buttons"><span v-for="label in line.buttons" :key="label">{{ label }}</span></span>
        </div>
      </div>
    </div>
    <template v-if="result">
      <div v-if="waiting" ref="moved" class="flow-trial-moves">
        <div v-if="options.length" class="flow-trial-options" role="group" aria-label="Tap a button"><Button v-for="label in options" :key="label" :label="label" variant="outline" :disabled="busy" @click="answer(label)" /></div>
        <form class="flow-trial-write" @submit.prevent.stop="answer(text)"><FormControl v-model="text" aria-label="Write an answer" placeholder="Write something else" :disabled="busy" @keydown.enter.prevent.stop="answer(text)" /><Button label="Send" :disabled="busy || !text.trim()" @click="answer(text)" /></form>
        <Button v-if="result.next_in !== null" :label="`Nobody answers for ${duration(result.next_in)}`" icon-left="clock" :disabled="busy" @click="play([...moves, { silence: true }])" />
      </div>
      <p v-else ref="moved" class="flow-trial-end" role="status"><strong>The flow has ended.</strong> <template v-if="result.outcome">Report: <Badge :label="result.outcome" :theme="resultTheme(result.outcome, values.settings?.colors)" /></template><template v-else-if="result.reason">{{ result.reason }}.</template><template v-else>It has no outcome for the report.</template></p>
    </template>
  </section>
</template>

<style scoped>
.flow-trial { display: grid; gap: 12px; padding: 16px; border: 1px solid var(--outline-gray-2); border-radius: 10px; background: var(--surface-white); min-width: 0; }
.flow-trial-heading { display: flex; gap: 12px; align-items: center; justify-content: space-between; }
.flow-trial-heading > :last-child { flex: none; }
.flow-trial-heading h3 { font-size: 15px; font-weight: 600; }
.flow-trial-heading p { font-size: 12px; color: var(--ink-gray-6); }
.flow-trial-chat { display: flex; flex-direction: column; gap: 8px; padding: 12px; border-radius: 8px; background: var(--surface-gray-1); }
.flow-line { display: grid; gap: 4px; justify-items: start; }
.flow-line--person { justify-items: end; }
.flow-line--time, .flow-line--note { justify-items: center; }
.flow-line-time { justify-self: center; font-size: 11px; color: var(--ink-gray-6); }
.flow-line-text { display: grid; gap: 4px; max-width: 88%; padding: 8px 12px; border: 1px solid var(--outline-gray-2); border-radius: 10px; background: var(--surface-white); font-size: 13px; white-space: pre-wrap; overflow-wrap: anywhere; }
.flow-line--person .flow-line-text { background: var(--surface-blue-1); border-color: var(--outline-blue-1); }
.flow-line--time .flow-line-text, .flow-line--note .flow-line-text { border: 0; background: none; padding: 0; color: var(--ink-gray-6); font-size: 12px; }
.flow-line-text em { font-style: normal; font-size: 11px; font-weight: 600; color: var(--ink-gray-6); }
.flow-line-buttons { display: flex; flex-wrap: wrap; gap: 6px; }
.flow-line-buttons span { padding: 3px 10px; border: 1px solid var(--outline-gray-3); border-radius: 14px; font-size: 12px; }
.flow-trial-moves { display: grid; gap: 10px; justify-items: start; }
.flow-trial-options { display: flex; flex-wrap: wrap; gap: 8px; }
.flow-trial-write { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px; width: 100%; }
.flow-trial-end { font-size: 13px; color: var(--ink-gray-8); }
</style>
