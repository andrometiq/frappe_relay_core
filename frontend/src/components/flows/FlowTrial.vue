<script setup>
// Plays the steps with the server's own rules, as a phone chat. Nothing is sent or saved.
import { computed, nextTick, onMounted, ref } from 'vue'
import { Badge, Button, ErrorMessage, FeatherIcon } from '@relay/ui'
import WorkPage from '../work/WorkPage.vue'
import { coreApi } from '../../services/coreApi.js'
import { duration, resultTheme } from '../../services/flowWaiting.js'

// `file`: the name on the file of the first message. `missing`: a place that is still empty, so there is nothing to play.
const props = defineProps({ values: { type: Object, required: true }, texts: Object, row: Object, file: String, back: { type: String, required: true }, missing: String })
const emit = defineEmits(['close'])
const moves = ref([]), result = ref(null), text = ref(''), error = ref(''), busy = ref(false), chat = ref(null)
const waiting = computed(() => result.value?.status === 'Waiting')
const live = computed(() => waiting.value ? result.value.lines.findLastIndex(line => line.buttons) : -1)
const fits = line => line.from === 'person' ? 'is-mine' : line.from === 'flow' ? '' : 'is-note'
async function play(next) {
  if (busy.value) return
  busy.value = true; error.value = ''
  try {
    result.value = await coreApi('flows.trial.run', { nodes: props.values.nodes, settings: props.values.settings || {}, moves: next, texts: props.texts, ...(props.row ? { row: props.row } : {}) }, true)
    moves.value = next
    await nextTick(); chat.value?.lastElementChild?.scrollIntoView?.({ block: 'nearest' })
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
function answer(value) { if (value.trim()) { text.value = ''; play([...moves.value, { answer: value.trim() }]) } }
onMounted(() => { if (!props.missing) play([]) })
</script>

<template>
  <WorkPage title="Try it" :back="back" :busy="busy" @close="emit('close')">
    <template #actions><Button label="Start again" icon-left="refresh-cw" variant="outline" class="work-action" :disabled="busy || Boolean(missing)" @click="play([])" /></template>
    <template #sub><p class="work-sub">You are the customer now. Nothing is sent to anybody.</p></template>
    <p v-if="missing" class="work-note"><FeatherIcon name="alert-circle" :size="18" /><span>{{ missing }}</span></p>
    <ErrorMessage v-if="error" :message="error" />
    <section v-if="result" class="trial" aria-label="Test chat">
      <header><span aria-hidden="true">R</span><div><strong>Your company</strong><small>What the customer sees</small></div></header>
      <div ref="chat" class="trial__chat" role="log">
        <template v-for="(line, index) in result.lines" :key="index">
          <small v-if="index && line.after !== result.lines[index - 1].after" class="trial__time">{{ duration(line.after) }} after the start</small>
          <div class="trial__line" :class="fits(line)">
            <div v-if="index === 0 && file" class="trial__file"><FeatherIcon name="file-text" :size="18" /><b>{{ file }}</b></div>
            <span>{{ line.text || (line.template === 'campaign' ? 'Your message' : line.template ? `The message “${line.template.replaceAll('_', ' ')}”` : '') }}</span>
          </div>
          <div v-if="line.buttons" class="trial__taps"><button v-for="label in line.buttons" :key="label" type="button" class="work-answer hit-zone" :disabled="busy || index !== live" @click="answer(label)">{{ label }}</button></div>
        </template>
      </div>
      <form v-if="waiting" @submit.prevent="answer(text)"><input v-model="text" aria-label="Write an answer" placeholder="Write something else…" maxlength="4096" :disabled="busy" /><Button icon="send" variant="ghost" aria-label="Send" :disabled="busy || !text.trim()" @click="answer(text)" /></form>
    </section>
    <div v-if="result && waiting && result.next_in !== null" class="trial__after"><Button :label="`Nobody answers for ${duration(result.next_in)}`" icon-left="clock" variant="outline" class="work-action" :disabled="busy" @click="play([...moves, { silence: true }])" /></div>
    <p v-else-if="result && !waiting" class="trial__after" role="status">Finished. <template v-if="result.outcome">In the report: <Badge class="work-pill" :label="result.outcome" :theme="resultTheme(result.outcome, values.settings?.colors)" /></template><template v-else-if="result.reason">{{ result.reason }}.</template></p>
  </WorkPage>
</template>

<style scoped>
.trial { width:420px; max-width:100%; margin:0 auto; overflow:hidden; border:1px solid var(--relay-stroke-strong); border-radius:26px; box-shadow:0 2px 10px rgba(0,0,0,.06); }
header { display:flex; align-items:center; gap:12px; padding:14px 18px; border-bottom:1px solid var(--relay-stroke); }
header > span { display:grid; place-items:center; width:34px; height:34px; border-radius:50%; background:var(--relay-accent); color:var(--relay-accent-ink); font-size:13px; font-weight:600; }
header strong, header small { display:block; }
header strong { font-size:14px; font-weight:600; line-height:20px; }
header small { color:var(--relay-ink-3); font-size:12px; }
.trial__chat { display:flex; flex-direction:column; gap:10px; padding:18px 16px; background:var(--relay-layer-strong); }
.trial__line { align-self:flex-start; max-width:84%; padding:10px 14px; border-radius:4px 14px 14px 14px; background:var(--relay-layer); font-size:15px; line-height:22px; overflow-wrap:anywhere; white-space:pre-line; }
.trial__line.is-mine { align-self:flex-end; border-radius:14px 4px 14px 14px; background:color-mix(in srgb,var(--relay-green) 20%,var(--relay-layer)); }
.trial__line.is-note { align-self:center; padding:0; background:none; color:var(--relay-ink-3); font-size:13px; }
.trial__time { align-self:center; color:var(--relay-ink-3); font-size:12px; }
.trial__file { display:flex; align-items:center; gap:8px; margin-bottom:8px; padding:9px 10px; border-radius:8px; background:var(--relay-layer-strong); }
.trial__file b { font-weight:600; }
.trial__taps { display:flex; flex-wrap:wrap; gap:8px; }
.trial__taps button:hover:not(:disabled) { background:var(--relay-accent-soft); }
.trial__taps button:focus-visible { outline:2px solid var(--relay-accent); outline-offset:2px; }
.trial__taps button:disabled { border-color:var(--relay-stroke); color:var(--relay-ink-3); }
form { display:flex; align-items:center; gap:8px; padding:12px 16px; border-top:1px solid var(--relay-stroke); }
form input { flex:1; min-width:0; height:42px; padding:0 16px; border:1px solid var(--relay-control-border); border-radius:21px; background:var(--relay-layer); color:var(--relay-ink); font-size:15px; }
form input:focus-visible { outline:2px solid var(--relay-accent); }
form :deep(.relay-button) { color:var(--relay-accent-text); }
.trial__after { display:flex; flex-wrap:wrap; align-items:center; justify-content:center; gap:8px; margin-top:-4px; font-size:15px; }
</style>
