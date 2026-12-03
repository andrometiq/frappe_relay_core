<script setup>
import { useLoadMore } from '../../composables/useLoadMore'
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Button, ErrorMessage, FeatherIcon, TextInput } from '@relay/ui'
import { coreApi } from '../../services/coreApi'
import { useRealtimeRefresh } from '../../composables/useRealtimeRefresh'
import LoadingRows from '../LoadingRows.vue'
import WorkspaceState from '../WorkspaceState.vue'
import BusinessDirectory from './BusinessDirectory.vue'
import { defaultMedium, mediumChips } from '../../services/enabledChannels'
import { canLinkRow, mergeChangedRows, mergeFirstPage, newestActivity } from '../../services/inboxRows'
import { inboxCache } from '../../services/inboxCache'
import { heldRefresh, listRefresh } from '../../services/realtimeRefreshQueue'
import { INBOX_ROWS, useQueueCounts } from '../../composables/useQueueCounts'
import { useMobileLayout } from '../../composables/useMobileLayout'
import InboxFilterPanel from './InboxFilterPanel.vue'
import InboxFolders from './InboxFolders.vue'
import InboxSidebar from './InboxSidebar.vue'
import InboxRow from './InboxRow.vue'
import InboxRowActions from './InboxRowActions.vue'
import { useChatFolders } from '../../composables/useChatFolders'
import { folderLabel } from '../../services/chatFolders'
import { hasManyNumbers } from '../../services/whatsappNumbers'
import { TABS, VIEWS, channelOptions, filterChips, filterParams, listParams, loadFilters, replyParams, routeFilters, saveFilters, withoutFilter, withoutFilters } from '../../services/inboxFilters'
const props = defineProps({ selected: String, businessName: String, businessType: String, busy: Boolean })
const PAGE_SIZE = 60, APPEND_SLICE = 3
const emit = defineEmits(['select', 'business', 'start', 'navigate'])
const isMobile = useMobileLayout()
const capabilities = inject('relayCapabilities')
// Only switched-on channels are offered in the filter, and only when there is more than one to choose.
const chips = computed(() => mediumChips(capabilities.value).filter(chip => chip.enabled))
const manyMediums = computed(() => chips.value.length > 1)
const medium = ref(defaultMedium(capabilities.value))
// A site with two or more WhatsApp numbers names the number on each row.
const manyNumbers = computed(() => hasManyNumbers(capabilities.value))
// The tab and filters are kept per user in this browser.
const user = globalThis.frappe?.session?.user, storage = globalThis.localStorage
const filters = ref(loadFilters(storage, user))
const options = computed(() => channelOptions(capabilities.value, medium.value))
// The record browser takes the business and channel filters; the chat rows and counts also take the reply state and group.
const browseParams = computed(() => filterParams(filters.value, options.value))
const params = computed(() => ({ ...browseParams.value, ...replyParams(filters.value) }))
const activeFilters = computed(() => filterChips(filters.value, options.value))
// Each readable business record is one row; chats that no readable record covers stay contact rows.
const { counts } = useQueueCounts(medium, computed(() => ({ ...params.value, ...INBOX_ROWS })))
const mode = ref(filters.value.tab), view = ref(filters.value.view || 'all'), folder = ref(''), query = ref(''), rows = ref([]), next = ref(null), loading = ref(false), error = ref('')
const requestParams = computed(() => listParams(filters.value, options.value, view.value))
// The sidebar's Numbers pick one WhatsApp number, the same filter as ticking it in the filter panel.
const numbers = computed(() => channelOptions(capabilities.value, 'WhatsApp'))
const channelFilter = computed({ get: () => filters.value.channels, set: channels => { filters.value = { ...filters.value, channels } } })
const viewsOpen = ref(false), folderDialogs = ref(null)
// Browsing by business type is its own view; every tab lists the chat rows, newest activity first.
const groupingView = computed(() => mode.value === 'business' && params.value.business_type !== 'none')
const filtersOpen = ref(false), filterButton = ref(null), mobileFilterButton = ref(null)
watch(mode, value => { if (value !== 'business') filters.value = { ...filters.value, tab: value } })
// Picking a view or folder leaves the record browser for the chat list.
watch([view, folder], ([value]) => {
  filters.value = { ...filters.value, view: value }
  if (mode.value === 'business') mode.value = filters.value.tab
})
watch(filters, value => saveFilters(storage, user, value))
// A dashboard link names its filters in the hash; they replace the saved ones on the All chats view of every channel, with no
// search, and leave the hash, so the list shows the chats the dashboard counted.
function readRouteFilters() {
  const routed = routeFilters(globalThis.location?.hash || '')
  if (!routed) return
  history.replaceState(null, '', routed.hash)
  folder.value = ''; view.value = 'all'; medium.value = 'all'; query.value = ''
  filters.value = { ...filters.value, ...routed.filters }
  mode.value = routed.tab
}
readRouteFilters()
onMounted(() => globalThis.addEventListener?.('hashchange', readRouteFilters))
onBeforeUnmount(() => globalThis.removeEventListener?.('hashchange', readRouteFilters))
function browse() { mode.value = 'business' }
let generation = 0, searchTimer
function directoryPage(cursor) {
  return coreApi('inbox.directory', { rows: 'business', mode: mode.value, query: query.value, medium: medium.value === 'all' ? undefined : medium.value,
    ...requestParams.value, folder: folder.value || undefined, limit: PAGE_SIZE, ...cursor })
}
// A page renders a few rows a frame, so building it never holds up a scroll. A new list ends a page that is still rendering.
let listVersion = 0
async function appendInSlices(items) {
  const version = listVersion
  for (let index = 0; index < items.length && version === listVersion; index += APPEND_SLICE) {
    rows.value = [...rows.value, ...items.slice(index, index + APPEND_SLICE)]
    await new Promise(resolve => window.requestIdleCallback ? requestIdleCallback(resolve, { timeout: 100 }) : requestAnimationFrame(resolve))
  }
}
// A load never replaces shown rows: the first page merges into them in place, so a refresh keeps the list and the reader's place.
async function load(cursor = {}) {
  clearTimeout(searchTimer)
  if (groupingView.value) return
  const ticket = ++generation; loading.value = true; error.value = ''
  try {
    const page = await directoryPage(cursor)
    if (ticket !== generation) return
    if (cursor.after) { next.value = page.next; return await appendInSlices(page.items) }
    const merged = rows.value.length ? mergeFirstPage(rows.value, page) : page.items
    if (merged.length === page.items.length) next.value = page.next
    rows.value = merged
  } catch (e) { if (ticket === generation) { error.value = e.message; if (!rows.value.length) next.value = null } }
  finally { if (ticket === generation) { loading.value = false; live.release() } }
}
watch(query, (_value, _previous, onCleanup) => {
  ++generation; listVersion++; clearTimeout(searchTimer); error.value = ''; rows.value = []; next.value = null; loading.value = true
  searchTimer = setTimeout(() => load(), 300)
  onCleanup(() => { ++generation; clearTimeout(searchTimer) })
})
watch([mode, medium, () => JSON.stringify(requestParams.value), folder], () => { ++generation; listVersion++; rows.value = []; next.value = null; showCached(); load() })
onMounted(() => { showCached(); load(); watchHidden() })
// Every loaded row is plain DOM; the browser skips off-screen rows. Pages of 60 load about two pages ahead, so a scroll never reaches the end.
const rowList = ref(null)
const more = useLoadMore({ loading, hasMore: next, error, load: () => load(next.value), root: rowList, margin: '0px 0px 10000px 0px' })
const cacheKey = computed(() => JSON.stringify([user, mode.value, medium.value, query.value, requestParams.value, folder.value]))
// A cached list shows at once at its old scroll offset; the page that follows merges into it.
function showCached() {
  const list = inboxCache.get(cacheKey.value)
  if (!list) return
  rows.value = list.rows; next.value = list.next
  nextTick(() => { if (rowList.value) rowList.value.scrollTop = list.top })
}
watch([rows, next], () => { if (rows.value.length) inboxCache.set(cacheKey.value, rows.value, next.value) }, { flush: 'post' })
// A list hidden by an open chat has no height, so the browser drops its offset; it is written back only when the list shows again, never mid-scroll.
let lastTop = 0
function onScroll() {
  if (!rowList.value.clientHeight) return
  lastTop = rowList.value.scrollTop
  inboxCache.scroll(cacheKey.value, lastTop)
}
let resizes, hidden = false
function watchHidden() {
  resizes = new ResizeObserver(() => {
    const node = rowList.value, shown = !!node?.clientHeight
    if (shown && hidden) node.scrollTop = lastTop
    hidden = !shown
  })
  resizes.observe(rowList.value)
}
onBeforeUnmount(() => resizes?.disconnect())
const { folders, changes, moved } = useChatFolders()
// A move changes only that row; a folder view or a deleted folder reloads the page.
watch(moved, value => {
  const row = value && rows.value.find(item => item.name === value.contact)
  if (row) row.folder = value.folder
})
watch(changes, () => { if (folder.value) load() })
watch(folders, list => { if (folder.value && !list.some(item => item.name === folder.value)) folder.value = '' })
// A chat with no saved name shows its number; the number is the Frappe Contact name for such chats.
const listTitle = computed(() => folder.value ? folderLabel(folders.value, folder.value) || 'Folder' : VIEWS.find(([value]) => value === view.value)?.[1] || 'All chats')
const channelCount = computed(() => (capabilities.value.inbox_channels || []).length)
const subtitle = computed(() => channelCount.value ? `${channelCount.value} ${channelCount.value === 1 ? 'channel' : 'channels'}` : '')
const isOpen = row => row.kind === 'business' ? props.businessType === row.doctype && props.businessName === row.record : props.selected === row.name
const rowActions = ref()
function openRowMenu(event, row) {
  event.preventDefault()
  rowActions.value.open(event, event.currentTarget, row)
}
// Touch has no hover, so a long press opens the row menu; the click that ends the press does not open the chat.
let pressTimer, pressed = false
function pressStart(event, row) {
  pressed = false
  if (event.pointerType !== 'touch') return
  const target = event.currentTarget
  pressTimer = setTimeout(() => { pressed = true; rowActions.value.open(event, target, row) }, 500)
}
function pressEnd() { clearTimeout(pressTimer) }
function openRow(row) {
  if (pressed) { pressed = false; return }
  if (row.kind === 'business') emit('business', row.doctype, { name: row.record, label: row.title })
  else emit('select', row.name)
}
// Handlers are the same functions for every row, so a row re-renders only when its own data changes.
const canLink = row => canLinkRow(row, capabilities.value.manage)
const linkRow = row => rowActions.value.link(row)
const openActions = (event, target, row) => rowActions.value.open(event, target, row)
function rowChanged(row, values) { Object.assign(row, values) }
// Rows near the top slide to their new place after a live change; a scroll or a page load animates nothing.
function slideRows(change) {
  const node = rowList.value
  if (!node || node.scrollTop > node.clientHeight || matchMedia('(prefers-reduced-motion: reduce)').matches) return change()
  const top = el => el.getBoundingClientRect().top, shown = () => [...node.children].filter(el => el.dataset.chat).slice(0, 24)
  const before = new Map(shown().map(el => [el.dataset.chat, top(el)]))
  change()
  nextTick(() => shown().forEach(el => {
    const was = before.get(el.dataset.chat), shift = (was ?? top(el) - 8) - top(el)
    if (shift) el.animate([{ transform: `translateY(${shift}px)`, opacity: was === undefined ? 0 : 1 }, { transform: 'none', opacity: 1 }], { duration: 200, easing: 'ease' })
  }))
}
// A new message updates only the conversations active since the newest loaded row; other changes reload the page.
async function refreshChanged(kinds) {
  const since = newestActivity(rows.value)
  if (error.value || !since) return load()
  const ticket = ++generation
  try {
    const page = await directoryPage({ since })
    if (ticket !== generation) return live.hold(kinds)
    if (page.next) return load()
    slideRows(() => { rows.value = mergeChangedRows(rows.value, page.items) })
  } catch { if (ticket === generation) return load() }
}
// A read state change re-reads the first page in place, so the list keeps its rows and scroll.
async function refreshFirstPage(kinds) {
  if (error.value || !rows.value.length) return load()
  const ticket = ++generation
  try {
    const page = await directoryPage({})
    if (ticket === generation) slideRows(() => { rows.value = mergeFirstPage(rows.value, page) })
    else live.hold(kinds)
  } catch { if (ticket === generation) return load() }
}
// Receipts change no row; new messages alone fetch only the changed rows.
function refresh({ kinds } = {}) {
  const kind = listRefresh(kinds)
  if (groupingView.value || kind === 'none') return
  if (kind === 'reload') return load()
  return kind === 'loaded' && !kinds.has('reads') && !kinds.has('chats') ? refreshChanged(kinds) : refreshFirstPage(kinds)
}
const live = heldRefresh(() => loading.value, refresh)
useRealtimeRefresh(['Relay Message'], ['messages', 'receipts', 'inbox', 'reads', 'chats', 'permissions', 'contacts'], live.refresh)
</script>
<template>
  <InboxSidebar v-model:view="view" v-model:folder="folder" v-model:channels="channelFilter" v-model:query="query" v-model:open="viewsOpen" :counts="counts" :folders="folders"
    :numbers="numbers" :can-folders="!!capabilities.folders" :subtitle="subtitle" @start="emit('start')" @edit-folder="folderDialogs?.openEditor($event)" @delete-folder="folderDialogs?.confirmRemove($event)" />
  <InboxFolders v-if="capabilities.folders" ref="folderDialogs" v-model="folder" />
  <div class="inbox-list">
    <header class="inbox-list-head">
      <h2>{{ listTitle }}</h2>
      <span ref="filterButton" class="inbox-filter-trigger"><Button icon="filter" variant="ghost" :aria-pressed="activeFilters.length > 0 || mode === 'business'" :aria-expanded="filtersOpen" aria-label="Filter chats" title="Filter chats" @click="filtersOpen = !filtersOpen" /><span v-if="activeFilters.length" class="inbox-filter-count" aria-hidden="true">{{ activeFilters.length }}</span></span>
      <Button variant="solid" icon-left="plus" label="New" aria-label="New chat" title="New chat" @click="emit('start')" />
    </header>
    <Teleport v-if="isMobile && !selected && !businessName" to="#relay-header-actions" defer>
      <span ref="mobileFilterButton" class="inbox-filter-trigger"><Button icon="filter" variant="ghost" class="relay-header-icon hit-zone" :aria-pressed="activeFilters.length > 0 || mode === 'business'" :aria-expanded="filtersOpen" aria-label="Filter chats" title="Filter chats" @click="filtersOpen = !filtersOpen" /><span v-if="activeFilters.length" class="inbox-filter-count" aria-hidden="true">{{ activeFilters.length }}</span></span>
      <Button icon="plus" variant="ghost" class="relay-header-icon relay-header-new hit-zone" aria-label="New chat" title="New chat" @click="emit('start')" />
    </Teleport>
    <form v-if="isMobile && !groupingView" class="directory-search inbox-filters" role="search" @submit.prevent="load()">
      <TextInput v-model="query" type="search" aria-label="Search chats" placeholder="Search chats, contacts" maxlength="80"><template #prefix><FeatherIcon name="search" :size="16" /></template></TextInput>
    </form>
    <nav class="inbox-tabs" aria-label="Inbox queues">
      <button v-if="isMobile" type="button" class="inbox-view-picker hit-zone" aria-haspopup="dialog" :aria-expanded="viewsOpen" @click="viewsOpen = true">
        <span>{{ listTitle }}</span><FeatherIcon name="chevron-down" :size="14" /></button>
      <button v-for="[value, label, hint] in TABS" :key="value" type="button" class="inbox-tab hit-zone" :title="hint" :aria-pressed="mode === value" @click="mode = value">{{ label }}</button>
    </nav>
    <div v-if="activeFilters.length" class="inbox-filter-chips" role="group" aria-label="Active filters">
      <span v-for="item in activeFilters" :key="item.key" class="inbox-filter-chip">{{ item.label }}<button type="button" :aria-label="'Remove filter ' + item.label" @click="filters = withoutFilter(filters, item.key)"><FeatherIcon name="x" :size="12" /></button></span>
    </div>
    <InboxFilterPanel v-model="filters" v-model:open="filtersOpen" v-model:medium="medium" :mediums="manyMediums ? chips : []" :anchor="isMobile ? mobileFilterButton : filterButton" :options="options" @browse="browse" />
    <BusinessDirectory v-if="groupingView" :filters="{ ...browseParams, medium: medium === 'all' ? undefined : medium }" :selected="businessName" :selected-doctype="businessType" :busy="busy" @navigate="emit('navigate')" @select="(doctype, record) => emit('business', doctype, record)" @chat="name => emit('select', name)" />
    <template v-else>
      <div v-if="error" class="px-4 py-3"><ErrorMessage :message="error" /><Button label="Retry" @click="load()" /></div>
      <div ref="rowList" class="directory-rows" :aria-busy="loading" @scroll.passive="onScroll">
        <InboxRow v-for="row in rows" :key="row.name" :row="row" :pressed="isOpen(row)" :busy="busy" :many-numbers="manyNumbers" :capabilities="capabilities" :folders="folders" :can-link="canLink(row)"
            @open="openRow" @menu="openRowMenu" @press="pressStart" @release="pressEnd" @link="linkRow" @actions="openActions" />
        <LoadingRows v-if="loading && !rows.length" label="Loading chats…" />
        <WorkspaceState v-if="!loading && !rows.length && !error" compact :icon="mode === 'unread' ? 'check' : 'message-square'" :title="query || activeFilters.length ? 'No chats found' : folder ? 'No chats in this folder' : view === 'unlinked' ? 'Every chat is linked' : view === 'mine' ? 'No chats assigned to you' : view === 'starred' ? 'No starred chats' : mode === 'unread' ? 'You’re all caught up' : 'No chats yet'" :description="query ? 'Try a different name or number.' : activeFilters.length ? 'No chat matches these filters.' : folder ? 'Chats you move to this folder show here.' : view === 'starred' ? 'Star a chat from its menu to keep it here.' : mode === 'all' && view === 'all' ? 'Press New to message a contact.' : ''"><Button v-if="query" label="Clear search" @click="query = ''" /><Button v-else-if="activeFilters.length" label="Clear filters" @click="filters = withoutFilters(filters)" /><Button v-else-if="mode === 'all' && view === 'all' && !folder" label="New chat" variant="solid" @click="emit('start')" /></WorkspaceState>
        <div v-if="next" ref="more" class="directory-load-more" aria-hidden="true" />
      </div>
      <InboxRowActions ref="rowActions" @changed="rowChanged" @error="message => error = message" />
    </template>
  </div>
</template>

<style scoped>
.inbox-list { display:flex; flex:1; flex-direction:column; min-width:0; min-height:0; }
.inbox-list-head { display:flex; flex:none; align-items:center; gap:8px; height:52px; padding:0 14px; border-bottom:1px solid var(--relay-stroke); }
.inbox-list-head h2 { flex:1; min-width:0; overflow:hidden; color:var(--relay-ink); font-size:15px; font-weight:600; text-overflow:ellipsis; white-space:nowrap; }
.inbox-list-head .relay-button--ghost { width:30px; min-width:30px; min-height:30px; height:30px; padding:0; color:var(--relay-ink-3); }
.inbox-list-head .relay-button--solid { min-height:30px; height:30px; padding:0 10px; }
.inbox-tabs { display:flex; flex:none; align-items:center; gap:4px; padding:8px 12px; border-bottom:1px solid var(--relay-stroke); }
.inbox-tab { height:24px; padding:0 10px; border-radius:999px; color:var(--relay-ink-3); font-size:12.5px; font-weight:500; white-space:nowrap; }
.inbox-tab:hover { color:var(--relay-ink); background:var(--relay-hover); }
.inbox-tab[aria-pressed=true] { background:var(--relay-ink); color:var(--relay-layer); }
.inbox-tab:focus-visible, .inbox-view-picker:focus-visible { outline:2px solid var(--relay-accent); outline-offset:1px; }
.inbox-view-picker { display:inline-flex; align-items:center; gap:4px; min-width:0; max-width:46%; height:24px; margin-right:auto; padding:0 2px; color:var(--relay-ink); font-size:14px; font-weight:600; }
.inbox-view-picker > span { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.inbox-filter-trigger { position:relative; display:inline-flex; }
.inbox-filter-count { position:absolute; top:-3px; right:-3px; min-width:16px; height:16px; padding:0 4px; border-radius:8px; background:var(--relay-accent); color:var(--relay-accent-ink); font-size:10.5px; font-weight:600; line-height:16px; text-align:center; pointer-events:none; }
/* One fixed row height: a row never grows; longer text is cut with an ellipsis. The browser skips off-screen rows. */
.directory-rows { --row-height:87px; flex:1; min-height:0; overflow:auto; }
@media (max-width:768px) {
  .inbox-list-head { display:none; }
  .inbox-tabs { gap:2px; padding:6px 12px 8px; border-bottom:0; }
  .inbox-tab { height:26px; }
  /* 75px a row: 8px padding, name, preview and a 16px line of marks. */
  .directory-rows { --row-height:75px; }
}
.inbox-filter-chips { display:flex; flex-wrap:wrap; gap:6px; padding:8px 12px 0; }
.inbox-filter-chip { display:inline-flex; align-items:center; gap:4px; max-width:100%; min-height:22px; padding:0 4px 0 9px; border-radius:11px; background:var(--relay-accent-soft); color:var(--relay-accent-text); font-size:12px; overflow-wrap:anywhere; }
.inbox-filter-chip button { display:grid; place-items:center; width:20px; height:20px; border-radius:10px; }
.inbox-filter-chip button:hover { background:var(--relay-select); }
</style>
