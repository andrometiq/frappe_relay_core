// Clicks through the built ticket screens against the made-up desk: node ticketScreens.mjs <built site folder> <playwright module>
import assert from 'node:assert/strict'
import { ticketDesk, openTicketDesk } from './ticketFixture.mjs'
const [dist, playwright = 'playwright'] = process.argv.slice(2)
const { chromium } = await import(playwright)
const browser = await chromium.launch({ executablePath: '/usr/bin/google-chrome', headless: true, args: ['--no-sandbox'] })
const OPEN = '#/tickets?state=Open&ticket='

async function open({ phone = false, hash, ...options }) {
  const context = await browser.newContext({ viewport: phone ? { width: 390, height: 844 } : { width: 1440, height: 900 }, ...(phone ? { isMobile: true, hasTouch: true } : {}) })
  const page = await context.newPage(), desk = ticketDesk(options), errors = []
  page.setDefaultTimeout(8000)
  page.on('pageerror', error => errors.push(error.message))
  await openTicketDesk(page, { dist, desk, hash })
  const calls = method => desk.calls.filter(call => call.method === method)
  const sent = async (method, count = 1) => { for (let i = 0; i < 60 && calls(method).length < count; i++) await page.waitForTimeout(50); return calls(method).at(-1)?.values }
  return { page, desk, calls, sent, async done() {
    assert.deepEqual(errors, [])
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'The page does not scroll sideways')
    await context.close()
  } }
}

const checks = {
  async 'a reply goes out with Enter and shows once'() {
    const { page, sent, calls, done } = await open({ hash: OPEN + 'TKT-01042' })
    const box = page.getByRole('textbox', { name: 'Reply' })
    await box.fill('The last two cartons leave today #1')
    assert.equal(await page.getByRole('listbox').count(), 0, 'The reply box offers no tickets')
    await box.press('Shift+Enter'); await box.press('Enter')
    const values = await sent('ticket_responses.send')
    assert.deepEqual([values.name, values.kind, values.data.text.trim()], ['TKT-01042', 'text', 'The last two cartons leave today #1'])
    const thread = page.getByRole('region', { name: 'Conversation' })
    await thread.getByText('The last two cartons leave today').first().waitFor()
    assert.equal(await thread.getByText('The last two cartons leave today').count(), 1)
    assert.equal(calls('ticket_responses.send').length, 1)
    assert.equal(await box.inputValue(), '')
    await done()
  },
  async 'a note names a ticket with # and a colleague with @, and links open in a new tab'() {
    const { page, sent, calls, done } = await open({ hash: OPEN + 'TKT-01042' })
    const chip = page.getByRole('link', { name: /TKT-01035/ })
    await chip.waitFor()
    assert.equal(calls('ticket_refs.resolve').length, 1, 'One lookup for the whole screen')
    assert.equal(await page.getByRole('link', { name: /TKT-99999/ }).count(), 0)
    assert.ok(await page.getByText('TKT-99999').count(), 'An unknown number stays plain text')
    const [tab] = await Promise.all([page.context().waitForEvent('page'), chip.click()])
    assert.match(tab.url(), /#\/tickets\?ticket=TKT-01035$/)
    await tab.close()
    await page.getByRole('button', { name: 'Internal note', exact: true }).click()
    const box = page.getByRole('combobox', { name: 'Internal note' })
    await box.pressSequentially('Same as #gst')
    await page.getByRole('option', { name: /TKT-01036/ }).waitFor()
    await box.press('Enter')
    assert.equal(await box.inputValue(), 'Same as TKT-01036 ')
    assert.equal(calls('ticket_tags.add_comment').length, 0, 'Enter picked and did not save')
    await box.pressSequentially('@bala')
    await page.getByRole('option', { name: /Bala/ }).waitFor()
    await box.press('Tab')
    await box.press('Enter')
    const values = await sent('ticket_tags.add_comment')
    assert.equal(values.body.trim(), 'Same as TKT-01036 @Bala Kumaran')
    assert.deepEqual([values.mentions].flat(), ['bala@example.invalid'])
    await page.getByRole('link', { name: /TKT-01036.*GST/ }).waitFor()
    assert.equal(calls('ticket_responses.send').length, 0, 'A note never goes to the customer')
    await done()
  },
  async 'Escape closes the # list and keeps the ticket'() {
    const { page, done } = await open({ hash: OPEN + 'TKT-01042' })
    await page.getByRole('button', { name: 'Internal note', exact: true }).click()
    const box = page.getByRole('combobox', { name: 'Internal note' })
    await box.pressSequentially('#c')
    await page.getByRole('listbox', { name: 'Tickets' }).waitFor()
    await box.press('Escape')
    assert.equal(await page.getByRole('listbox').count(), 0)
    assert.equal(await box.inputValue(), '#c')
    await done()
  },
  async 'status, closing, the next ticket and opening again'() {
    const { page, sent, done } = await open({ hash: OPEN + 'TKT-01042' })
    await page.getByRole('button', { name: 'Status: Open' }).click()
    await page.getByRole('menuitem', { name: 'In progress' }).click()
    assert.equal((await sent('tickets.update_status')).status, 'In progress')
    await page.getByText('Asha Verma changed the status to In progress').waitFor()
    await page.getByRole('button', { name: 'Close ticket' }).click()
    await sent('tickets.close_and_release')
    await page.getByText('This ticket is closed.').waitFor()
    await page.getByRole('button', { name: 'Reopen' }).click()
    assert.equal((await sent('tickets.update_status', 2)).status, 'Open')
    await page.getByRole('button', { name: 'Close ticket' }).click()
    await page.getByRole('button', { name: 'Next ticket' }).click()
    await page.waitForURL(/ticket=TKT-01041/)
    await done()
  },
  async 'a manager assigns and staff take a ticket without an owner'() {
    const manager = await open({ hash: OPEN + 'TKT-01042' })
    await manager.page.getByRole('button', { name: 'Assigned to: Asha Verma' }).click()
    await manager.page.getByRole('combobox', { name: 'Assign to' }).pressSequentially('chi')
    await manager.page.getByRole('option', { name: /Chitra/ }).click()
    assert.equal((await manager.sent('tickets.assign')).user, 'chitra@example.invalid')
    await manager.done()
    const staff = await open({ hash: OPEN + 'TKT-01041', canAssign: false, canManage: false })
    await staff.page.getByRole('button', { name: 'Assign to me' }).click()
    assert.deepEqual(await staff.sent('tickets.take'), { name: 'TKT-01041' })
    await staff.page.getByText('Asha Verma took this ticket').waitFor()
    assert.equal(await staff.page.getByRole('button', { name: 'Assign to me' }).count(), 0)
    await staff.done()
  },
  async 'the second person who takes a ticket reads who has it'() {
    const { page, desk, done } = await open({ hash: OPEN + 'TKT-01041', canAssign: false, canManage: false })
    await page.getByRole('button', { name: 'Assign to me' }).waitFor()
    desk.tickets.find(row => row.name === 'TKT-01041').assigned_to = 'bala@example.invalid'
    await page.getByRole('button', { name: 'Assign to me' }).click()
    await page.getByText('Bala Kumaran already has this ticket').waitFor()
    await page.locator('.ticket-assignee').getByText('Bala Kumaran').waitFor()
    await done()
  },
  async 'Needs reply lists the longest waiting first and the arrow keys walk the list'() {
    const { page, done } = await open({ hash: '#/tickets' })
    await page.getByRole('button', { name: /Needs reply/ }).click()
    await page.waitForURL(/reply=needed/)
    const rows = page.locator('.ticket-row')
    await page.waitForFunction(() => document.querySelector('.ticket-row strong')?.textContent.includes('Return pickup'))
    assert.match(await rows.first().innerText(), /Waiting 2d/)
    await rows.first().focus()
    await page.keyboard.press('ArrowDown'); await page.keyboard.press('Enter')
    await page.waitForURL(/ticket=TKT-01037/)
    await done()
  },
  async 'every channel speaks for itself'() {
    const email = await open({ hash: OPEN + 'TKT-01042', provider: 'Email' })
    const box = email.page.getByRole('textbox', { name: 'Reply' })
    await box.fill('Dear Meena,'); await box.press('Enter'); await box.pressSequentially('it ships today.')
    assert.equal(email.calls('ticket_responses.send').length, 0, 'Enter is a new line in an email')
    await box.press('Control+Enter')
    assert.equal((await email.sent('ticket_responses.send')).data.text, 'Dear Meena,\nit ships today.')
    assert.equal(await email.page.getByRole('button', { name: 'Template', exact: true }).count(), 0)
    await email.done()
    const instagram = await open({ hash: OPEN + 'TKT-01042', provider: 'Instagram', windowOpen: false })
    await instagram.page.getByText('You can reply when the customer writes again.').waitFor()
    assert.equal(await instagram.page.getByText('WhatsApp').count(), 0)
    assert.equal(await instagram.page.getByRole('button', { name: 'Choose template' }).count(), 0)
    await instagram.done()
  },
  async 'a closed WhatsApp window sends an approved template'() {
    const { page, sent, done } = await open({ hash: OPEN + 'TKT-01042', windowOpen: false })
    await page.getByRole('button', { name: 'Choose template' }).click()
    await page.getByText('order_update').first().waitFor({ state: 'attached' })
    const picker = page.locator('.ticket-composer__template')
    await picker.getByLabel('Template preview').waitFor()
    await picker.getByRole('combobox').first().click()
    await page.getByRole('option', { name: /order_update/ }).click()
    const fields = picker.locator('input:visible')
    for (let index = await fields.count() - 1, value = 2; value; index--, value--) await fields.nth(index).fill('Value ' + value)
    await page.getByRole('button', { name: 'Send' }).click()
    const values = await sent('ticket_responses.send')
    assert.deepEqual([values.kind, values.data.name], ['template', 'order_update'])
    await done()
  },
  async 'Reply with AI opens its dialog, and the rules are saved'() {
    const ai = await open({ hash: OPEN + 'TKT-01042' })
    await ai.page.getByRole('button', { name: 'Reply with AI' }).click()
    await ai.page.getByRole('dialog').waitFor()
    await ai.done()
    const { page, sent, done } = await open({ hash: '#/tickets?view=settings' })
    const rules = page.getByRole('region', { name: 'Rules' })
    await rules.locator('select').first().selectOption('7')
    assert.equal((await sent('ticket_settings.save_reopen_days')).days, '7')
    await rules.locator('select').first().selectOption('0')
    await rules.getByText('Off: a closed ticket stays closed').waitFor()
    await rules.locator('select').last().selectOption('0')
    assert.equal((await sent('ticket_settings.save_agents_take')).allowed, '0')
    await done()
  },
  async 'notes in the chat link their tickets, and # works there without reaching the customer'() {
    const { page, calls, sent, done } = await open({ hash: '#/messages?contact=RELAY-CON-0000000001' })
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
  async 'a phone shows the ticket as a page, and a failed list can be read again'() {
    const phone = await open({ hash: '#/tickets?state=Open', phone: true })
    await phone.page.locator('.ticket-row').first().click()
    await phone.page.getByRole('dialog', { name: /Ticket TKT-01042/ }).waitFor()
    assert.equal(await phone.page.getByRole('link', { name: /TKT-01035/ }).getAttribute('target'), null, 'The app opens a ticket inside itself')
    await phone.page.getByRole('button', { name: 'Back to tickets' }).click()
    await phone.page.locator('.ticket-view').waitFor({ state: 'detached' })
    await phone.done()
    const failed = await open({ hash: '#/tickets' })
    await failed.page.locator('.ticket-row').first().waitFor()
    failed.desk.fail('tickets.directory')
    await failed.page.getByRole('button', { name: /^Unassigned/ }).click()
    await failed.page.getByText('The server did not answer').first().waitFor()
    failed.desk.fail(null)
    await failed.page.getByRole('button', { name: 'Try again' }).click()
    await failed.page.locator('.ticket-row').first().waitFor()
    await failed.done()
  },
}
let failed = 0
const queue = Object.entries(checks)
await Promise.all([1, 2, 3].map(async () => {
  for (let next; (next = queue.shift());) {
    try { await next[1](); console.log('PASS', next[0]) }
    catch (error) { failed++; console.log('FAIL', next[0], '\n ', String(error.message).split('\n').slice(0, 8).join('\n  ')) }
  }
}))
await browser.close()
console.log(`${Object.keys(checks).length - failed} of ${Object.keys(checks).length} passed`)
process.exit(failed ? 1 : 0)
