import { useLoadMore } from '../src/composables/useLoadMore.js'
import test from 'node:test'
globalThis.ResizeObserver ??= class { observe() {} disconnect() {} }
globalThis.requestAnimationFrame ??= callback => setImmediate(callback)
import { canLinkRow } from '../src/services/inboxRows.js'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { computed, effectScope, nextTick, ref, watch } from 'vue'
import { coreApi } from '../src/services/coreApi.js'
import { onRealtime } from '../src/services/realtime.js'
import { defaultMedium, mediumOptions } from '../src/services/enabledChannels.js'
import { mergeChangedRows, mergeFirstPage, newestActivity } from '../src/services/inboxRows.js'
import { heldRefresh, listRefresh } from '../src/services/realtimeRefreshQueue.js'
import { TABS, channelOptions, filterChips, filterParams, loadFilters, saveFilters, withoutFilter, withoutFilters, VIEWS, listParams, replyParams, routeFilters } from '../src/services/inboxFilters.js'

test('read mutations refresh the unread queue without waiting for a socket, but failed reads do not', { timeout: 3000 }, async () => {
  const source = await readFile(new URL('../src/components/messages/InboxDirectory.vue', import.meta.url), 'utf8')
  const script = source.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*\n/gm, '')
  const make = new Function('useLoadMore','defineProps', 'defineEmits', 'inject', 'onMounted', 'onBeforeUnmount', 'computed', 'ref', 'watch', 'coreApi', 'useRealtimeRefresh', 'mediumOptions', 'useQueueCounts', 'defaultMedium', 'useMobileLayout', 'mergeChangedRows', 'mergeFirstPage', 'newestActivity', 'listRefresh', 'heldRefresh', 'useChatFolders',
    'hasManyNumbers', 'TABS', 'channelOptions', 'filterChips', 'filterParams', 'loadFilters', 'saveFilters', 'withoutFilter', 'withoutFilters', 'VIEWS', 'listParams',
    'nextTick', 'inboxCache', 'canLinkRow', 'replyParams', 'routeFilters',
    script + '\nreturn { mode, rows, loading };').bind(null, useLoadMore)
  const originalFetch = globalThis.fetch, originalWindow = globalThis.window
  let unread = 2, fail = false, loads = 0, mount, off, refreshed
  globalThis.window = { frappe: { csrf_token: 'local-fixture' } }
  globalThis.fetch = async (url, options) => {
    if (options.method === 'GET') {
      assert.match(url, /relay_core.inbox.directory/)
      loads++
      return Response.json({ message: { items: unread ? [{ name: 'contact', unread }] : [] } })
    }
    if (fail) return Response.json({ message: 'Read position belongs to another contact' }, { status: 417 })
    unread = 0
    return Response.json({ message: { unread } })
  }
  const scope = effectScope()
  try {
    const state = scope.run(() => make(() => ({}), () => () => {}, () => ({}), fn => mount = fn, () => {}, computed, ref, watch, coreApi,
      (_doctypes, kinds, refresh) => { off = onRealtime(event => { if (kinds.includes(event.kind)) refreshed = refresh() }) }, mediumOptions,
      () => ({ counts: ref({}) }), defaultMedium, () => ref(false), mergeChangedRows, mergeFirstPage, newestActivity, listRefresh, heldRefresh,
      () => ({ folders: ref([]), changes: ref(0), moved: ref(null), move: async () => {} }),
      () => false, TABS, channelOptions, filterChips, filterParams, loadFilters, saveFilters, withoutFilter, withoutFilters, VIEWS, listParams, nextTick, { get() {}, set() {}, scroll() {} }, canLinkRow, replyParams, routeFilters))
    await mount()
    state.mode.value = 'unread'
    await nextTick()
    while (state.loading.value) await new Promise(resolve => setImmediate(resolve))
    assert.equal(state.rows.value[0].unread, 2)
    const initial = loads
    for (const [method, values] of [
      ['inbox.update', { contact: 'contact', last_read: 'message' }],
      ['message_reads.mark', { contact: 'contact', messages: '["message"]' }],
      ['business_inbox.mark_visible', { doctype: 'Customer', name: 'customer', messages: '["message"]' }],
      ['message_reads.mark_chat', { contact: 'contact', read: 0 }],
    ]) {
      await coreApi(method, values, true)
      await refreshed
      assert.deepEqual(state.rows.value, [])
    }
    assert.equal(loads, initial + 4)
    await coreApi('inbox.update', { contact: 'contact' }, true)
    assert.equal(loads, initial + 4, 'Presence-only updates must not cause refresh loops')
    fail = true
    await assert.rejects(coreApi('inbox.update', { contact: 'contact', last_read: 'wrong-message' }, true), /another contact/)
    assert.equal(loads, initial + 4)
  } finally {
    off?.(); scope.stop()
    globalThis.fetch = originalFetch; globalThis.window = originalWindow
  }
})
