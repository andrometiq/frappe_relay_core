// Clicks through the built ticket screens against the made-up desk, at four widths:
// node ticketScreens.mjs <built site folder> <playwright module> [width,width] [part of a check's name]
import assert from 'node:assert/strict'
import { ticketDesk, openTicketDesk } from './ticketFixture.mjs'
const [dist, playwright = 'playwright', widths = '1440,1180,800,390', only = ''] = process.argv.slice(2)
const { chromium } = await import(playwright)
const browser = await chromium.launch({ executablePath: '/usr/bin/google-chrome', headless: true, args: ['--no-sandbox'] })
const TICKET = '#/tickets?ticket='

async function open(width, { hash = '#/tickets', live = false, ...options } = {}) {
  const phone = width <= 820
  const context = await browser.newContext({ viewport: { width, height: phone ? 844 : 900 }, ...(phone ? { isMobile: true, hasTouch: true } : {}) })
  const page = await context.newPage(), desk = ticketDesk(options), errors = []
  page.setDefaultTimeout(8000)
  page.on('pageerror', error => errors.push(error.message))
  const { unknown } = await openTicketDesk(page, { dist, desk, hash, live })
  const calls = method => desk.calls.filter(call => call.method === method)
  const sent = async (method, count = 1) => {
    for (let i = 0; i < 100 && calls(method).length < count; i++) await page.waitForTimeout(50)
    assert.ok(calls(method).length >= count, method + ' was called')
    return calls(method).at(-1).values
  }
  const button = (name, exact = true) => page.getByRole('button', { name, exact })
  const title = text => page.getByRole('heading', { level: 2, name: text }).waitFor()
  const row = text => page.locator('.ticket-row').filter({ hasText: text })
  const fits = async where => assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'No sideways scrolling ' + where)
  // The close button that shows: "Resolve" at the top, and on a wide screen also "Close ticket" at the bottom.
  const close = button(phone ? 'Resolve' : 'Close ticket')
  return { page, desk, calls, sent, button, title, row, fits, phone, close, async done() {
    await fits('at the end')
    assert.deepEqual([errors, unknown.filter(method => method.startsWith('ticket'))], [[], []])
    await context.close()
  } }
}

const checks = {
  async 'the list shows all tickets, a tab narrows it and a row opens its ticket'(width) {
    const { page, title, button, row, fits, phone, calls, done } = await open(width)
    await row('Two cartons').waitFor()
    assert.equal(await page.locator('.ticket-row').count(), 11)
    const tabs = page.getByRole('tablist', { name: 'Ticket queue filters' })
    await tabs.getByRole('tab', { name: 'Open 9' }).waitFor()
    assert.deepEqual((await tabs.getByRole('tab').allInnerTexts()).map(text => text.replace(/\s*(\d+)$/, ' $1')), ['All 11', 'Open 9', 'Mine 4', 'Mentions 1', 'Unassigned 3', 'Resolved 2'])
    await tabs.getByRole('tab', { name: /Resolved/ }).click()
    await row('Two cartons').waitFor({ state: 'detached' })
    await row('New shop address').waitFor()
    assert.equal(await page.locator('.ticket-row').count(), 2)
    await tabs.getByRole('tab', { name: /^All/ }).click()
    await row('Two cartons').click()
    await title('Two cartons missing from invoice 1182')
    await fits('on the ticket')
    assert.equal(await page.locator('.tickets-list-col').isVisible(), !phone, 'The list stays beside the ticket, except on a phone')
    if (phone) {
      await button('Back to ticket queue').click()
      await row('Two cartons').waitFor()
    }
    assert.equal(calls('tickets.read').length, 1)
    await done()
  },
  async 'search, status and business type narrow the list'(width) {
    const { page, button, row, phone, sent, done } = await open(width)
    await row('Two cartons').waitFor()
    if (phone) await button('Filter tickets').click()
    const area = phone ? page.getByRole('dialog', { name: 'Filter tickets' }) : page
    await area.getByRole('searchbox').first().fill('cartons')
    await row('Yarn delivery').waitFor({ state: 'detached' })
    await area.getByRole('searchbox').first().fill('')
    await area.getByLabel(phone ? 'Status' : 'Filter by status', { exact: true }).selectOption('In progress')
    await row('Two cartons').waitFor({ state: 'detached' })
    await area.getByLabel('Business type', { exact: true }).selectOption('Customer')
    await area.getByLabel(phone ? 'state' : 'Filter by state').selectOption('Gujarat')
    await row('Change the size set').waitFor({ state: 'detached' })
    await row('Return pickup').waitFor()
    assert.equal((await sent('tickets.directory')).group, 'Gujarat')
    await done()
  },
  async 'an answer goes out from the dialog and shows in the ticket'(width) {
    const { page, sent, calls, button, done } = await open(width, { hash: TICKET + 'TKT-01042' })
    await button('Reply via WhatsApp').click()
    const dialog = page.getByRole('dialog', { name: 'Reply via WhatsApp' })
    await dialog.getByText('The reply window is open').waitFor()
    await dialog.getByText('Thank you. Here is the LR copy').waitFor()
    const send = dialog.getByRole('button', { name: 'Reply via WhatsApp' })
    assert.ok(await send.isDisabled(), 'An empty answer does not go out')
    await dialog.getByLabel('Response', { exact: true }).fill('The last two cartons leave today')
    await send.click()
    const values = await sent('ticket_responses.send')
    assert.deepEqual([values.name, values.kind, values.data], ['TKT-01042', 'text', { text: 'The last two cartons leave today' }])
    assert.match(values.request_key, /^[\w-]{16,}$/)
    await dialog.waitFor({ state: 'detached' })
    await page.getByRole('region', { name: 'Conversation evidence' }).getByText('The last two cartons leave today').waitFor()
    await page.getByRole('region', { name: 'Comments' }).getByText(/Responded via text/).last().waitFor()
    assert.equal(calls('ticket_responses.send').length, 1)
    await done()
  },
  async 'a closed WhatsApp window sends an approved template'(width) {
    const { page, sent, button, done } = await open(width, { hash: TICKET + 'TKT-01042', windowOpen: false })
    await button('Reply via WhatsApp').click()
    const dialog = page.getByRole('dialog', { name: 'Reply via WhatsApp' })
    await dialog.getByText('You can only send an approved template').waitFor()
    assert.equal(await dialog.getByLabel('Response', { exact: true }).count(), 0)
    await dialog.getByRole('combobox').first().click()
    await page.getByRole('option', { name: /order_update/ }).click()
    const fields = dialog.locator('input:visible')
    for (let index = await fields.count() - 1, value = 2; value; index--, value--) await fields.nth(index).fill('Value ' + value)
    await dialog.getByRole('button', { name: 'Reply via WhatsApp' }).click()
    const values = await sent('ticket_responses.send')
    assert.deepEqual([values.kind, values.data.name], ['template', 'order_update'])
    await done()
  },
  async 'every channel speaks for itself, and one that takes no answer now says so'(width) {
    const email = await open(width, { hash: TICKET + 'TKT-01042', provider: 'Email' })
    await email.button('Reply via Email').click()
    await email.page.getByRole('dialog').getByText('Replies on Email · Sales desk').waitFor()
    await email.page.getByRole('dialog').getByLabel('Response', { exact: true }).fill('It ships today.')
    await email.page.getByRole('dialog').getByRole('button', { name: 'Reply via Email' }).click()
    assert.equal((await email.sent('ticket_responses.send')).data.text, 'It ships today.')
    await email.done()
    const instagram = await open(width, { hash: TICKET + 'TKT-01042', provider: 'Instagram', windowOpen: false })
    await instagram.button('Reply to customer').click()
    const dialog = instagram.page.getByRole('dialog', { name: 'Reply to customer' })
    await dialog.getByText('The 24-hour reply window is closed. You can reply when the customer writes again.').waitFor()
    assert.equal(await dialog.getByText(/WhatsApp|template/).count(), 0)
    assert.equal(await dialog.locator('textarea').count(), 0)
    assert.ok(await dialog.getByRole('button', { name: 'Send response' }).isDisabled())
    await instagram.done()
  },
  async 'a comment tags a colleague and links the tickets it names'(width) {
    const { page, sent, calls, button, phone, done } = await open(width, { hash: TICKET + 'TKT-01042' })
    const comments = page.getByRole('region', { name: 'Comments' })
    const link = comments.getByRole('link', { name: /TKT-01035/ })
    await link.waitFor()
    assert.equal(await comments.getByRole('link', { name: /TKT-99999/ }).count(), 0, 'An unknown number is no link')
    assert.equal(await link.getAttribute('target'), phone ? null : '_blank')
    await comments.getByRole('textbox', { name: 'Ticket comment' }).fill('Please look.')
    await comments.getByLabel('Notify in this comment').first().fill('bala')
    await page.getByRole('option', { name: /Bala/ }).first().click()
    await button('Add comment').click()
    const values = await sent('ticket_tags.add_comment')
    assert.match(values.body, /^Please look\. @Bala Kumaran/)
    assert.deepEqual([values.mentions].flat(), ['bala@example.invalid'])
    await comments.getByText(/Please look\./).waitFor()
    assert.equal(calls('ticket_responses.send').length, 0, 'A comment never goes to the customer')
    await done()
  },
  async 'the owner changes, leaves, and the status changes'(width) {
    const { page, sent, button, done } = await open(width, { hash: TICKET + 'TKT-01042' })
    await button('Remove assignee').click()
    assert.deepEqual(await sent('tickets.assign'), { name: 'TKT-01042', user: '' })
    await button('Remove assignee').waitFor({ state: 'detached' })
    const owner = page.locator('.ticket-assignee-edit input')
    await owner.fill('chi')
    await page.getByRole('option', { name: /Chitra/ }).click()
    assert.equal((await sent('tickets.assign', 2)).user, 'chitra@example.invalid')
    await button('Remove assignee').waitFor()
    await page.getByRole('combobox', { name: 'Status', exact: true }).click()
    await page.locator('li[role=option]', { hasText: 'In progress' }).click()
    assert.deepEqual(await sent('tickets.update_status'), { name: 'TKT-01042', status: 'In progress' })
    await done()
  },
  async 'a person takes over from the AI and gives the chat back'(width) {
    const { page, sent, button, done } = await open(width, { hash: TICKET + 'TKT-01041' })
    await page.getByText('AI active').waitFor()
    await button('Take over').click()
    assert.deepEqual(await sent('tickets.claim'), { name: 'TKT-01041' })
    await page.getByText('Staff took over').waitFor()
    await button('Resume AI').click()
    await sent('tickets.resume_ai')
    await page.getByText('AI active').waitFor()
    await done()
  },
  async 'a ticket is closed with a button that shows, and opens again'(width) {
    const { page, sent, button, close, row, phone, done } = await open(width)
    await row('Payment of 48,200').click()
    await button('Resolve').waitFor()
    assert.ok(await close.isVisible())
    await close.click()
    assert.deepEqual(await sent('tickets.close_and_release'), { name: 'TKT-01035' })
    await button('Reopen').click()
    assert.deepEqual(await sent('tickets.update_status'), { name: 'TKT-01035', status: 'Open' })
    await button('Resolve').waitFor()
    if (!phone) await button('Close ticket').waitFor()
    await done()
  },
  async 'read only shows the ticket, takes a comment and changes nothing else'(width) {
    const { page, button, sent, phone, done } = await open(width, { hash: TICKET + 'TKT-01042', canEdit: false, canAssign: false, canManage: false })
    await page.getByRole('region', { name: 'Conversation evidence' }).waitFor()
    for (const name of ['Resolve', 'Close ticket', 'Reopen', 'Reply via WhatsApp', 'Reply to customer', 'Reply with AI', 'Remove assignee', 'Ticket settings']) assert.equal(await button(name).count(), 0, name)
    assert.equal(await page.getByRole('combobox', { name: 'Status', exact: true }).count(), 0)
    await page.getByRole('textbox', { name: 'Ticket comment' }).fill('Seen.')
    await button('Add comment').click()
    assert.equal((await sent('ticket_tags.add_comment')).body, 'Seen.')
    if (!phone) assert.equal(await page.getByText('Notify in this comment').count(), 0)
    await done()
  },
  async 'the two open tickets of one chat stay apart'(width) {
    const { page, title, sent, close, desk, done } = await open(width, { hash: TICKET + 'TKT-01036' })
    await title('Need the GST invoice copy again')
    await close.click()
    assert.equal((await sent('tickets.close_and_release')).name, 'TKT-01036')
    await page.evaluate(hash => { location.hash = hash }, TICKET + 'TKT-01035')
    await title('Payment of 48,200 made, please confirm')
    await page.getByRole('button', { name: 'Resolve' }).waitFor()
    assert.equal(desk.tickets.find(row => row.name === 'TKT-01035').ticket_status, 'Open')
    await done()
  },
  async 'the summary names what is needed, and the links of a ticket open'(width) {
    const { page, done } = await open(width, { hash: TICKET + 'TKT-01042' })
    const summary = page.getByRole('region', { name: 'Summary' })
    await summary.getByText('The customer received 6 of 8 cartons').waitFor()
    await summary.getByText('Find the 2 missing cartons and tell Meena before Saturday.').waitFor()
    await page.getByRole('link', { name: /Review Delivery Note/ }).waitFor()
    assert.match(await page.getByRole('link', { name: 'Open chat' }).getAttribute('href'), /^#\/messages\?message=RELAY-MSG-/)
    await page.getByRole('tab', { name: /Linked Records/ }).click()
    await page.getByRole('region', { name: 'Linked records' }).getByRole('link', { name: /Main Road Shop/ }).waitFor()
    await page.evaluate(hash => { location.hash = hash }, TICKET + 'TKT-01041')
    await summary.getByText('பார்சல் எங்கே இருக்கிறது').waitFor()
    await done()
  },
  async 'Reply with AI carries the ticket'(width) {
    const { page, sent, button, done } = await open(width, { hash: TICKET + 'TKT-01042' })
    await button('Reply with AI').click()
    const dialog = page.getByRole('dialog', { name: 'Reply with AI' })
    await dialog.getByText("also shows in this ticket's comments").waitFor()
    await dialog.getByLabel('Instruction').fill('Tell them it leaves today')
    await dialog.locator('button[type=submit]').or(dialog.getByRole('button', { name: /Send/ })).first().click()
    assert.equal((await sent('ai_reply.request')).ticket, 'TKT-01042')
    await page.getByText(/Asked the AI to reply/).waitFor()
    await done()
  },
  async 'a new ticket opens'(width) {
    const { page, title, button, phone, sent, done } = await open(width)
    await button(phone ? 'New' : 'New Ticket').first().click()
    const dialog = page.getByRole('dialog', { name: 'New ticket' })
    await dialog.getByLabel(/^Subject/).fill('Call the shop')
    await page.waitForFunction(() => document.querySelector('[role=dialog] button:focus'), null, { timeout: 1500 }).catch(() => {})  // The dialog takes the focus once it is open.
    const pickers = dialog.locator('.new-ticket-field').filter({ hasText: 'Business record' })
    await pickers.locator('select').selectOption('Customer')
    await pickers.locator('input').click()
    await pickers.locator('input').pressSequentially('Lotus')
    await page.getByRole('option', { name: /Lotus Trade House/ }).click()
    await dialog.getByRole('button', { name: 'Create ticket' }).click()
    assert.equal((await sent('tickets.create')).subject, 'Call the shop')
    await title('Call the shop')
    await done()
  },
  async 'settings of statuses, types and tags open from the list'(width) {
    const { page, sent, button, done } = await open(width)
    await button('Ticket settings').click()
    const rules = page.getByRole('region', { name: 'Rules' })
    await rules.locator('select').first().selectOption('7')
    assert.equal((await sent('ticket_settings.save_reopen_days')).days, '7')
    await page.getByRole('textbox', { name: 'New tag name' }).fill('Export')
    await button('Add tag').click()
    assert.equal((await sent('ticket_settings.save')).label, 'Export')
    await button('Back to queue').click()
    await page.locator('.ticket-row').first().waitFor()
    await done()
  },
  async 'the dashboard opens a ticket beside it, and links of other screens keep their filters'(width) {
    const { page, title, sent, row, done } = await open(width)
    await page.getByRole('tab', { name: 'Dashboard' }).click()
    await page.waitForURL(/view=dashboard/)
    await page.locator('.ticket-panel--recent').getByText('Two cartons missing').click()
    await title('Two cartons missing from invoice 1182')
    await page.evaluate(() => { location.hash = '#/tickets?state=Open&reply=needed&ticket_type=%5B%22Delivery%22%2C%22Payment%22%5D&tags=%5B%22Transport%22%5D' })
    await page.getByText('Open tickets · Waiting for our answer · Type: Delivery, Payment · Tags: Transport').waitFor()
    await row('Two cartons').waitFor()
    assert.equal(await page.locator('.ticket-row').count(), 2)
    assert.equal((await sent('tickets.directory')).reply, 'needed')
    await page.getByRole('button', { name: 'Clear', exact: true }).click()
    await row('Yarn delivery').waitFor()
    await done()
  },
  async 'a live change shows in the open ticket and keeps a half comment'(width) {
    const { page, desk, done } = await open(width, { live: true, hash: TICKET + 'TKT-01042' })
    const box = page.getByRole('textbox', { name: 'Ticket comment' })
    await box.fill('Half a comment')
    desk.tickets[0].messages.push({ ...desk.tickets[0].messages[0], message: 'RELAY-MSG-LATE', content: 'One more thing' })
    desk.live({ doctype: 'Relay Ticket', name: 'TKT-01042', kind: 'tickets' })
    await page.getByRole('region', { name: 'Conversation evidence' }).getByText('One more thing').waitFor()
    assert.equal(await box.inputValue(), 'Half a comment')
    await done()
  },
  async 'a refused change says why, and a failed list does too'(width) {
    const { page, desk, close, row, done } = await open(width, { hash: TICKET + 'TKT-01042' })
    await close.waitFor()
    desk.fail('tickets.close_and_release', 'Somebody changed this ticket. Try again.')
    await close.click()
    await page.getByText('Somebody changed this ticket. Try again.').waitFor()
    await close.waitFor()
    desk.fail('tickets.directory')
    await page.evaluate(() => { location.hash = '#/tickets?state=Closed' })
    await page.getByText('The server did not answer').first().waitFor()
    desk.fail(null)
    await page.evaluate(() => { location.hash = '#/tickets' })
    await row('Two cartons').waitFor()
    await done()
  },
  async 'notes in the chat link their tickets, and # works there without reaching the customer'(width) {
    const { page, calls, sent, done } = await open(width, { hash: '#/messages?contact=RELAY-CON-0000000001' })
    const note = page.locator('article.note-bubble')
    await note.getByRole('link', { name: /TKT-01035.*Payment/ }).waitFor()
    assert.match(await note.getByRole('link', { name: /TKT-01041/ }).getAttribute('href'), /#\/tickets\?ticket=TKT-01041$/)
    assert.equal(await note.getByRole('link').count(), 2, 'The unknown number is no link')
    assert.ok(await note.getByText('<b>Call first</b>').count(), 'The text of a note is never markup')
    assert.equal(calls('ticket_refs.resolve').length, 1)
    await page.getByRole('button', { name: 'Internal note', exact: true }).first().click()
    const box = page.getByRole('combobox', { name: 'Internal note' })
    await box.pressSequentially('Ask about #gst')
    await page.getByRole('option', { name: /TKT-01036/ }).waitFor()
    assert.equal(calls('ticket_refs.search').at(-1).values.contact, 'RELAY-CON-0000000001')
    await box.press('Enter')
    assert.equal(await box.inputValue(), 'Ask about TKT-01036 ')
    assert.equal(calls('collaboration.add').length, 0)
    await box.press('Enter')
    assert.equal((await sent('collaboration.add')).body.trim(), 'Ask about TKT-01036')
    await page.getByRole('link', { name: /TKT-01036.*GST/ }).first().waitFor()
    assert.equal(calls('messaging.send').length, 0)
    await done()
  },
}
let failed = 0
const queue = widths.split(',').flatMap(width => Object.entries(checks).filter(([name]) => name.includes(only)).map(([name, run]) => ({ name: width + ' px: ' + name, run: () => run(Number(width)) })))
const total = queue.length
await Promise.all([1, 2, 3, 4].map(async () => {
  for (let next; (next = queue.shift());) {
    try { await next.run(); console.log('PASS', next.name) }
    catch (error) { failed++; console.log('FAIL', next.name, '\n ', String(error.stack).split('\n').filter(line => !line.includes('node:internal')).slice(0, 12).join('\n  ')) }
  }
}))
await browser.close()
console.log(`${total - failed} of ${total} passed`)
process.exit(failed ? 1 : 0)
