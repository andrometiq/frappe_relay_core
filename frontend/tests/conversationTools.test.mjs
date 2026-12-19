import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
const read = path => readFile(new URL('../src/' + path, import.meta.url), 'utf8')
const connected = await read('components/ConnectedMessages.vue')

test('the chat header has no assignment control', async () => {
  assert.doesNotMatch(await read('components/messages/ConversationTools.vue'), /Assign|assignment|teams\.assign/)
})

test('the More menu lists notes, topics, cases, delivery failures, and search, and desktop header offers a quick Ticket action', () => {
  const menu = connected.split('const menuActions = computed')[1].split('function retryMessage')[0]
  const labels = [...menu.matchAll(/label:\s*'([^']+)'/g)].map(match => match[1])
  for (const expected of ['Internal notes', 'Topics', 'Cases', 'Delivery failures and retry', 'Search conversation']) {
    assert.ok(labels.includes(expected), `menuActions should include "${expected}"`)
  }
  assert.match(connected, /class="header-ticket-btn"[^>]*label="Ticket"/)
})

test('the More menu is one dropdown that closes itself on choice', async () => {
  const tools = await read('components/messages/ConversationTools.vue')
  assert.equal((tools.match(/<Dropdown /g) || []).length, 1)
  assert.doesNotMatch(tools, /useConversationPresence/)
})

test('only one side panel is open at a time and the details button toggles the details panel', () => {
  assert.match(connected, /const panel = ref\(''\);/)
  assert.match(connected, /notesOpen = computed\(\(\) => panel\.value === 'notes'/)
  assert.match(connected, /searchOpen = computed\(\(\) => panel\.value === 'search'\)/)
  assert.match(connected, /const drawerOpen = ref\(false\);/, 'Calm 3-pane default starts with the right record drawer closed')
  assert.match(connected, /contextShown = computed\(\(\) => panel\.value === 'contact' \|\| \(!panel\.value && drawerOpen\.value && !isMobile\.value\)\)/)
  assert.match(connected, /panel\.value = next \? 'contact' : ''/)
  assert.match(connected, /function closeDetails\(\) \{ linking\.value = false; drawerOpen\.value = false; panel\.value = ''; \}/)
  assert.match(connected, /<ChatPanel v-if="contextShown && !isMobile" [^>]*@close="closeDetails">/)
  assert.match(connected, /'panel-overlay': !docked/, 'A screen too narrow for a docked panel opens it over the chat')
  assert.doesNotMatch(connected, /contextOpen|notesOpen\.value = |searchOpen\.value = /)
  assert.match(connected, /<Button :icon="isMobile \? 'info' : 'panel-right'"[^>]*aria-label="Details"[^>]*@click="toggleInfo"/)
  assert.match(connected, /else if \(infoOpen\.value\) closeInfo\(\)/)
})

test('the header second line names the person, then phone, email and channel', () => {
  assert.match(connected, /whoLine = computed\(\(\) => \[whoName\.value, phone\.value, email\.value, channelCaption\.value\]/)
  assert.match(connected, /contactRecord\.value\?\.phone/, 'The saved mobile shows in an email chat too')
  assert.match(connected, /contactRecord\.value\?\.email/, 'The saved email shows in a WhatsApp chat too')
  assert.equal((connected.match(/<ContactEndpoints :phone="phone" :email="email" \/>/g) || []).length, 2, 'Phone and wide headers mark each address')
})

test('a switched-off channel shows a plain banner in place of replies', () => {
  assert.match(connected, /const replyOff = computed\(\(\) => channelOff\.value \? channelOffText\(provider\.value\) : ''\)/)
  assert.match(connected, /<EmailComposer v-if="!replyOff && /)
  assert.match(connected, /plainChatError\(loadFailed \? '' : error\)/)
})

test('the header shows at most three viewer avatars with names and a +n count', () => {
  assert.match(connected, /v-for="person in people\.slice\(0, 3\)"[^>]*size="sm"[^>]*:title="'Also viewing: ' \+/)
  assert.match(connected, /people\.length > 3[^]*\+\{\{ people\.length - 3 \}\}/)
})

test('both composers show the reply lock of the open thread and no channel menu', async () => {
  assert.match(connected, /<MessageComposer [^>]*:lock="lock"/)
  assert.match(connected, /<EmailComposer [^>]*:lock="lock"/)
  assert.doesNotMatch(connected, /SendChannel|chooseRecipient|#recipient/)
  const composer = await read('components/messages/MessageComposer.vue')
  assert.match(composer, /<ReplyLock v-if="lock" :lock="lock" \/>/)
  assert.doesNotMatch(composer, /SendNumber|useSendChannel|name="channel"/)
  const email = await read('components/messages/EmailComposer.vue')
  assert.match(email, /<ReplyLock v-if="lock" :lock="lock" \/>/)
  assert.doesNotMatch(email, /name="channel"/)
})

test('a reply shows a quote strip with the author and a cancel button', async () => {
  const composer = await read('components/messages/MessageComposer.vue')
  assert.match(composer, /const quoteAuthor = computed\(\(\) => source\.value\?\.sender\?\.name \|\| \(source\.value\?\.direction === 'Outgoing' \? 'You'/)
  assert.match(composer, /class="composer-quote-body"><strong>\{\{ quoteAuthor \}\}<\/strong>/)
  assert.match(composer, /aria-label="Cancel reply"/)
  assert.doesNotMatch(composer, /Replying to/)
  assert.match(connected, /@reply="replyTo"/)
})
