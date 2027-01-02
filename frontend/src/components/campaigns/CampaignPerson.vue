<script setup>
// One customer of the report who needs somebody: what they said and the one thing to do. The name opens the rest.
import { computed, ref } from 'vue'
import { Avatar, Button, Dropdown } from '@relay/ui'
import { answerTime, personLine } from '../../services/campaignPage.js'
import { ticketLink } from '../../services/ticketRefs.js'
import { useMobileLayout } from '../../composables/useMobileLayout'

const props = defineProps({ person: { type: Object, required: true }, campaign: { type: String, required: true }, kind: String, busy: Boolean })
const emit = defineEmits(['done', 'ticket', 'again'])
const phone = useMobileLayout(), open = ref(false)
const name = computed(() => props.person.person || '+' + props.person.destination)
const file = computed(() => '/api/method/relay_core.campaign_flow_report.document?' + new URLSearchParams({ name: props.campaign, row: props.person.sheet_row }))
const chat = computed(() => props.person.contact ? '#/messages?contact=' + encodeURIComponent(props.person.contact) : '')
const resend = computed(() => props.person.again !== 'no')
const menu = computed(() => [
  ...(props.person.ticket ? [] : [{ label: 'Make a ticket', icon: 'ticket', onClick: () => emit('ticket') }]),
  ...(props.person.document ? [{ label: /\.pdf$/i.test(props.person.document) ? 'Their PDF' : 'Their file', icon: 'file-text', onClick: () => window.open(file.value, '_blank', 'noopener') }] : []),
  ...(resend.value && chat.value ? [{ label: 'Open chat', icon: 'message-circle', onClick: () => window.open(chat.value, '_blank', 'noopener') }] : []),
  { label: 'Done', icon: 'check', onClick: () => emit('done', 1) },
])
</script>

<template>
  <li class="person" :class="{ 'is-done': person.done }" :data-row="person.sheet_row">
    <Avatar :label="name" />
    <div class="person__words"><button type="button" class="hit-zone" :aria-expanded="open" @click="open = !open">{{ name }}</button>
      <p v-if="person.done">done by {{ person.done.name }} · <button type="button" class="work-link hit-zone" :disabled="busy" @click="emit('done', 0)">Undo</button></p>
      <p v-else>{{ personLine(person, kind) }} <time :datetime="person.at">{{ answerTime(person.at) }}</time><a v-if="person.ticket" class="work-link hit-zone" v-bind="ticketLink(person.ticket.name, phone)" :title="person.ticket.subject">{{ person.ticket.name }}</a></p></div>
    <template v-if="!person.done">
      <Button v-if="resend" label="Send again" variant="outline" class="person__act" :disabled="busy" @click="emit('again')" />
      <a v-else-if="chat" class="relay-button relay-button--outline person__act" :href="chat" target="_blank" rel="noopener">Open chat</a>
      <Dropdown :options="menu" touch-targets><Button icon="more-horizontal" variant="ghost" class="hit-zone" :aria-label="'More for ' + name" title="More" :disabled="busy" /></Dropdown>
    </template>
    <dl v-if="open"><dt>Mobile number</dt><dd>+{{ person.destination }}</dd><template v-for="item in person.said" :key="item.question"><dt>{{ item.question }}</dt><dd>{{ item.text }} <time>{{ answerTime(item.at) }}</time></dd></template>
      <template v-if="person.late_answer"><dt>Answered late</dt><dd>{{ person.late_answer }} <time>{{ answerTime(person.late_at) }}</time></dd></template>
      <template v-for="item in person.changes" :key="item.at"><dt>Changed the answer</dt><dd>{{ item.from }} to {{ item.to }} <time>{{ answerTime(item.at) }}</time></dd></template>
      <template v-for="item in person.remarks" :key="item.message"><dt>Wrote</dt><dd>{{ item.text }} <time>{{ answerTime(item.at) }}</time></dd></template><dt>In the report</dt><dd>{{ person.outcome }}</dd><template v-if="kind === 'undelivered' && person.note"><dt>Why</dt><dd>{{ person.note }}</dd></template></dl>
  </li>
</template>

<style scoped>
.person { display:flex; flex-wrap:wrap; align-items:center; gap:0 12px; min-height:68px; padding:10px 0; border-bottom:1px solid var(--relay-stroke); font-size:15px; line-height:22px; }
.person > :deep(.relay-avatar) { width:36px; height:36px; font-size:13px; }
.person__words { flex:1; min-width:0; overflow-wrap:anywhere; }
.person__words > button { border-radius:4px; font-weight:600; text-align:left; }
.person__words > button:hover { text-decoration:underline; }
.person__words > button:focus-visible { outline:2px solid var(--relay-accent); outline-offset:2px; }
time { margin-left:2px; color:var(--relay-ink-3); font-size:13px; white-space:nowrap; }
p .work-link { margin-left:8px; white-space:nowrap; }
.is-done p, .is-done .person__words > button { color:var(--relay-ink-3); }
.is-done p .work-link { margin-left:0; }
.person__act { font-weight:600; text-decoration:none; }
dl { display:grid; flex-basis:100%; grid-template-columns:minmax(90px,200px) minmax(0,1fr); gap:4px 16px; margin:8px 0 4px 48px; font-size:14px; line-height:20px; overflow-wrap:anywhere; }
dt { color:var(--relay-ink-3); }
@media (max-width:820px) { .person { gap:0 10px; } .person__act { padding:0 10px; } dl { grid-template-columns:minmax(0,1fr); margin-left:46px; } dd { margin-bottom:6px; } }
</style>
