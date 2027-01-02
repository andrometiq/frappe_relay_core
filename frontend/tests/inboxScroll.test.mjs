import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { inboxCache } from '../src/services/inboxCache.js'
import { mergeFirstPage } from '../src/services/inboxRows.js'

const source = path => readFile(new URL(path, import.meta.url), 'utf8')

test('the inbox renders every loaded row as plain DOM with no JS windowing', async () => {
  const inbox = await source('../src/components/messages/InboxDirectory.vue')
  assert.doesNotMatch(inbox, /Windowed/)
  assert.match(inbox, /<InboxRow v-for="row in rows" :key="row\.name"/)
  assert.match(inbox, /root: rowList/)
})

test('the inbox rows have one fixed height that a scroll never changes', async () => {
  const inbox = await source('../src/components/messages/InboxDirectory.vue')
  assert.match(inbox, /\.directory-rows \{ --row-height:74px;/)
  assert.match(inbox, /\.directory-rows \{ --row-height:74px; \}/)
  const row = await source('../src/components/messages/InboxRow.vue')
  assert.match(row, /\.directory-row \{ position:relative; height:var\(--row-height\); overflow:hidden; content-visibility:auto; contain-intrinsic-size:auto var\(--row-height\); \}/)
})

test('rows slide only after a live change near the top, never during a scroll or a page load', async () => {
  const inbox = await source('../src/components/messages/InboxDirectory.vue')
  assert.doesNotMatch(inbox, /TransitionGroup/)
  assert.match(inbox, /node\.scrollTop > node\.clientHeight/)
  assert.match(inbox, /slideRows\(\(\) => \{ rows\.value = mergeChangedRows/)
  assert.match(inbox, /slideRows\(\(\) => \{ rows\.value = mergeFirstPage/)
  assert.doesNotMatch(inbox, /rows\.value = \[\.\.\.rows\.value, \.\.\.page\.items\][^\n]*slideRows/)
})

test('a row component gets the same handlers for every row, so a page load leaves the other rows alone', async () => {
  const inbox = await source('../src/components/messages/InboxDirectory.vue')
  assert.match(inbox, /@open="openRow" @menu="openRowMenu" @press="pressStart" @release="pressEnd" @link="linkRow" @actions="openActions"/)
  assert.doesNotMatch(inbox, /@open="[^"]*\(row\)/)
})

test('the list shows no loader row and writes its offset back only when it shows again', async () => {
  const inbox = await source('../src/components/messages/InboxDirectory.vue')
  assert.match(inbox, /<div v-if="next" ref="more" class="directory-load-more" aria-hidden="true" \/>/)
  assert.doesNotMatch(inbox, /Loading more chats/)
  assert.match(inbox, /if \(shown && hidden\) node\.scrollTop = lastTop/)
})

test('a refresh merges into the shown rows and never replaces them', async () => {
  const inbox = await source('../src/components/messages/InboxDirectory.vue')
  assert.match(inbox, /const merged = rows\.value\.length \? mergeFirstPage\(rows\.value, page\) : page\.items/)
  assert.doesNotMatch(inbox, /inboxCache\.clear/)
  const shown = [{ name: 'a', unread: 1 }, { name: 'b' }]
  const merged = mergeFirstPage(shown, { items: [{ name: 'a', unread: 0 }, { name: 'b' }], next: null })
  assert.equal(merged[0], shown[0])
  assert.equal(merged[0].unread, 0)
})

test('loaded lists are kept in memory with their offset, the oldest list leaves first', () => {
  for (let index = 0; index < 10; index++) inboxCache.set('list-' + index, [{ name: 'row-' + index }], { after: 'x' })
  assert.equal(inboxCache.get('list-0'), undefined)
  assert.equal(inboxCache.get('list-9').rows[0].name, 'row-9')
  inboxCache.scroll('list-9', 420)
  inboxCache.set('list-9', [{ name: 'row-9' }], null)
  assert.equal(inboxCache.get('list-9').top, 420)
})

test('a page renders in slices of rows, and a new list ends a page that is still rendering', async () => {
  const inbox = await source('../src/components/messages/InboxDirectory.vue')
  assert.match(inbox, /index \+= APPEND_SLICE/)
  assert.match(inbox, /version === listVersion/)
  assert.match(inbox, /return await appendInSlices\(page\.items\)/)
})

test('the inbox asks for large pages and loads about two pages ahead', async () => {
  const inbox = await source('../src/components/messages/InboxDirectory.vue')
  assert.match(inbox, /limit: PAGE_SIZE/)
  assert.match(inbox, /margin: '0px 0px 10000px 0px'/)
})

test('the chat thread loads older pages on scroll or short page 1, keeps media frames fixed and formats times once', async () => {
  const thread = await source('../src/components/messages/MessageThread.vue')
  const style = await source('../src/style.css')
  assert.match(thread, /margin: '400px 0px'/)
  assert.match(thread, /userScrolled\.value \|\| props\.rows\.length < 15/)
  assert.match(thread, /const clock = new Intl\.DateTimeFormat/)
  assert.doesNotMatch(thread, /toLocale(Time)?String/)
  assert.doesNotMatch(style, /\.media-visual\.is-shown\{width:fit-content/)
})

test('a permissions change refreshes the thread in place', async () => {
  const messages = await source('../src/composables/useMessages.js')
  assert.match(messages, /if\(kinds\.has\('permissions'\)\)\{\+\+requestSequence;windows\.clear\(\);quietReload=true;\}/)
})

test('older pages never refetch the readers, and a bubble reserves room for the read-by stack only when it has one', async () => {
  const thread = await source('../src/components/messages/MessageThread.vue')
  assert.match(thread, /const readerNames=computed\(\(\)=>\(props\.rows\|\|\[\]\)\.filter\(row=>!row\._pending\)\.map\(row=>row\.name\)\.slice\(-150\)\)/)
  assert.match(thread, /watch\(\(\)=>props\.selected\+'\|'\+readerNames\.value\.join\(','\)/)
  assert.match(thread, /text!==shownReaders/)
  assert.match(thread, /\.conversation-bubble:has\(\.message-readers\)\{margin-bottom:24px\}/)
  assert.doesNotMatch(thread, /nth-last-child/)
})

test('the thread memoises each message row on its own template, scans for visible rows by bisection and keeps :has() off the page', async () => {
  const thread = await source('../src/components/messages/MessageThread.vue')
  const hold = await source('../src/components/messages/scrollHold.js')
  const motion = await source('../src/mobile.css')
  assert.match(thread, /<template v-for="message in threadRows" :key="message\.name"\s+v-memo="\[/)
  assert.doesNotMatch(thread.split('<article')[1].split('>')[0], /v-memo/)
  assert.match(thread, /firstRowBelow\(all, bounds\.top \+ 20\)/)
  assert.match(hold, /export function firstRowBelow/)
  assert.doesNotMatch(motion, /connected-inbox:has/)
  assert.match(motion, /\.connected-inbox\.is-pushing \.contact-directory/)
})

test('only the thread drives the list push and pop, never the empty pane', async () => {
  const inbox = await source('../src/components/ConnectedMessages.vue')
  assert.match(inbox, /const motion = \(element, value\) => \{ if \(!element\.classList\.contains\('whatsapp-empty-pane'\)\)/)
  for (const hook of ['before-enter', 'after-enter', 'enter-cancelled', 'before-leave', 'after-leave', 'leave-cancelled']) {
    assert.match(inbox, new RegExp(`@${hook}="motion\\(\\$event, `))
  }
})

test('a failed message row re-renders when its delivery reason opens', async () => {
  const thread = await source('../src/components/messages/MessageThread.vue')
  assert.match(thread.split('v-memo="[')[1].split(']">')[0], /reasonShown === message\.name/)
})
