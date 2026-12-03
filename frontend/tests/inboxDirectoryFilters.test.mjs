import { useLoadMore } from '../src/composables/useLoadMore.js'
import test from 'node:test'
globalThis.ResizeObserver ??= class { observe() {} disconnect() {} }
globalThis.requestAnimationFrame ??= callback => setImmediate(callback)
import { canLinkRow } from '../src/services/inboxRows.js'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { computed, effectScope, nextTick, ref, watch } from 'vue'
import { coreApi } from '../src/services/coreApi.js'
import { defaultMedium, mediumOptions } from '../src/services/enabledChannels.js'
import { mergeChangedRows, mergeFirstPage, newestActivity } from '../src/services/inboxRows.js'
import { heldRefresh, listRefresh } from '../src/services/realtimeRefreshQueue.js'
import { TABS, channelOptions, filterChips, filterParams, loadFilters, saveFilters, storageKey, withoutFilter, withoutFilters, VIEWS, listParams, replyParams, routeFilters } from '../src/services/inboxFilters.js'

const source = await readFile(new URL('../src/components/messages/InboxDirectory.vue', import.meta.url), 'utf8')
const script = source.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*\n/gm, '')
const make = new Function('useLoadMore','defineProps', 'defineEmits', 'inject', 'onMounted', 'onBeforeUnmount', 'computed', 'ref', 'watch', 'coreApi', 'useRealtimeRefresh', 'mediumOptions', 'useQueueCounts', 'defaultMedium', 'useMobileLayout', 'mergeChangedRows', 'mergeFirstPage', 'newestActivity', 'listRefresh', 'heldRefresh', 'useChatFolders',
  'hasManyNumbers', 'INBOX_ROWS', 'TABS', 'channelOptions', 'filterChips', 'filterParams', 'loadFilters', 'saveFilters', 'withoutFilter', 'withoutFilters', 'VIEWS', 'listParams',
  'nextTick', 'inboxCache', 'canLinkRow', 'replyParams', 'routeFilters',
  script + '\nreturn { mode, view, filters, activeFilters };').bind(null, useLoadMore)
const capabilities = { enabled_channels: ['WhatsApp'], inbox_channels: [
  { name: 'WA-1', label: 'Sales line', address: '+91 1', medium: 'WhatsApp' }, { name: 'WA-2', label: 'Support line', address: '+91 2', medium: 'WhatsApp' }] }
const settle = async () => { for (let i = 0; i < 5; i++) await new Promise(resolve => setImmediate(resolve)) }

test('saved filters, tab and sidebar view drive the list and counts, and every change is saved for the user', { timeout: 3000 }, async t => {
  const store = new Map(), requests = []
  const original = { fetch: globalThis.fetch, window: globalThis.window, frappe: globalThis.frappe, localStorage: globalThis.localStorage }
  globalThis.window = { frappe: { csrf_token: 'local-fixture' } }
  globalThis.frappe = { session: { user: 'ann@example.invalid' } }
  globalThis.localStorage = { getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) }
  store.set(storageKey('ann@example.invalid'), JSON.stringify({ tab: 'read', view: 'mine', channels: ['WA-2', 'TG-9'], businessType: 'Customer', businessName: 'CUST-1', businessLabel: 'Acme' }))
  globalThis.fetch = async url => { requests.push(Object.fromEntries(new URL(url, 'http://local').searchParams)); return Response.json({ message: { items: [], next: null } }) }
  const scope = effectScope()
  t.after(() => { scope.stop(); Object.assign(globalThis, original) })
  let mount, counted
  const state = scope.run(() => {
    return make(() => ({}), () => () => {}, () => ref(capabilities), fn => mount = fn, () => {}, computed, ref, watch, coreApi, () => {}, mediumOptions,
      (medium, params) => { counted = params; return { counts: ref({}) } }, defaultMedium, () => ref(false), mergeChangedRows, mergeFirstPage, newestActivity, listRefresh, heldRefresh,
      () => ({ folders: ref([]), changes: ref(0), moved: ref(null), move: async () => {} }),
      () => false, { rows: 'business' }, TABS, channelOptions, filterChips, filterParams, loadFilters, saveFilters, withoutFilter, withoutFilters, VIEWS, listParams, nextTick, { get() {}, set() {}, scroll() {} }, canLinkRow, replyParams, routeFilters)
  })
  await mount(); await settle()
  assert.deepEqual([state.mode.value, state.view.value], ['read', 'mine'])
  assert.deepEqual(requests.at(-1), { rows: 'business', mode: 'read', query: '', medium: 'WhatsApp', channels: '["WA-2"]', business_type: 'Customer', business_name: 'CUST-1', assigned: 'me', limit: '60' })
  assert.deepEqual(counted.value, { channels: '["WA-2"]', business_type: 'Customer', business_name: 'CUST-1', rows: 'business' }, 'Counts use the same filters as the list, for every view at once')
  assert.deepEqual(state.activeFilters.value.map(item => item.label), ['Support line', 'Customer: Acme'])

  state.mode.value = 'unread'
  state.view.value = 'unlinked'
  await nextTick(); await settle()
  assert.deepEqual(requests.at(-1), { rows: 'business', mode: 'unread', query: '', medium: 'WhatsApp', channels: '["WA-2"]', business_type: 'none', limit: '60' }, 'Not linked replaces the chosen record')

  state.view.value = 'starred'
  state.filters.value = withoutFilter(state.filters.value, 'business')
  await nextTick(); await settle()
  assert.deepEqual(requests.at(-1), { rows: 'business', mode: 'unread', query: '', medium: 'WhatsApp', channels: '["WA-2"]', starred: '1', limit: '60' })
  assert.deepEqual(JSON.parse(store.get(storageKey('ann@example.invalid'))), { tab: 'unread', view: 'starred', channels: ['WA-2', 'TG-9'], businessType: '', businessName: '', businessLabel: '', reply: '', group: null })
})

test('a dashboard link shows the chats it counted: every channel and medium, no search, its own filters', { timeout: 3000 }, async t => {
  const store = new Map(), requests = []
  const original = { fetch: globalThis.fetch, window: globalThis.window, frappe: globalThis.frappe, localStorage: globalThis.localStorage, location: globalThis.location, history: globalThis.history }
  globalThis.window = { frappe: { csrf_token: 'local-fixture' } }
  globalThis.frappe = { session: { user: 'ann@example.invalid' } }
  globalThis.localStorage = { getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) }
  globalThis.location = { hash: '#/messages?reply=needed&business_type=Customer' }
  globalThis.history = { replaceState: (data, title, hash) => { globalThis.location.hash = hash } }
  store.set(storageKey('ann@example.invalid'), JSON.stringify({ tab: 'read', view: 'mine', channels: ['WA-2'], businessType: 'Supplier', businessName: 'SUP-1' }))
  globalThis.fetch = async url => { requests.push(Object.fromEntries(new URL(url, 'http://local').searchParams)); return Response.json({ message: { items: [], next: null } }) }
  const scope = effectScope()
  t.after(() => { scope.stop(); Object.assign(globalThis, original) })
  let mount, counted
  scope.run(() => make(() => ({}), () => () => {}, () => ref(capabilities), fn => mount = fn, () => {}, computed, ref, watch, coreApi, () => {}, mediumOptions,
    (medium, params) => { counted = [medium, params]; return { counts: ref({}) } }, defaultMedium, () => ref(false), mergeChangedRows, mergeFirstPage, newestActivity, listRefresh, heldRefresh,
    () => ({ folders: ref([]), changes: ref(0), moved: ref(null), move: async () => {} }),
    () => false, { rows: 'business' }, TABS, channelOptions, filterChips, filterParams, loadFilters, saveFilters, withoutFilter, withoutFilters, VIEWS, listParams, nextTick, { get() {}, set() {}, scroll() {} }, canLinkRow, replyParams, routeFilters))
  await mount(); await settle()
  assert.equal(globalThis.location.hash, '#/messages')
  assert.deepEqual(requests.at(-1), { rows: 'business', mode: 'all', query: '', business_type: 'Customer', reply: 'needed', limit: '60' })
  assert.deepEqual([counted[0].value, counted[1].value], ['all', { business_type: 'Customer', reply: 'needed', rows: 'business' }], 'The counts drop the saved channel and medium too')
})
