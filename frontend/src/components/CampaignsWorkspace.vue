<script setup>
// WhatsApp > Campaigns: the list and one campaign on its page (#/whatsapp?tab=campaigns&campaign=NAME|new[&view=try]).
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { Button, Dropdown } from '@relay/ui'
import CampaignPage from './campaigns/CampaignPage.vue'
import WorkList from './work/WorkList.vue'
import { useDebouncedSearch } from '../composables/useDebouncedSearch'
import { useLoadMore } from '../composables/useLoadMore'
import { useRealtimeRefresh } from '../composables/useRealtimeRefresh'
import { campaignError } from '../services/campaignErrors.js'
import { parseCampaignGroupQuery } from '../services/campaignAudience.js'
import { keepZone, listDetail, listNow, listTime } from '../services/campaignPage.js'
import { coreApi } from '../services/coreApi'
import { whatsappRoute, whatsappSections } from '../services/navigation'
import { closeRoute, openRoute } from '../useViewRoute'

const LIST = '#/whatsapp?tab=campaigns'
const capabilities = inject('relayCapabilities')
const rows = ref([]), next = ref(null), query = ref(''), busy = ref(false), error = ref(''), name = ref(''), first = ref(''), group = ref(null), trying = ref(false), opened = ref(0), list = ref(null), page = ref(null)
const items = computed(() => rows.value.map(row => ({ name: row.name, title: row.title, detail: listDetail(row), time: listTime(row), now: listNow(row) })))
const ICONS = { templates: 'file-text', forms: 'clipboard-list', billing: 'credit-card' }
const menu = computed(() => [...whatsappSections(capabilities.value).filter(row => row.name !== 'campaigns'), { name: 'account', label: 'Account' }].map(row => ({ label: row.label, icon: ICONS[row.name] || 'settings', onClick: () => { location.hash = whatsappRoute(row.name) } })))
let request = 0
// A live refresh reads as many campaigns as are shown, so nothing jumps.
async function load(append = false) {
  const current = ++request
  busy.value = true; error.value = ''
  try {
    const found = await coreApi('campaigns.directory', { sort: 'newest', query: query.value.trim() || undefined, after: append ? next.value : undefined, limit: append ? undefined : Math.min(100, Math.max(30, rows.value.length)) })
    keepZone(found.time_zone)
    if (current === request) { rows.value = append ? [...rows.value, ...found.items] : found.items; next.value = found.next }
  } catch (e) { if (current === request) error.value = campaignError(e) } finally { if (current === request) busy.value = false }
}
const route = (value, view) => `${LIST}&campaign=${encodeURIComponent(value)}${view ? '&view=' + view : ''}`
function open(value) { openRoute(route(value), false); name.value = value; opened.value++ }
function close(back = true) {
  const last = name.value
  name.value = ''; first.value = ''; group.value = null; trying.value = false
  if (back) closeRoute(LIST)
  nextTick(() => list.value?.focusRow(last))
  load()
}
function created(value) { openRoute(route(value), true); name.value = value; first.value = '' }
function missing(message) { close(); nextTick(() => { error.value = message }) }
// "Try it" is a page of its own, so Back returns to the campaign.
function tryIt() { window.history.pushState({ relayList: true }, '', route(name.value, 'try')); trying.value = true }
function readRoute() {
  const [path, search] = location.hash.split('?'), values = new URLSearchParams(search || '')
  if (path !== '#/whatsapp' || values.get('tab') !== 'campaigns') return
  // The inbox sends a business group here (&business_type=…&group_path=…): a new campaign for it.
  const target = values.get('campaign') ? null : parseCampaignGroupQuery(location.hash), wanted = target ? 'new' : values.get('campaign') || ''
  // Back with changes that are not saved asks first.
  if (wanted !== name.value && page.value?.isDirty()) { openRoute(route(name.value), false); page.value.close(); return }
  trying.value = values.get('view') === 'try' && wanted === name.value
  if (values.get('view') === 'try' && !trying.value) window.history.replaceState(window.history.state, '', route(wanted))
  if (wanted === name.value) return
  if (!wanted) { close(false); return }
  if (target) window.history.replaceState(window.history.state, '', route('new'))
  group.value = target; first.value = values.get('template') || ''; name.value = wanted; opened.value++
}
useDebouncedSearch(query, () => load(), () => { ++request })
onMounted(() => { load(); readRoute(); window.addEventListener('popstate', readRoute) })
onBeforeUnmount(() => { ++request; window.removeEventListener('popstate', readRoute) })
useRealtimeRefresh(['Relay Campaign'], ['campaigns'], () => { if (!name.value) return load() })
const more = useLoadMore({ loading: busy, hasMore: next, error, load: () => load(true) })
</script>

<template>
  <div class="campaigns">
    <CampaignPage v-if="name" :key="opened" ref="page" :name="name === 'new' ? '' : name" :first="first" :group="group || undefined" :trying="trying" @close="close()" @created="created" @missing="missing" @try="tryIt" @tried="closeRoute(route(name))" />
    <WorkList v-else ref="list" v-model:query="query" title="Bulk campaigns" create="New campaign" :columns="['Campaign', 'Sent', 'Now']" :items="items" :busy="busy" :error="error" empty="No campaigns yet" hint="Send one message to many customers, and see here who needs you." @create="open('new')" @open="row => open(row.name)" @retry="load()">
      <template #menu><Dropdown :options="menu" touch-targets><Button icon="more-horizontal" variant="ghost" class="hit-zone" aria-label="WhatsApp menu" title="More" /></Dropdown></template>
      <div v-if="next" ref="more" class="h-px" aria-hidden="true" />
    </WorkList>
  </div>
</template>

<style scoped>.campaigns { display:flex; flex:1; flex-direction:column; min-height:0; background:var(--relay-layer); }</style>
