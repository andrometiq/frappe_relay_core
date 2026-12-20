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
const { counts, adjustUnread } = useQueueCounts(medium, computed(() => ({ ...params.value, ...INBOX_ROWS })))
const mode = ref(filters.value.tab), view = ref(filters.value.view || 'all'), folder = ref(''), query = ref(''), rows = ref([]), next = ref(null), loading = ref(false), error = ref('')
const requestParams = computed(() => listParams(filters.value, options.value, view.value))
const folderDialogs = ref(null)
// Browsing by business type is its own view; every tab lists the chat rows, newest activity first.
const groupingView = computed(() => mode.value === 'business' && params.value.business_type !== 'none')
const filtersOpen = ref(false), filterButton = ref(null), mobileFilterButton = ref(null)
watch(() => [props.selected, props.businessName], () => { filtersOpen.value = false })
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
// Calm 3-pane single-list quick view switcher: Groups | Unread | Mine | Unlinked (plus All/Read tabs)
const activeQuickView = computed(() => {
  if (groupingView.value) return 'groups'
  if (view.value === 'mine') return 'mine'
  if (view.value === 'unlinked') return 'unlinked'
  if (mode.value === 'unread' && view.value === 'all' && !folder.value) return 'unread'
  return 'all'
})
function pickQuickView(target) {
  if (target === 'groups') {
    folder.value = ''
    if (view.value === 'unlinked') view.value = 'all'
    if (filters.value.businessType === 'none') filters.value = withoutFilter(filters.value, 'business')
    mode.value = 'business'
    return
  }
  if (target === 'unread') {
    folder.value = ''
    view.value = 'all'
    mode.value = 'unread'
    return
  }
  if (target === 'mine') {
    folder.value = ''
    if (view.value !== 'mine' || mode.value === 'business') mode.value = 'all'
    view.value = 'mine'
    return
  }
  if (target === 'unlinked') {
    folder.value = ''
    if (view.value !== 'unlinked' || mode.value === 'business') mode.value = 'all'
    view.value = 'unlinked'
    return
  }
  folder.value = ''
  view.value = 'all'
  mode.value = 'all'
}
function selectFolder(name) {
  folder.value = name || ''
  if (name) { view.value = 'all'; if (mode.value === 'business') mode.value = 'all' }
}
function selectView(name) {
  folder.value = ''
  view.value = name
  if (mode.value === 'business') mode.value = 'all'
}
const badgeCount = computed(() => activeFilters.value.length + (folder.value ? 1 : 0) + (view.value === 'starred' ? 1 : 0))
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
  if (rowList.value) resizes.observe(rowList.value)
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
const listTitle = computed(() => folder.value ? folderLabel(folders.value, folder.value) || 'Folder' : groupingView.value ? 'Groups' : VIEWS.find(([value]) => value === view.value)?.[1] || 'Inbox')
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
  if (row.kind === 'business') emit('business', row.doctype, {
    name: row.record,
    label: row.title,
    doctype_label: row.doctype_label || row.doctype,
    grouping_value: row.grouping_value || '',
    groups: Array.isArray(row.groups) ? row.groups : [],
    threads: Array.isArray(row.threads) ? row.threads : [],
    channel: row.channel || '',
    provider: row.provider || '',
    contact: row.contact || '',
  })
  else emit('select', row.name, row)
}
// Handlers are the same functions for every row, so a row re-renders only when its own data changes.
const canLink = row => canLinkRow(row, capabilities.value.manage)
const linkRow = row => rowActions.value.link(row)
const openActions = (event, target, row) => rowActions.value.open(event, target, row)
function rowChanged(row, values) {
  if ('unread' in values) {
    const wasUnread = Number(row.unread || 0) > 0
    const nextUnread = Number(values.unread || 0) > 0
    if (wasUnread !== nextUnread) adjustUnread?.(nextUnread ? 1 : -1)
    if (!nextUnread && Array.isArray(row.threads)) row.threads = row.threads.map(thread => ({ ...thread, unread: false }))
  }
  Object.assign(row, values)
  if (mode.value === 'unread' && 'unread' in values && !Number(values.unread || 0)) {
    rows.value = rows.value.filter(item => item !== row)
  }
}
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
// Local read mutations update the affected row and unread badge optimistically without refetching the directory.
function applyOwnReads(ownReads = []) {
  let delta = 0, needLoad = false
  for (const event of ownReads) {
    const method = event?.method, values = event?.values || {}, result = event?.result || {}
    const doctype = values.doctype || values.business_doctype || ''
    const record = values.name || values.business_name || ''
    const contact = values.contact || ''
    const match = row => doctype && record
      ? row.kind === 'business' && row.doctype === doctype && row.record === record
      : contact && row.kind !== 'business' && (row.name === contact || row.contact === contact)
    const row = rows.value.find(match)
    const wasUnread = Number(row?.unread || 0) > 0
    if (method === 'message_reads.mark_chat') {
      const nextUnread = Number(result.unread ?? (values.read ? 0 : 1))
      if (row) {
        row.unread = nextUnread
        if (nextUnread === 0 && Array.isArray(row.threads)) row.threads = row.threads.map(thread => ({ ...thread, unread: false }))
        if (mode.value === 'unread' && nextUnread === 0) rows.value = rows.value.filter(item => item !== row)
      } else if (mode.value === 'unread' && nextUnread > 0) {
        needLoad = true
      }
      if (wasUnread && nextUnread === 0) delta -= 1
      else if (!wasUnread && nextUnread > 0) delta += 1
    } else if (row) {
      const unreadThreads = Array.isArray(row.threads) ? row.threads.filter(thread => thread.unread) : []
      if (unreadThreads.length <= 1) {
        row.unread = 0
        if (Array.isArray(row.threads)) row.threads = row.threads.map(thread => ({ ...thread, unread: false }))
        if (mode.value === 'unread') rows.value = rows.value.filter(item => item !== row)
        if (wasUnread) delta -= 1
      }
    }
  }
  if (delta) adjustUnread?.(delta)
  if (needLoad) return load()
}
// Receipts change no row; new messages alone fetch only the changed rows.
function refresh({ kinds, ownReads } = {}) {
  const kind = listRefresh(kinds)
  if (groupingView.value || kind === 'none') return
  if (kind === 'own_reads') return applyOwnReads(ownReads)
  if (ownReads?.length) applyOwnReads(ownReads)
  if (kind === 'reload') return load()
  return kind === 'loaded' && !kinds.has('reads') && !kinds.has('chats') ? refreshChanged(kinds) : refreshFirstPage(kinds)
}
const live = heldRefresh(() => loading.value, refresh)
useRealtimeRefresh(['Relay Message'], ['messages', 'receipts', 'inbox', 'reads', 'chats', 'own_reads', 'permissions', 'contacts'], live.refresh)
</script>
<template>
  <InboxFolders v-if="capabilities.folders" ref="folderDialogs" v-model="folder" />
  <div class="inbox-list">
    <div class="inbox-list-top">
      <header class="inbox-list-head">
        <h2>{{ listTitle }}</h2>
        <span ref="filterButton" class="inbox-filter-trigger">
          <Button icon="filter" variant="ghost" :aria-pressed="badgeCount > 0" :aria-expanded="filtersOpen" aria-label="Filter chats, folders and numbers" title="Filter chats, folders and numbers" @click="filtersOpen = !filtersOpen" />
          <span v-if="badgeCount" class="inbox-filter-count" aria-hidden="true">{{ badgeCount }}</span>
        </span>
        <Button variant="solid" icon-left="plus" label="New" aria-label="New chat" title="New chat" @click="emit('start')" />
      </header>
      <Teleport v-if="isMobile && !selected && !businessName" to="#relay-header-actions" defer>
        <span ref="mobileFilterButton" class="inbox-filter-trigger">
          <Button icon="filter" variant="ghost" class="relay-header-icon hit-zone" :aria-pressed="badgeCount > 0" :aria-expanded="filtersOpen" aria-label="Filter chats" title="Filter chats" @click="filtersOpen = !filtersOpen" />
          <span v-if="badgeCount" class="inbox-filter-count" aria-hidden="true">{{ badgeCount }}</span>
        </span>
        <Button icon="plus" variant="ghost" class="relay-header-icon relay-header-new hit-zone" aria-label="New chat" title="New chat" @click="emit('start')" />
      </Teleport>

      <form v-if="!groupingView" class="inbox-search inbox-filters" role="search" @submit.prevent="load()">
        <TextInput v-model="query" type="search" aria-label="Search mobile, email, record or group" placeholder="Search mobile, email, record or group…" maxlength="80">
          <template #prefix><FeatherIcon name="search" :size="14" /></template>
          <template v-if="!isMobile && !query" #suffix><kbd aria-hidden="true">⌘K</kbd></template>
        </TextInput>
      </form>

      <nav class="inbox-view-pills" aria-label="Inbox views">
        <button type="button" class="inbox-view-pill hit-zone" :class="{ active: activeQuickView === 'all' }" :aria-pressed="activeQuickView === 'all'" @click="pickQuickView('all')">All</button>
        <button type="button" class="inbox-view-pill hit-zone" :class="{ active: activeQuickView === 'groups' }" :aria-pressed="activeQuickView === 'groups'" @click="pickQuickView('groups')">Groups</button>
        <button type="button" class="inbox-view-pill hit-zone" :class="{ active: activeQuickView === 'unread' }" :aria-pressed="activeQuickView === 'unread'" @click="pickQuickView('unread')">Unread<span v-if="counts.unread" class="pill-count">{{ counts.unread > 99 ? '99+' : counts.unread }}</span></button>
        <button type="button" class="inbox-view-pill hit-zone" :class="{ active: activeQuickView === 'mine' }" :aria-pressed="activeQuickView === 'mine'" @click="pickQuickView('mine')">Mine<span v-if="counts.mine" class="pill-count">{{ counts.mine > 99 ? '99+' : counts.mine }}</span></button>
        <button type="button" class="inbox-view-pill hit-zone" :class="{ active: activeQuickView === 'unlinked' }" :aria-pressed="activeQuickView === 'unlinked'" @click="pickQuickView('unlinked')">Unlinked</button>
      </nav>

      <nav v-if="!groupingView && (view === 'mine' || view === 'unlinked' || view === 'starred' || folder)" class="inbox-subtabs" aria-label="Inbox queues">
        <button v-for="[value, label, hint] in TABS" :key="value" type="button" class="inbox-tab hit-zone" :title="hint" :aria-pressed="mode === value" @click="mode = value">{{ label }}</button>
      </nav>
    </div>

    <div v-if="activeFilters.length || folder || view === 'starred'" class="inbox-filter-chips" role="group" aria-label="Active filters">
      <span v-if="folder" class="inbox-filter-chip">{{ folderLabel(folders, folder) || 'Folder' }}<button type="button" aria-label="Clear folder filter" @click="selectFolder('')"><FeatherIcon name="x" :size="12" /></button></span>
      <span v-if="view === 'starred'" class="inbox-filter-chip">Starred<button type="button" aria-label="Clear starred filter" @click="selectView('all')"><FeatherIcon name="x" :size="12" /></button></span>
      <span v-for="item in activeFilters" :key="item.key" class="inbox-filter-chip">{{ item.label }}<button type="button" :aria-label="'Remove filter ' + item.label" @click="filters = withoutFilter(filters, item.key)"><FeatherIcon name="x" :size="12" /></button></span>
    </div>

    <InboxFilterPanel v-model="filters" v-model:open="filtersOpen" v-model:medium="medium" :mediums="manyMediums ? chips : []"
      :anchor="isMobile ? mobileFilterButton : filterButton" :options="options" :folders="folders" :active-folder="folder"
      :can-folders="!!capabilities.folders" :active-view="view"
      @browse="browse" @select-folder="selectFolder" @select-view="selectView"
      @edit-folder="folderDialogs?.openEditor($event)" @delete-folder="folderDialogs?.confirmRemove($event)" />

    <BusinessDirectory v-if="groupingView" :filters="{ ...browseParams, medium: medium === 'all' ? undefined : medium }" :selected="businessName" :selected-doctype="businessType" :busy="busy" @navigate="emit('navigate')" @select="(doctype, record) => emit('business', doctype, record)" @chat="(name, tile) => emit('select', name, tile)" />
    <template v-else>
      <div v-if="error" class="px-3 py-3"><ErrorMessage :message="error" /><Button label="Retry" class="mt-2" @click="load()" /></div>
      <div ref="rowList" class="directory-rows" :aria-busy="loading" @scroll.passive="onScroll">
        <InboxRow v-for="row in rows" :key="row.name" :row="row" :pressed="isOpen(row)" :busy="busy" :many-numbers="manyNumbers" :capabilities="capabilities" :folders="folders" :can-link="canLink(row)"
            @open="openRow" @menu="openRowMenu" @press="pressStart" @release="pressEnd" @link="linkRow" @actions="openActions" />
        <LoadingRows v-if="loading && !rows.length" label="Loading chats…" />
        <WorkspaceState v-if="!loading && !rows.length && !error" compact :icon="mode === 'unread' ? 'check' : 'message-square'" :title="query || activeFilters.length ? 'No chats found' : folder ? 'No chats in this folder' : view === 'unlinked' ? 'Every chat is linked' : view === 'mine' ? 'No chats assigned to you' : view === 'starred' ? 'No starred chats' : mode === 'unread' ? 'You’re all caught up' : 'No chats yet'" :description="query ? 'Try a different mobile, email, record or group.' : activeFilters.length ? 'No chat matches these filters.' : folder ? 'Chats you move to this folder show here.' : view === 'starred' ? 'Star a chat from its menu to keep it here.' : mode === 'all' && view === 'all' ? 'Press New to message a contact.' : ''"><Button v-if="query" label="Clear search" @click="query = ''" /><Button v-else-if="activeFilters.length" label="Clear filters" @click="filters = withoutFilters(filters)" /><Button v-else-if="mode === 'all' && view === 'all' && !folder" label="New chat" variant="solid" @click="emit('start')" /></WorkspaceState>
        <div v-if="next" ref="more" class="directory-load-more" aria-hidden="true" />
      </div>
      <InboxRowActions ref="rowActions" @changed="rowChanged" @error="message => error = message" />
    </template>
  </div>
</template>

<style scoped>
.inbox-list { display:flex; flex:1; flex-direction:column; min-width:0; min-height:0; background:var(--relay-panel); }
.inbox-list-top { display:flex; flex:none; flex-direction:column; gap:8px; padding:10px 12px; border-bottom:1px solid var(--relay-stroke); background:var(--relay-panel); }
.inbox-list-head { display:flex; flex:none; align-items:center; gap:6px; height:32px; }
.inbox-list-head h2 { flex:1; min-width:0; overflow:hidden; color:var(--relay-ink); font-size:15px; font-weight:600; text-overflow:ellipsis; white-space:nowrap; }
.inbox-list-head .relay-button--ghost { width:30px; min-width:30px; min-height:30px; height:30px; padding:0; color:var(--relay-ink-3); }
.inbox-list-head .relay-button--solid { min-height:28px; height:28px; padding:0 10px; font-size:12px; }
.inbox-search :deep(.relay-input-shell) { min-height:34px; height:34px; border-color:var(--relay-stroke); border-radius:8px; background:var(--relay-layer); }
.inbox-search :deep(.relay-input) { min-height:32px; font-size:12.5px; }
.inbox-view-pills { display:flex; align-items:center; gap:2px; padding:2px; border-radius:8px; background:var(--relay-layer-strong); }
.inbox-view-pill { flex:1; display:inline-flex; align-items:center; justify-content:center; gap:3px; height:26px; padding:0 5px; border-radius:6px; color:var(--relay-ink-3); font-size:11.5px; font-weight:500; white-space:nowrap; transition:background-color 120ms ease, color 120ms ease; }
.inbox-view-pill:hover { color:var(--relay-ink); }
.inbox-view-pill.active { background:var(--relay-layer); color:var(--relay-ink); font-weight:600; box-shadow:0 1px 2px rgba(15, 23, 42, .06); }
.inbox-view-pill:focus-visible { outline:2px solid var(--relay-accent); outline-offset:-2px; }
.pill-count { display:inline-flex; align-items:center; justify-content:center; min-width:15px; height:15px; padding:0 4px; border-radius:999px; background:var(--relay-accent-soft); color:var(--relay-accent-text); font-size:10px; font-weight:600; }
.inbox-subtabs { display:flex; flex:none; align-items:center; gap:4px; }
.inbox-tab { height:22px; padding:0 9px; border-radius:999px; color:var(--relay-ink-3); font-size:11.5px; font-weight:500; white-space:nowrap; }
.inbox-tab:hover { color:var(--relay-ink); background:var(--relay-hover); }
.inbox-tab[aria-pressed=true] { background:var(--relay-ink); color:var(--relay-layer); }
.inbox-tab:focus-visible { outline:2px solid var(--relay-accent); outline-offset:1px; }
.inbox-filter-trigger { position:relative; display:inline-flex; }
.inbox-filter-count { position:absolute; top:-3px; right:-3px; min-width:15px; height:15px; padding:0 4px; border-radius:8px; background:var(--relay-accent); color:var(--relay-accent-ink); font-size:10px; font-weight:600; line-height:15px; text-align:center; pointer-events:none; }
/* Clean 74px fixed-height row: never grows, zero clipping, browser skips off-screen rows. */
.directory-rows { --row-height:74px; flex:1; min-height:0; overflow:auto; }
@media (max-width:820px) {
  .inbox-list-head { display:none; }
  .inbox-list-top { padding:8px 12px; gap:8px; }
  .inbox-view-pills { gap:4px; overflow-x:auto; scrollbar-width:none; }
  .inbox-view-pills::-webkit-scrollbar { display:none; }
  .inbox-view-pill { flex:1 0 auto; height:32px; padding:0 8px; font-size:11.5px; }
  .directory-rows { --row-height:74px; }
}
.inbox-filter-chips { display:flex; flex-wrap:wrap; gap:5px; padding:7px 12px; border-bottom:1px solid var(--relay-stroke); background:var(--relay-panel); }
.inbox-filter-chip { display:inline-flex; align-items:center; gap:4px; max-width:100%; min-height:22px; padding:0 4px 0 8px; border-radius:999px; background:var(--relay-accent-soft); color:var(--relay-accent-text); font-size:11.5px; font-weight:500; overflow-wrap:anywhere; }
.inbox-filter-chip button { display:grid; place-items:center; width:18px; height:18px; border-radius:9px; }
.inbox-filter-chip button:hover { background:var(--relay-select); }
</style>
