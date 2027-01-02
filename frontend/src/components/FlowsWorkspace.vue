<script setup>
// Automation > Flows: the list, how a new flow starts, and one flow on its page (#/flows?flow=NAME).
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { Button } from '@relay/ui'
import FlowPage from './flows/FlowPage.vue'
import WorkList from './work/WorkList.vue'
import WorkPage from './work/WorkPage.vue'
import { useDebouncedSearch } from '../composables/useDebouncedSearch'
import { useLoadMore } from '../composables/useLoadMore'
import { useRealtimeRefresh } from '../composables/useRealtimeRefresh'
import { coreApi } from '../services/coreApi'
import { newFlow, triggerSummary } from '../services/flowEditor'
import { newTemplateStep } from '../services/flowWaiting'
import { closeRoute, openRoute } from '../useViewRoute'

const LIST = '#/flows'
const capabilities = inject('relayCapabilities')
const campaigns = computed(() => Object.values(capabilities.value.channels || {}).some(features => features.campaign_flows))
const rows = ref([]), next = ref(null), query = ref(''), shown = ref('all'), busy = ref(false), error = ref('')
const flow = ref(null), choosing = ref(false), examples = ref([]), catalog = ref([]), list = ref(null), page = ref(null), opened = ref(0)
const items = computed(() => rows.value.filter(row => shown.value === 'all' || Boolean(row.enabled) === (shown.value === 'on')).map(row => ({ name: row.name, title: row.title, detail: row.legacy_key ? 'Brought over from WhatsApp Core' : '',
  time: { text: triggerSummary(row) === 'No trigger' ? 'From a campaign' : triggerSummary(row), quiet: true }, now: { text: row.enabled ? 'On' : row.published_version ? 'Off' : 'Not in use yet' } })))
let request = 0
async function load(append = false) {
  const current = ++request
  busy.value = true; error.value = ''
  try {
    const page = await coreApi('flows.service.directory', { after: append ? next.value : null, query: query.value })
    if (current === request) { rows.value = append ? [...rows.value, ...page.items] : page.items; next.value = page.next }
  } catch (e) { if (current === request) error.value = e.message } finally { if (current === request) busy.value = false }
}
async function open(name, route = true) {
  error.value = ''
  try {
    const read = await coreApi('flows.service.read', { name })
    if (route) openRoute(`${LIST}?flow=${encodeURIComponent(name)}`, Boolean(flow.value || choosing.value))
    choosing.value = false; flow.value = read; opened.value++
  } catch (e) { error.value = e.message; if (!route) closeRoute(LIST) }
}
function create(route = true) {
  if (route) openRoute(`${LIST}?flow=new`, false)
  flow.value = null; choosing.value = true
  if (campaigns.value) coreApi('flows.examples.directory').then(found => { examples.value = found }).catch(() => {})
}
// A new flow works as its maker on the only number, when the server finds one of each.
async function start(campaign, example) {
  error.value = ''
  try {
    const [found, more] = await Promise.all([coreApi('flows.service.defaults', {}).catch(() => ({})), example ? coreApi('flows.examples.read', { name: example }) : {}])
    flow.value = { ...newFlow(), execution_user: found.execution_user || '', channel: (campaign ? found.campaign_channel : found.channel) || '', ...(campaign ? { nodes: more.nodes || [newTemplateStep()], title: more.title || '', settings: more.settings || {} } : {}) }
    opened.value++; choosing.value = false
  } catch (e) { error.value = e.message }
}
async function close(route = true) {
  const name = flow.value?.name
  flow.value = null; choosing.value = false
  if (route) closeRoute(LIST)
  await nextTick(); list.value?.focusRow(name)
  load()
}
function saved(read) { if (!flow.value?.name) openRoute(`${LIST}?flow=${encodeURIComponent(read.name)}`, true); flow.value = read; load() }
// A #/flows?legacy=<old flow> link from WhatsApp Core opens the flow it was imported as.
async function readRoute() {
  if (location.hash.split('?')[0] !== LIST) return
  // Back with changes that are not saved asks first.
  if (page.value?.isDirty()) { openRoute(`${LIST}?flow=${encodeURIComponent(flow.value.name || 'new')}`, false); page.value.close(); return }
  const values = new URLSearchParams(location.hash.split('?')[1] || ''), name = values.get('flow'), legacy = values.get('legacy')
  if (legacy) {
    const page = await coreApi('flows.service.directory', { query: legacy }).catch(() => ({ items: [] }))
    const row = page.items.find(item => String(item.legacy_key || '').endsWith(':' + legacy))
    if (row) open(row.name)
  } else if (!name) { if (flow.value || choosing.value) close(false) }
  else if (name === 'new') { if (!choosing.value && (!flow.value || flow.value.name)) create(false) }
  else if (name !== flow.value?.name) open(name, false)
}
useDebouncedSearch(query, () => load(), () => { ++request })
onMounted(() => {
  if (!capabilities.value.flows) return
  load(); readRoute(); window.addEventListener('popstate', readRoute)
  coreApi('flows.actions.catalog').then(found => { catalog.value = found }).catch(() => {})
})
onBeforeUnmount(() => { ++request; window.removeEventListener('popstate', readRoute) })
useRealtimeRefresh(['Relay Flow'], ['flows'], () => load())
const more = useLoadMore({ loading: busy, hasMore: next, error, load: () => load(true) })
</script>

<template>
  <section class="v1-screen flows">
    <p v-if="!capabilities.flows" class="v1-content">Flows are turned off, or your role cannot manage them. A System Manager turns them on in Settings.</p>
    <FlowPage v-else-if="flow" :key="opened" ref="page" :start="flow" :catalog="catalog" @close="close()" @saved="saved" />
    <WorkPage v-else-if="choosing" title="How does the flow start?" back="Flows" @close="close()">
      <p v-if="error" class="work-problem" role="alert">{{ error }}</p>
      <ul class="flows__starts">
        <li v-if="campaigns"><button type="button" class="work-card" @click="start(true)"><strong>From a bulk campaign</strong><span>You send a message to many people. The flow goes on with the button each one taps.</span></button></li>
        <li><button type="button" class="work-card" @click="start(false)"><strong>From a chat</strong><span>A customer sends a command or a word, or taps a button of a message.</span></button></li>
        <li v-for="row in campaigns ? examples : []" :key="row.name"><button type="button" class="work-card" @click="start(true, row.name)"><strong>Example: {{ row.title }}</strong><span>{{ row.summary }}</span></button></li>
      </ul>
    </WorkPage>
    <WorkList v-else ref="list" v-model:query="query" title="Flows" :create="capabilities.manage ? 'New flow' : ''" :columns="['Flow', 'Starts', 'Now']" :items="items" :busy="busy" :error="error" empty="No flows yet" hint="A flow goes on with the chat by itself: questions, answers and reminders." @create="create()" @open="row => open(row.name)" @retry="load()">
      <template #note><div class="flows__shown" role="group" aria-label="Show"><Button v-for="[key, label] in [['all', 'All'], ['on', 'On'], ['off', 'Off']]" :key="key" :label="label" size="xs" :variant="shown === key ? 'outline' : 'ghost'" class="hit-zone" :aria-pressed="shown === key" @click="shown = key" /></div></template>
      <div v-if="next" ref="more" class="h-px" aria-hidden="true" />
    </WorkList>
  </section>
</template>

<style scoped>
.flows { display:flex; flex:1; flex-direction:column; min-height:0; }
.flows__shown { display:flex; gap:6px; margin:-8px 0 4px; }
@media (max-width:820px) { .flows__shown { margin-top:8px; } }
.flows__starts { display:grid; gap:12px; }
.flows__starts button { display:grid; gap:3px; width:100%; text-align:left; }
.flows__starts button:hover { border-color:var(--relay-accent); }
.flows__starts button:focus-visible { outline:2px solid var(--relay-accent); outline-offset:2px; }
.flows__starts strong { font-size:16px; font-weight:600; line-height:24px; }
.flows__starts span { color:var(--relay-ink-3); font-size:15px; line-height:22px; }
</style>
