import test from 'node:test'
import assert from 'node:assert/strict'
import { addBelow, aiDraftAction, ticketDraftStore } from '../src/services/ticketDraft.js'

const NAME = 'TKT-00042', ticket = { name: NAME, contact: 'RELAY-CON-1', can_edit: true }
const ready = { available: true, reason: '' }
const settled = () => new Promise(resolve => setImmediate(resolve))

// A server with one draft, and a clock that the test moves.
function desk() {
  const calls = [], texts = [], timers = [], server = { draft: null, available: true, fail: {} }
  let keys = 0
  const api = async (method, values) => {
    calls.push([method.split('.')[1], values])
    if (server.fail[method.split('.')[1]]) throw Error(server.fail[method.split('.')[1]])
    if (method === 'ticket_drafts.start') server.draft = { id: values.draft, status: 'Writing', text: '', error: '', seconds: 90 }
    if (method === 'ticket_drafts.cancel') server.draft = null
    return method === 'ticket_drafts.read' ? { available: server.available, reason: server.available ? '' : 'No AI', draft: server.draft && { ...server.draft } } : { ...server.draft }
  }
  const store = ticketDraftStore(api, NAME, { onText: text => texts.push(text), newKey: () => 'key-' + ++keys,
    later: (run, wait) => timers.push({ run, wait }), never: id => { if (id) timers[id - 1] = null } })
  return { calls, texts, timers, server, store, asked: method => calls.filter(call => call[0] === method).length,
    finish(values) { Object.assign(server.draft, values); store.changed({ kind: 'ticket_draft', ticket: NAME }); return settled() } }
}

test('the button is hidden without AI or a chat to answer, and off with the reason while the AI cannot write', () => {
  assert.equal(aiDraftAction({ ticket, aiEnabled: false, state: ready }), null)
  assert.equal(aiDraftAction({ ticket: { ...ticket, can_edit: false }, aiEnabled: true, state: ready }), null)
  assert.equal(aiDraftAction({ ticket: { ...ticket, contact: null }, aiEnabled: true, state: ready }), null)
  assert.equal(aiDraftAction({ ticket, aiEnabled: true, state: ready }).disabled, false)
  assert.deepEqual(aiDraftAction({ ticket, aiEnabled: true, state: { available: false, reason: 'No AI is set up for this chat' } }), { disabled: true, title: 'No AI is set up for this chat' })
  assert.equal(aiDraftAction({ ticket, aiEnabled: true, state: null }).disabled, true)
  assert.deepEqual(aiDraftAction({ ticket, aiEnabled: true, state: null, error: 'Not accessible' }), { disabled: true, title: 'Not accessible' })
})

test('a draft goes below the typed text, or alone into an empty box', () => {
  assert.equal(addBelow('Dear Meena, \n', 'It ships today.'), 'Dear Meena,\n\nIt ships today.')
  assert.equal(addBelow('  ', 'It ships today.'), 'It ships today.')
})

test('the text comes once, after the live event of this ticket', async () => {
  const { store, calls, texts, server, asked, finish } = desk()
  await store.start('say sorry')
  assert.deepEqual(calls[0], ['start', { name: NAME, draft: 'key-1', hint: 'say sorry' }])
  assert.equal(store.writing.value, 'key-1')
  await store.start('again')
  assert.equal(asked('start'), 1)
  store.changed({ kind: 'ticket_draft', ticket: 'TKT-00043' }); store.changed({ kind: 'tickets' })
  await settled()
  assert.equal(asked('read'), 0, 'an event of another ticket is not read')
  await finish({ status: 'Ready', text: 'We are checking it.' })
  assert.deepEqual(texts, ['We are checking it.'])
  assert.equal(store.writing.value, '')
  store.changed({ kind: 'ticket_draft', ticket: NAME }); store.changed({ kind: 'reconnect' })
  await settled()
  assert.deepEqual([texts.length, asked('read')], [1, 1])
  assert.equal(server.draft.status, 'Ready')
})

test('a reconnect reads once and a draft that still runs goes on', async () => {
  const { store, texts, server, asked } = desk()
  await store.start('')
  store.changed({ kind: 'reconnect' }); await settled()
  assert.deepEqual([asked('read'), store.writing.value, texts.length], [1, 'key-1', 0])
  Object.assign(server.draft, { status: 'Ready', text: 'Done' })
  store.changed({ kind: 'reconnect' }); await settled()
  assert.deepEqual(texts, ['Done'])
})

test('a cancelled draft, and one of a screen that is gone, never arrives', async () => {
  const first = desk()
  await first.store.start('')
  const late = { ...first.server.draft, status: 'Ready', text: 'Too late' }
  first.store.cancel()
  assert.deepEqual(first.calls.at(-1), ['cancel', { name: NAME, draft: 'key-1' }])
  first.server.draft = late
  first.store.changed({ kind: 'ticket_draft', ticket: NAME }); await settled()
  assert.deepEqual([first.texts, first.store.error.value], [[], ''])

  const second = desk()
  await second.store.start('')
  Object.assign(second.server.draft, { status: 'Ready', text: 'For the old ticket' })
  const reading = second.store.read()
  second.store.dispose()
  await reading
  assert.deepEqual(second.texts, [])
})

test('coming back to the ticket takes the draft that became ready meanwhile, and not an older one', async () => {
  const { store, texts, server } = desk()
  server.draft = { id: 'key-9', status: 'Ready', text: 'Ready meanwhile', error: '', seconds: 0 }
  await store.read()
  assert.deepEqual(texts, [], 'nobody waits for it here')
  store.writing.value = 'key-9'
  await store.read()
  assert.deepEqual(texts, ['Ready meanwhile'])
  store.writing.value = 'key-8'
  await store.read()
  assert.deepEqual([texts.length, store.writing.value], [1, ''])
  assert.match(store.error.value, /Nothing was sent/)
})

test('a failure, a refusal and a silent worker end in plain words', async () => {
  const failed = desk()
  await failed.store.start('')
  await failed.finish({ status: 'Failed', error: 'The AI could not write a draft now.' })
  assert.deepEqual([failed.store.writing.value, failed.store.error.value, failed.texts], ['', 'The AI could not write a draft now.', []])

  const refused = desk()
  refused.server.fail.start = 'No AI is set up for this chat'
  await refused.store.start('')
  assert.deepEqual([refused.store.writing.value, refused.store.error.value], ['', 'No AI is set up for this chat'])

  const silent = desk()
  await silent.store.start('')
  assert.equal(silent.timers[0].wait, 95000)
  silent.timers[0].run()
  assert.deepEqual([silent.store.writing.value, silent.calls.at(-1)[0]], ['', 'cancel'])
  assert.match(silent.store.error.value, /too long/)
  assert.equal(silent.asked('read'), 0, 'it never polls')
})
