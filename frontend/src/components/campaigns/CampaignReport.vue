<script setup>
// What came back from a campaign: first who needs somebody, then the numbers, then everybody.
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { Button, Dialog, ErrorMessage, FeatherIcon } from '@relay/ui'
import LoadingRows from '../LoadingRows.vue'
import CampaignPeople from './CampaignPeople.vue'
import CampaignPerson from './CampaignPerson.vue'
import CampaignPoll from './CampaignPoll.vue'
import { campaignError } from '../../services/campaignErrors.js'
import { people, steadyGroups } from '../../services/campaignPage.js'
import { coreApi } from '../../services/coreApi.js'

const props = defineProps({ work: { type: Object, required: true }, campaign: { type: Object, required: true } })
const flow = computed(() => props.campaign.flow), counts = computed(() => props.campaign.counts)
const list = ref(null), news = ref(0), error = ref(''), loading = ref(false), working = ref(false), acting = ref(false), root = ref(null), everybody = ref(null), notice = ref('')
const open = ref(false), outcome = ref('')
let request = 0, fresh = null
async function load() {
  if (!flow.value) return
  const current = ++request
  loading.value = !list.value; error.value = ''
  try {
    const found = await coreApi('campaign_attention.people', { name: props.campaign.name })
    if (current !== request) return
    fresh = found
    if (held() && list.value) ({ groups: list.value, news: news.value } = steadyGroups(list.value, found))
    else show()
  } catch (e) { if (current === request) error.value = campaignError(e) } finally { if (current === request) loading.value = false }
}
// A row that was just marked done stays with its Undo until somebody asks for the new list.
const held = () => working.value || Boolean(root.value?.querySelector('[aria-haspopup][aria-expanded=true]')) || list.value?.groups.some(group => group.items.some(row => row.done))
function show() { list.value = fresh; news.value = 0 }
watch(() => JSON.stringify([props.campaign.name, flow.value?.attention, flow.value?.outcomes, flow.value?.late, flow.value?.late_answers, flow.value?.remarked_at, counts.value.failed]), load, { immediate: true })
// While somebody points at the list or is inside it, nothing moves.
function leave() { nextTick(() => { working.value = Boolean(root.value?.contains(document.activeElement) || root.value?.matches(':hover')) }) }
onBeforeUnmount(() => { ++request })
const total = computed(() => list.value?.total ?? flow.value?.attention ?? 0)
function replace(person) { list.value = { ...list.value, groups: list.value.groups.map(group => ({ ...group, items: group.items.map(item => item.sheet_row === person.sheet_row ? { ...item, ...person } : item) })) } }
async function act(work) {
  if (acting.value) return undefined
  acting.value = true; error.value = ''; notice.value = ''
  try { return await work() } catch (e) { error.value = campaignError(e); return undefined } finally { acting.value = false }
}
const done = (group, person, value) => act(async () => {
  const answer = await coreApi('campaign_attention.done', { name: props.campaign.name, row: person.sheet_row, done: value }, true)
  ++request
  replace(answer.person)
  list.value = { ...list.value, total: answer.total, groups: list.value.groups.map(row => row.name === group.name ? { ...row, count: Math.max(0, row.count + (value ? -1 : 1)) } : row) }
  notice.value = value ? 'Done.' : 'It is open again.'
})
const ticket = person => act(async () => {
  const answer = await coreApi('campaign_attention.make_ticket', { name: props.campaign.name, row: person.sheet_row }, true)
  replace({ ...person, ticket: answer.ticket }); notice.value = `${answer.ticket.name} is made.`
})
const more = group => act(async () => {
  const page = await coreApi('campaign_attention.people', { name: props.campaign.name, group: group.name, after: group.next }), [found] = page.groups
  list.value = { ...list.value, groups: list.value.groups.map(row => row.name === group.name ? { ...row, next: found.next, items: [...row.items, ...found.items.filter(item => !row.items.some(old => old.sheet_row === item.sheet_row))] } : row) }
})
// Send again: one person, or everybody whose message failed.
const again = ref(null), failed = computed(() => props.campaign.again?.failed || 0)
const question = computed(() => {
  const person = again.value?.person
  if (!again.value) return {}
  if (!person) return { title: `Send again to ${people(again.value.expected)}?`, text: 'Their message did not arrive. It goes out to each of them once more.', label: `Send again to ${people(again.value.expected)}` }
  return { title: `Send again to ${person.person || '+' + person.destination}?`, text: person.again === 'ask' ? person.again_note : 'The message did not arrive. It goes out once more.', label: 'Send again' }
})
async function resend() {
  const { person, expected } = again.value || {}
  if (!expected || props.work.busy.value) return
  again.value = null
  const answer = await props.work.write('campaign_again.send', { expected, ...(person ? { row: person.sheet_row, ...(person.again === 'ask' ? { sure: 1 } : {}) } : {}) }, found => found.campaign)
  if (answer) { notice.value = 'It is on its way.'; if (flow.value) { fresh = null; working.value = false; list.value = null; load() } }
}
const numbers = computed(() => flow.value ? [...flow.value.outcomes.map(row => ({ name: row.outcome, count: row.count, pick: row.outcome })), ...(flow.value.late ? [{ name: 'Answered late', count: flow.value.late }] : [])]
  : [['replied', 'answered'], ['read', 'read it'], ['delivered', 'delivered'], ['sent', 'sent'], ['queued', 'not sent yet'], ['failed', 'not delivered']].filter(([key]) => key === 'replied' || counts.value[key] && (key !== 'sent' || counts.value.sent !== counts.value.delivered)).map(([key, name]) => ({ name, count: counts.value[key] || 0 })))
async function pick(row) { outcome.value = row.pick; open.value = true; await nextTick(); everybody.value?.$el.scrollIntoView({ block: 'start', behavior: 'smooth' }) }
</script>

<template>
  <div class="report">
    <section v-if="flow" class="work-box report__need" aria-label="What is needed"><h2>What is needed</h2><p class="work-box__text">{{ total ? `${people(total)} ${total === 1 ? 'needs' : 'need'} your attention.` : 'Nobody needs your attention.' }}</p></section>
    <section v-else-if="!campaign.poll" class="work-box report__need" aria-label="What came back"><h2>What came back</h2><p class="work-box__text">{{ counts.replied ? `${people(counts.replied)} answered. You find them in the chats.` : 'Nobody has answered yet.' }}</p></section>
    <ErrorMessage v-if="error" :message="error" /><p class="sr-only" role="status">{{ notice }}</p>
    <CampaignPoll v-if="campaign.poll" :campaign="campaign" />
    <LoadingRows v-if="loading" label="Loading who needs you" :count="3" />
    <div v-if="list" ref="root" class="report__groups" @pointerenter="working = true" @pointerleave="leave" @focusin="working = true" @focusout="leave">
      <button v-if="news" type="button" class="work-link hit-zone" @click="show"><FeatherIcon name="refresh-cw" :size="14" />Show what is new ({{ news }})</button>
      <section v-for="group in list.groups.filter(row => row.items.length)" :key="group.name" :aria-label="group.name">
        <div class="report__head"><h2>{{ group.name }}</h2><span>{{ group.count }}</span><button v-if="group.kind === 'undelivered' && failed > 1" type="button" class="work-link hit-zone" :disabled="work.busy.value" @click="again = { expected: failed }">Send again to all {{ failed }}</button></div>
        <ul><CampaignPerson v-for="person in group.items" :key="person.sheet_row" :person="person" :campaign="campaign.name" :kind="group.kind" :busy="acting || work.busy.value" @done="value => done(group, person, value)" @ticket="ticket(person)" @again="again = { person, expected: 1 }" /></ul>
        <button v-if="group.next" type="button" class="work-link hit-zone report__more" :disabled="acting" @click="more(group)">Show more</button>
      </section>
    </div>
    <p v-if="!flow && failed" class="report__failed"><span>The message did not arrive at {{ people(failed) }}.</span><Button :label="failed === 1 ? 'Send again' : `Send again to all ${failed}`" variant="outline" :disabled="work.busy.value" @click="again = { expected: failed }" /></p>
    <ul class="report__counts" aria-label="Results"><li v-for="row in numbers" :key="row.name"><component :is="row.pick ? 'button' : 'span'" :type="row.pick ? 'button' : undefined" :class="{ 'hit-zone': row.pick }" @click="row.pick && pick(row)"><b>{{ row.count.toLocaleString('en-IN') }}</b> {{ row.name }}</component></li></ul>
    <CampaignPeople ref="everybody" v-model:open="open" v-model:outcome="outcome" :campaign="campaign" class="report__all" />
    <Dialog :model-value="Boolean(again)" :options="{ title: question.title, size: 'sm' }" @update:model-value="value => { if (!value) again = null }"><p class="work-quiet">{{ question.text }}</p>
      <template #actions><Button label="No" variant="outline" autofocus @click="again = null" /><Button :label="question.label" icon-left="send" variant="solid" :disabled="work.busy.value" @click="resend" /></template></Dialog>
  </div>
</template>

<style scoped>
.report, .report__groups { display:grid; grid-template-columns:minmax(0,1fr); gap:22px; }
.report__need { padding:20px 24px; }
.report__head { display:flex; align-items:center; gap:6px; padding-bottom:10px; border-bottom:1px solid var(--relay-stroke); color:var(--relay-ink-3); font-size:15px; line-height:22px; }
.report__head h2 { color:var(--relay-ink); font-weight:600; }
.report__head .work-link { margin-left:auto; font-size:14px; }
.report__more { margin-top:10px; }
.report__failed { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:12px; font-size:15px; }
.report__counts { display:flex; flex-wrap:wrap; gap:6px 22px; color:var(--relay-ink-3); font-size:15px; line-height:22px; }
.report__counts b { color:var(--relay-ink); font-weight:600; }
.report__counts button { border-radius:4px; }
.report__counts button:hover { color:var(--relay-ink); text-decoration:underline; }
.report__counts button:focus-visible { outline:2px solid var(--relay-accent); outline-offset:3px; }
.report__all { margin-top:-4px; }
@media (max-width:820px) { .report, .report__groups { gap:18px; } .report__need { padding:16px; } }
</style>
