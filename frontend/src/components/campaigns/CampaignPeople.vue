<script setup>
// All customers of a campaign behind one line, with filters and as Excel. A campaign that only sends lists its deliveries.
import { computed, ref, watch } from 'vue'
import { Badge, ErrorMessage, FeatherIcon, FormControl } from '@relay/ui'
import LoadingRows from '../LoadingRows.vue'
import { useDebouncedSearch } from '../../composables/useDebouncedSearch'
import { useLoadMore } from '../../composables/useLoadMore'
import { recipientLabel } from '../../services/campaignAudience.js'
import { campaignError } from '../../services/campaignErrors.js'
import { answerTime, people } from '../../services/campaignPage.js'
import { coreApi } from '../../services/coreApi.js'
import { resultTheme } from '../../services/flowWaiting.js'

const props = defineProps({ campaign: { type: Object, required: true } })
const open = defineModel('open', { type: Boolean, default: false }), outcome = defineModel('outcome', { type: String, default: '' })
const flow = computed(() => props.campaign.flow)
const pick = ref(''), query = ref(''), late = ref(false), status = ref(''), items = ref([]), next = ref(null), asked = ref([]), busy = ref(false), error = ref(''), stale = ref(false)
const answers = computed(() => (flow.value?.questions || []).flatMap(question => question.answers.map(row => ({ value: `${question.variable}|${row.answer}`, label: `${row.answer} (${row.count})` }))))
const filters = computed(() => {
  if (!flow.value) return { status: status.value || undefined }
  const [variable, ...answer] = pick.value.split('|')
  return { outcome: outcome.value || undefined, late: late.value ? 1 : undefined, ...(pick.value ? { variable, answer: answer.join('|') } : {}), query: query.value.trim() || undefined }
})
let request = 0
async function load(after) {
  const current = ++request
  busy.value = true; error.value = ''; stale.value = false
  try {
    const page = await coreApi(flow.value ? 'campaign_flow_report.report' : 'bulk_campaigns.read', { name: props.campaign.name, ...filters.value, after: after || undefined })
    if (current !== request) return
    const rows = flow.value ? page.items : page.recipients
    items.value = after ? [...items.value, ...rows] : rows; next.value = page.next; asked.value = page.questions || []
  } catch (e) { if (current === request) error.value = campaignError(e) } finally { if (current === request) busy.value = false }
}
watch([open, outcome, pick, late, status], () => { if (open.value) load() }, { immediate: true })
useDebouncedSearch(query, () => load(), () => { ++request })
// A list that somebody reads stays as it is; the newer one is one tap away.
watch(() => JSON.stringify([props.campaign.counts, flow.value?.outcomes, flow.value?.late, flow.value?.questions]), () => { if (open.value) stale.value = true })
const more = useLoadMore({ loading: busy, hasMore: next, error, load: () => load(next.value) })
const excel = computed(() => '/api/method/relay_core.campaign_flow_report.download?' + new URLSearchParams(Object.entries({ name: props.campaign.name, ...filters.value }).filter(([, value]) => value !== undefined)))
const who = row => row.person || (row.destination ? (/^\d+$/.test(row.destination) ? '+' : '') + row.destination : `Row ${row.sheet_row}`)
const file = row => '/api/method/relay_core.campaign_flow_report.document?' + new URLSearchParams({ name: props.campaign.name, row: row.sheet_row })
const said = row => asked.value.map(question => row.answers[question.variable]?.text).filter(Boolean).join(': ')
const theme = row => ({ Failed: 'red', Skipped: 'orange', Read: 'green', Delivered: 'green' })[row.status] || 'gray'
</script>

<template>
  <section aria-label="All customers">
    <div class="work-fold"><button type="button" class="hit-zone" :aria-expanded="open" @click="open = !open"><FeatherIcon name="chevron-down" :size="16" />All {{ people(campaign.counts.total) }}</button>
      <a v-if="flow" class="work-link" :href="excel" download><FeatherIcon name="download" :size="16" />Excel</a></div>
    <template v-if="open">
      <div class="all__filters"><template v-if="flow"><FormControl v-model="outcome" type="select" class="work-field" aria-label="Result" :options="[{ value: '', label: 'All results' }, ...flow.outcomes.map(row => row.outcome)]" />
        <FormControl v-if="answers.length" v-model="pick" type="select" class="work-field" aria-label="Answer" :options="[{ value: '', label: 'All answers' }, ...answers]" /><FormControl v-model="query" class="work-field" aria-label="Search a name or number" placeholder="Name or number" /><FormControl v-if="flow.late || late" v-model="late" type="checkbox" label="Answered late" /></template>
        <FormControl v-else v-model="status" type="select" class="work-field" aria-label="Show" :options="[{ value: '', label: 'Everybody' }, { value: 'Pending', label: 'Not sent yet' }, 'Sent', 'Delivered', 'Read', { value: 'Failed', label: 'Not delivered' }, { value: 'Skipped', label: 'Left out' }]" /></div>
      <button v-if="stale" type="button" class="work-link hit-zone" @click="load()"><FeatherIcon name="refresh-cw" :size="14" />Show what is new</button>
      <ErrorMessage v-if="error" :message="error" />
      <LoadingRows v-if="busy && !items.length" label="Loading the customers" :count="4" />
      <ul><li v-for="row in items" :key="row.sheet_row">
        <template v-if="flow"><div><component :is="row.contact ? 'a' : 'span'" class="all__name" v-bind="row.contact ? { href: '#/messages?contact=' + encodeURIComponent(row.contact), target: '_blank', rel: 'noopener', title: 'Open chat' } : {}">{{ who(row) }}</component>
          <small>{{ [said(row), ...(row.changes || []).map(change => `changed from ${change.from} to ${change.to}`), row.late_answer && `later ${row.late_answer}`, row.remarks?.length && `wrote “${row.remarks.at(-1).text}”`, row.reminders && `${row.reminders} ${row.reminders === 1 ? 'reminder' : 'reminders'}`, row.reminders_refused && `${row.reminders_refused} not sent`, row.reason].filter(Boolean).join(' · ') }}</small></div>
          <a v-if="row.document" class="work-link" :href="file(row)" target="_blank" rel="noopener" :aria-label="'File of ' + who(row)" :title="row.document"><FeatherIcon name="file-text" :size="16" /></a>
          <Badge class="work-pill" :label="row.outcome" :theme="resultTheme(row.outcome, flow.colors)" /></template>
        <template v-else><div><span class="all__name">{{ who(row) }}</span><small>{{ [row.replied_at && `answered ${answerTime(row.replied_at)}`, row.reason].filter(Boolean).join(' · ') }}</small></div><Badge class="work-pill" :label="recipientLabel(row)" :theme="theme(row)" /></template>
      </li></ul>
      <p v-if="!items.length && !busy && !error" class="work-quiet">Nobody here.</p>
      <div v-if="next" ref="more" class="h-px" aria-hidden="true" />
    </template>
  </section>
</template>

<style scoped>
.all__filters { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,160px),1fr)); gap:10px; align-items:center; padding:14px 0 8px; }
li { display:flex; align-items:center; gap:12px; min-height:52px; padding:8px 0; border-bottom:1px solid var(--relay-stroke); }
li > div { flex:1; min-width:0; overflow-wrap:anywhere; }
.all__name { font-size:15px; font-weight:500; line-height:22px; }
a.all__name:hover { text-decoration:underline; }
li small { display:block; color:var(--relay-ink-3); font-size:13px; line-height:18px; }
.relay-badge { flex:none; max-width:45%; }
.work-fold .work-link { font-size:14px; }
</style>
