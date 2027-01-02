<script setup>
// One bulk campaign. Before sending: the message, what follows the answer, the customers, the send card. After: the report.
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Button, Dialog, ErrorMessage, toast } from '@relay/ui'
import LoadingRows from '../LoadingRows.vue'
import FlowTrial from '../flows/FlowTrial.vue'
import MessageBubble from '../work/MessageBubble.vue'
import WorkPage from '../work/WorkPage.vue'
import CampaignAnswers from './CampaignAnswers.vue'
import CampaignCustomers from './CampaignCustomers.vue'
import CampaignDetails from './CampaignDetails.vue'
import CampaignLeftOut from './CampaignLeftOut.vue'
import CampaignMessage from './CampaignMessage.vue'
import CampaignPart from './CampaignPart.vue'
import CampaignPoll from './CampaignPoll.vue'
import CampaignReport from './CampaignReport.vue'
import CampaignSend from './CampaignSend.vue'
import FlowSummary from '../flows/FlowSummary.vue'
import { useCampaign } from '../../composables/useCampaign.js'
import { useCampaignAnswers } from '../../composables/useCampaignAnswers.js'
import { campaignError } from '../../services/campaignErrors.js'
import { customersLine, messageLine, preview, sentLine } from '../../services/campaignPage.js'

const props = defineProps({ name: { type: String, default: '' }, first: String, group: Object, trying: Boolean })
const emit = defineEmits(['close', 'created', 'missing', 'try', 'tried'])
const capabilities = inject('relayCapabilities')
const work = useCampaign(), { campaign, busy, error, reach } = work
const answers = useCampaignAnswers(work, capabilities), { flow, mode, unsaved } = answers
const details = ref(false), part = ref(''), rows = ref(false), leaving = ref(false), example = ref(null), pollOpen = ref(false), customers = ref(null)
onMounted(async () => { if (props.name && props.name !== campaign.value?.name) { await work.open(props.name); if (!campaign.value) emit('missing', error.value) } })
const draft = computed(() => campaign.value?.status === 'Draft'), planned = computed(() => campaign.value?.status === 'Scheduled'), checking = computed(() => campaign.value?.status === 'Importing')
const before = computed(() => !campaign.value || draft.value || planned.value || checking.value)
const sub = computed(() => !campaign.value ? 'Nothing is sent yet.' : planned.value ? 'Planned. Nothing is sent yet.' : before.value ? 'Not sent yet. Saved as a draft.' : sentLine(campaign.value))
const shown = computed(() => campaign.value && preview(campaign.value))
// The part that is being worked on is open; the ones before it fold to one line.
const unset = computed(() => mode.value === 'changed' && !flow.opened ? flow.nodes[0].choices.filter(row => !row.next).map(row => row.label) : [])
const editing = computed(() => draft.value && !unset.value.length && (flow.opened || unsaved.value) && ['lines', 'changed'].includes(mode.value))
const now = computed(() => !campaign.value || part.value === 'message' ? 1 : editing.value || unset.value.length || pollOpen.value || campaign.value.ready.state === 'needs_flow' ? 2 : 3)
const has = computed(() => Boolean(campaign.value?.counts?.total || campaign.value?.counts?.skipped)), line = computed(() => customersLine(campaign.value))
const ready = computed(() => campaign.value?.validated && campaign.value.counts.total > 0 && !checking.value)
const second = computed(() => now.value === 2 || mode.value === 'first' && draft.value ? 'now' : 'done')
const hold = computed(() => part.value === 'message' ? 'Finish part 1 first.' : unset.value.length ? `${unset.value.length} ${unset.value.length === 1 ? 'button has' : 'buttons have'} no next step: ${unset.value.join(', ')}.` : editing.value && unsaved.value || pollOpen.value ? 'Save part 2 first.' : part.value === 'customers' && customers.value?.hasSheet ? 'Check the customers first.' : '')
const quiet = computed(() => campaign.value?.template?.buttons.length ? 'Answers come into the chat as always.' : 'This message has no buttons. Answers come into the chat as always.')
watch(ready, value => { if (value && part.value === 'customers') part.value = '' })

async function message(values) {
  if (!campaign.value) { const made = await work.create(values); if (made) emit('created', made.name); return }
  const answer = await work.write('campaign_drafts.change', values)
  if (!answer) return
  part.value = answer.changed.customers === 'needed' ? 'customers' : ''; example.value = answer.changed.example
  if (answer.changed.customers === 'needed') toast('The customers do not fit the new message. Choose them again.')
}
const control = (action, values = {}) => work.write('bulk_campaigns.control', { action, ...values })
const send = values => control('start', values), plan = values => control('schedule', values), unplan = () => control('unschedule')
const dirty = computed(() => Boolean(draft.value && (flow.dirty || pollOpen.value)))
function close() { if (dirty.value) leaving.value = true; else emit('close') }
const unload = event => { if (dirty.value) event.preventDefault() }
onMounted(() => window.addEventListener('beforeunload', unload))
onBeforeUnmount(() => window.removeEventListener('beforeunload', unload))
defineExpose({ isDirty: () => dirty.value, close })
</script>

<template>
  <FlowTrial v-if="trying && flow.draft" :values="flow.values()" :texts="answers.texts.value" :row="answers.row.value" :file="shown?.file?.label" :back="campaign.title" :missing="flow.nodes[0].choices.some(row => !row.next) ? 'First say what each button does.' : ''" @close="emit('tried')" />
  <WorkPage v-else-if="campaign || !name" v-model:details="details" :title="campaign?.title || 'New campaign'" back="Bulk campaigns" :has-details="Boolean(campaign)" :busy="busy" :place="campaign?.started_at ? 'report' : 'draft'" @close="close">
    <template #sub><p class="work-sub" role="status">{{ sub }}</p></template>
    <template #actions><Button v-if="campaign?.status === 'Running'" label="Pause" variant="outline" class="work-action" :disabled="busy" @click="control('pause')" /><Button v-if="campaign?.status === 'Paused'" label="Go on sending" variant="solid" class="work-action" :disabled="busy" @click="control('resume')" /></template>
    <template v-if="campaign" #details><CampaignDetails :work="work" :answers="answers" :campaign="campaign" @rows="rows = true" /></template>
    <ErrorMessage v-if="error" :message="error" />
    <p v-if="campaign?.last_error && !before" class="work-problem" role="alert">{{ campaignError(campaign.last_error) }}</p>
    <template v-if="before">
      <div>
        <CampaignPart :number="1" title="The message" :state="now === 1 ? 'now' : 'done'" :action="draft && part !== 'message' ? 'Change' : ''" :disabled="busy || editing && flow.dirty" @act="part = 'message'">
          <template v-if="campaign && part !== 'message' && (editing || part)" #line>{{ messageLine(campaign) }}</template>
          <template v-if="!campaign || part === 'message' || !(editing || part)" #default>
            <CampaignMessage v-if="!campaign || part === 'message'" :campaign="campaign || undefined" :first="first" :busy="busy" @save="message" @cancel="part = ''" />
            <template v-else><MessageBubble :message="shown" /><p v-if="example" class="work-quiet">{{ example.person ? `${example.person} now gets` : 'The first customer now gets' }}: “{{ example.text }}”</p></template>
          </template>
        </CampaignPart>
        <CampaignPart :number="2" title="After the answer" :state="!campaign || part === 'message' ? 'later' : second" :action="campaign && draft && part === 'customers' && mode === 'lines' ? 'Change' : ''" :disabled="busy" @act="part = ''">
          <template v-if="!campaign || part === 'message' || campaign.poll || mode === 'plain' || mode === 'first' || part === 'customers' || editing" #line>
            <template v-if="!campaign || part === 'message'">What we do with Yes, No, or no answer.</template><template v-else-if="campaign.poll">A poll: the customer chooses one answer.</template><template v-else-if="mode === 'plain'">{{ quiet }}</template>
            <template v-else-if="mode === 'first'">{{ part === 'customers' ? 'Only send. Answers come into the chat as always.' : 'Nothing is set up for this message yet.' }}</template><FlowSummary v-else-if="part === 'customers'" :flow="flow" /><template v-else>Used every time you send this message.</template>
          </template>
          <template v-if="campaign && part !== 'message' && mode !== 'plain' && part !== 'customers' || campaign?.poll" #default>
            <CampaignPoll v-if="campaign.poll" :campaign="campaign" :busy="busy" @dirty="value => { pollOpen = value }" @save="poll => work.write('campaign_polls.configure', { poll })" />
            <CampaignAnswers v-else :answers="answers" :busy="busy" :read-only="!draft" :newer="Boolean(campaign.flow?.newer_version)" @try="emit('try')" />
          </template>
        </CampaignPart>
        <CampaignPart :number="3" title="The customers" :state="ready ? 'done' : campaign && now === 3 && mode !== 'first' ? 'now' : 'later'" :action="draft && has ? part === 'customers' ? 'Keep these' : 'Change' : ''" :disabled="busy || editing && flow.dirty" @act="part = part === 'customers' ? '' : 'customers'">
          <template #line>
            <template v-if="checking">We check every row now. Nothing is being sent.</template>
            <template v-else-if="has && (campaign.validated || planned)"><b>{{ line.ready }}</b>{{ line.own }}. {{ line.left }} <button v-if="campaign.error_rows?.length" type="button" class="work-link hit-zone" @click="rows = true">See it</button></template>
            <template v-else>{{ group ? [group.doctype, ...group.groupPath].join(' › ') : 'One Excel sheet with names and mobile numbers, or a group you have here.' }}</template>
          </template>
          <template v-if="draft && (!has || part === 'customers' || !campaign.validated)" #default><CampaignCustomers ref="customers" :work="work" :campaign="campaign" :prefill="group" @done="part = ''" @columns="part = 'customers'" /></template>
        </CampaignPart>
      </div>
      <CampaignSend v-if="campaign" :campaign="campaign" :hold="hold" :reach="reach" :busy="busy" :send="send" :plan="plan" :unplan="unplan" />
    </template>
    <CampaignReport v-else-if="campaign.started_at" :work="work" :campaign="campaign" />
    <CampaignLeftOut v-if="campaign" v-model="rows" :campaign="campaign" :busy="busy" @download="work.download('error_report')" />
    <Dialog v-model="leaving" :options="{ title: 'Leave without saving?', size: 'sm' }"><p class="work-quiet">What you changed in part 2 is lost. The campaign stays as a draft.</p>
      <template #actions><Button label="Leave" variant="outline" @click="leaving = false; emit('close')" /><Button label="Stay here" variant="solid" autofocus @click="leaving = false" /></template></Dialog>
  </WorkPage>
  <LoadingRows v-else label="Loading the campaign" :count="5" />
</template>
