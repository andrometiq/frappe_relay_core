<script setup>
// Everything about a campaign that is not needed every day.
import { computed, inject, ref, watch } from 'vue'
import { Button, Dialog, FormControl } from '@relay/ui'
import FlowDetails from '../flows/FlowDetails.vue'
import { messageLine, sentence } from '../../services/campaignPage.js'
import { percent, shownCounters } from '../../services/campaignProgress.js'
import { hasManyNumbers, numberName } from '../../services/whatsappNumbers'
import { dateTime } from '../relativeTime'

const props = defineProps({ work: { type: Object, required: true }, answers: { type: Object, required: true }, campaign: { type: Object, required: true } })
const emit = defineEmits(['rows'])
const capabilities = inject('relayCapabilities')
const title = ref(''), hours = ref(72), closing = ref('')
watch(() => [props.campaign.title, props.campaign.reply_window_hours], ([name, time]) => { title.value = name; hours.value = time }, { immediate: true })
const busy = computed(() => props.work.busy.value), draft = computed(() => props.campaign.status === 'Draft'), flow = computed(() => props.campaign.flow)
const edited = computed(() => draft.value && (title.value.trim() !== props.campaign.title || Number(hours.value) !== props.campaign.reply_window_hours))
const keep = () => props.work.write('campaign_drafts.change', { ...(title.value.trim() !== props.campaign.title ? { title: title.value.trim() } : {}), reply_window_hours: Number(hours.value) })
const choices = computed(() => [{ value: '', label: 'Only send' }, ...props.answers.flows.value.map(row => ({ value: row.name, label: row.title + (row.usual ? ' (as last time)' : '') })),
  ...(flow.value?.flow && !props.answers.flows.value.some(row => row.name === flow.value.flow) ? [{ value: flow.value.flow, label: flow.value.title }] : []), { value: 'new', label: 'Make new ones' }])
if (draft.value && props.answers.possible.value) props.answers.options()
function choose(value) { if (value === 'new') props.answers.startNew(); else props.answers.configure(value) }
const shown = computed(() => props.answers.flow.draft && ['lines', 'changed'].includes(props.answers.mode.value))
const QUESTIONS = { cancel: () => draft.value || props.campaign.status === 'Scheduled' ? ['Throw this campaign away?', 'Nothing was sent. It stays in the list as stopped.', 'Throw away'] : ['Stop this campaign?', 'Messages that did not go out yet are not sent. Sent ones cannot be taken back.', 'Stop it'],
  close: () => ['End the flow for everybody?', 'Customers who have not answered get no more messages. This cannot be undone.', 'End the flow'] }
const question = computed(() => QUESTIONS[closing.value]?.() || [])
const act = action => props.work.write('bulk_campaigns.control', { action }), steer = action => props.work.write('campaign_flows.control', { action })
function sure() { const action = closing.value; closing.value = ''; if (action === 'close') steer('close'); else act('cancel') }
const state = computed(() => ({ Open: 'Running', Paused: 'The reminders are paused', Finished: 'Finished', Closed: 'Ended' })[flow.value?.state] || '')
const steps = computed(() => Object.entries(flow.value?.mapping || {}).map(([label, step]) => `${label}: ${flow.value.steps?.[step] || step}`))
</script>

<template>
  <div>
    <section class="work-section"><template v-if="draft"><FormControl v-model="title" class="work-field" label="Name" maxlength="100" :disabled="busy" /><FormControl v-model="hours" type="number" min="1" max="720" class="work-field" label="Answers count for this campaign, in hours" :disabled="busy" /><div v-if="edited"><Button label="Save" variant="solid" :loading="busy" :disabled="title.trim().length < 3" @click="keep" /></div></template>
      <dl v-else><dt>Message</dt><dd>{{ messageLine(campaign) }}</dd><dt>Started</dt><dd>{{ campaign.started_at ? sentence(campaign.started_at) : 'not yet' }}</dd><dt>Answers count</dt><dd>for {{ campaign.reply_window_hours }} hours</dd></dl></section>
    <section v-if="hasManyNumbers(capabilities)" class="work-section"><h3>WhatsApp number</h3><p>{{ numberName(capabilities, campaign.channel) || campaign.channel }}</p></section>
    <template v-if="draft && answers.possible.value"><section class="work-section"><FormControl type="select" class="work-field" label="After the answer" :model-value="flow?.flow || (shown ? 'new' : '')" :options="choices" :disabled="busy" @update:model-value="choose" /></section>
      <FlowDetails v-if="shown" :flow="answers.flow" :disabled="busy" />
      <section v-if="shown && answers.flow.dirty" class="work-section"><div><Button label="Save" icon-left="check" variant="solid" :loading="busy" @click="answers.save()" /></div></section></template>
    <section v-if="campaign.started_at" class="work-section"><h3>Delivery</h3><dl><template v-for="[key, label] in shownCounters(campaign.status, campaign.counts)" :key="key"><dt>{{ { total: 'Customers', queued: 'Not sent yet', failed: 'Not delivered', replied: 'Answered', skipped: 'Left out' }[key] || label }}</dt><dd>{{ (campaign.counts[key] || 0).toLocaleString('en-IN') }}<small v-if="!['total', 'skipped'].includes(key) && campaign.counts[key]">{{ percent(campaign.counts[key], campaign.counts.total) }}%</small></dd></template></dl>
      <div v-if="campaign.error_rows?.length"><button type="button" class="work-link hit-zone" @click="emit('rows')">Rows that were not sent</button></div></section>
    <section v-if="flow?.questions?.some(item => item.answers.length)" class="work-section"><h3>Answers</h3><template v-for="item in flow.questions.filter(row => row.answers.length)" :key="item.variable"><p class="work-quiet">{{ item.label }}</p>
      <div v-for="row in item.answers" :key="row.answer" class="bar"><span>{{ row.answer }}</span><b>{{ row.count }}</b><i :style="{ width: percent(row.count, item.answers.reduce((sum, other) => sum + other.count, 0)) + '%' }" /></div></template></section>
    <section v-if="flow && campaign.started_at" class="work-section"><h3>After the answer</h3><p v-if="state">{{ flow.title }}: {{ state }}</p><p v-for="text in steps" :key="text" class="work-quiet">{{ text }}</p><p class="work-quiet">{{ flow.reminders }} {{ flow.reminders === 1 ? 'reminder' : 'reminders' }} sent<template v-if="flow.reminders_refused">, {{ flow.reminders_refused }} not sent</template></p>
      <p v-if="!flow.enabled && ['Open', 'Paused'].includes(flow.state)" class="work-problem">This flow was turned off, so open chats of this campaign stop.</p>
      <div class="work-answers"><Button v-if="flow.state === 'Open'" label="Pause the reminders" variant="outline" :disabled="busy" @click="steer('pause')" /><Button v-if="flow.state === 'Paused'" label="Go on with the reminders" variant="outline" :disabled="busy" @click="steer('resume')" /><Button v-if="['Open', 'Paused'].includes(flow.state)" label="End the flow" variant="outline" :disabled="busy" @click="closing = 'close'" /></div></section>
    <section v-if="campaign.phases?.length" class="work-section"><details><summary>What happened when</summary><ol><li v-for="(row, index) in campaign.phases" :key="index">{{ dateTime(row.at) }}: {{ row.phase }}<small> {{ row.user }}</small></li></ol></details></section>
    <section v-if="['Draft', 'Scheduled', 'Running', 'Paused'].includes(campaign.status)" class="work-section"><div class="work-answers"><Button v-if="campaign.status === 'Running'" label="Pause sending" variant="outline" :disabled="busy" @click="act('pause')" /><Button v-if="campaign.status === 'Paused'" label="Go on sending" variant="solid" :disabled="busy" @click="act('resume')" />
      <Button :label="campaign.started_at ? 'Stop this campaign' : 'Throw away'" variant="outline" :disabled="busy" @click="closing = 'cancel'" /></div></section>
    <Dialog :model-value="Boolean(closing)" :options="{ title: question[0], size: 'sm' }" @update:model-value="value => { if (!value) closing = '' }"><p class="work-quiet">{{ question[1] }}</p>
      <template #actions><Button label="No" variant="outline" autofocus @click="closing = ''" /><Button :label="question[2]" variant="solid" theme="red" @click="sure" /></template></Dialog>
  </div>
</template>

<style scoped>
.work-section { font-size:14px; line-height:20px; overflow-wrap:anywhere; }
dl { display:grid; grid-template-columns:auto minmax(0,1fr); gap:6px 16px; }
dt { color:var(--relay-ink-3); }
dd { text-align:right; }
dd small { margin-left:6px; }
small { color:var(--relay-ink-3); font-size:12px; }
.bar { position:relative; display:flex; justify-content:space-between; gap:12px; padding-bottom:9px; }
.bar i { position:absolute; bottom:0; left:0; height:4px; border-radius:2px; background:var(--relay-accent); }
summary { min-height:28px; color:var(--relay-ink-3); font-weight:500; cursor:pointer; }
li { padding:4px 0; }
</style>
