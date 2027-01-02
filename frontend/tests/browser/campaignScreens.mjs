// Clicks through the built campaign and flow screens against made-up customers, at four widths, light and dark:
// node campaignScreens.mjs <built site folder> <playwright module> [width,width] [part of a check's name] [folder for pictures]
import assert from 'node:assert/strict'
import { campaignDesk, DRAFT, SENT } from './campaignFixture.mjs'
import { openTicketDesk } from './ticketFixture.mjs'
const [dist, playwright = 'playwright', widths = '1440,1180,800,390', only = '', shots = ''] = process.argv.slice(2)
const { chromium } = await import(playwright)
const browser = await chromium.launch({ executablePath: '/usr/bin/google-chrome', headless: true, args: ['--no-sandbox'] })
const LIST = '#/whatsapp?tab=campaigns', of = name => `${LIST}&campaign=${encodeURIComponent(name)}`

async function open(width, { hash = LIST, live = false, theme = 'light', delays, ...options } = {}) {
  const phone = width <= 768
  const context = await browser.newContext({ viewport: { width, height: phone ? 844 : 900 }, ...(phone ? { isMobile: true, hasTouch: true } : {}) })
  const page = await context.newPage(), desk = campaignDesk(options), errors = []
  page.setDefaultTimeout(8000)
  page.on('pageerror', error => errors.push(error.message))
  page.on('console', message => { if (message.type() === 'error' && !/Failed to load resource|WebSocket|ERR_/.test(message.text())) errors.push(message.text()) })
  await openTicketDesk(page, { dist, desk, hash, live, theme, delays })
  const calls = method => desk.calls.filter(call => call.method === method)
  const sent = async (method, count = 1) => {
    for (let i = 0; i < 100 && calls(method).length < count; i++) await page.waitForTimeout(50)
    assert.ok(calls(method).length >= count, method + ' was called')
    return calls(method).at(-1).values
  }
  const button = (name, exact = true) => page.getByRole('button', { name, exact }).first()
  // A menu closes when the page scrolls, so the row is in place before the tap.
  const menu = async name => { await button(name).scrollIntoViewIfNeeded(); await page.waitForTimeout(250); await button(name).click() }
  const see = text => page.getByText(text).first().waitFor()
  const fits = async where => {
    const wide = await page.evaluate(() => [...(document.documentElement.scrollWidth > innerWidth ? [{ tagName: 'page', className: '' }] : []), ...[...document.querySelectorAll('.campaigns *, .flows *, [role=dialog] *')].filter(item => { const box = item.getBoundingClientRect(); return box.width && !item.closest('.sr-only') && (box.right > innerWidth + 1 || box.left < -1) && !item.closest('.work-page__drawer[inert]') })].map(item => item.tagName + '.' + item.className))
    assert.deepEqual(wide, [], 'No sideways scrolling ' + where)
  }
  const shot = async name => { if (shots) { await page.waitForTimeout(400); const height = await page.evaluate(() => Math.max(0, ...[...document.querySelectorAll('*')].map(item => item.scrollHeight - item.clientHeight > 1 && ['auto', 'scroll'].includes(getComputedStyle(item).overflowY) ? item.scrollHeight - item.clientHeight : 0))); await page.setViewportSize({ width, height: (phone ? 844 : 900) + height }); await page.waitForTimeout(150); await page.screenshot({ path: `${shots}/${name}${phone ? '-390' : width === 1440 ? '' : '-' + width}${theme === 'dark' ? '-dark' : ''}.png` }); await page.setViewportSize({ width, height: phone ? 844 : 900 }) } }
  return { page, desk, calls, sent, button, menu, see, fits, shot, phone, async done() { await fits('at the end'); assert.deepEqual(errors, []); await context.close() } }
}
const choose = async (page, label, option) => { await page.getByLabel(label, { exact: true }).click(); await page.getByRole('option', { name: option }).first().click() }

const checks = {
  async 'the list shows what needs attention, opens a campaign and comes back'(width) {
    const { page, see, button, fits, shot, calls, done } = await open(width)
    await see('3 need attention'); await fits('in the list'); await shot('campaign-list')
    await page.getByText(SENT).click(); await see('3 customers need your attention.')
    await button('Back to Bulk campaigns').click(); await see('3 need attention')
    assert.ok(await page.evaluate(name => document.activeElement?.textContent.includes(name), SENT), 'The row has the focus again')
    await page.getByLabel(/Search/).first().fill('winter'); await page.getByText(SENT).waitFor({ state: 'detached' })
    await page.reload(); assert.ok(calls('campaigns.directory').length)
    await done()
  },
  async 'sending asks with the real number and a double tap sends once'(width) {
    const { page, button, sent, calls, desk, see, fits, shot, done } = await open(width, { hash: of(DRAFT), delays: { 'bulk_campaigns.control': 300 } })
    await see('This goes to 8 real customers on WhatsApp.'); await fits('on the draft'); await shot('campaign-new')
    await button('Send to 8 customers').click()
    const dialog = page.getByRole('dialog'); await dialog.getByText('Send to 8 customers now?').waitFor(); await shot('send-start')
    await dialog.getByRole('button', { name: 'Not yet' }).click(); assert.equal(calls('bulk_campaigns.control').length, 0)
    await button('Send to 8 customers').click(); await dialog.getByRole('button', { name: 'Send to 8 customers' }).dblclick()
    const values = await sent('bulk_campaigns.control'); await page.waitForTimeout(700)
    assert.equal(calls('bulk_campaigns.control').length, 1)
    assert.deepEqual([values.action, values.expected_recipients, values.check], ['start', 8, desk.data.sent.check])
    await see(/^Sen(t to|ding)/); await done()
  },
  async 'a campaign is planned and taken back'(width) {
    const { page, button, sent, see, done } = await open(width, { hash: of(DRAFT) })
    await button('Send later').click(); await page.getByLabel(/Day and time \(Asia\/Kolkata\)/).fill('2027-01-10T09:00'); await button('Plan it').click()
    const values = await sent('bulk_campaigns.control'); assert.deepEqual([values.action, values.scheduled_at, values.expected_recipients], ['schedule', '2027-01-10 09:00:00', 8])
    await see(/Planned on 10 January at 09:00/); await button('Do not send then').click(); await button('Send to 8 customers').waitFor(); await done()
  },
  async 'one answer opens, is changed and saved before anything can be sent'(width) {
    const { page, button, sent, see, fits, shot, done } = await open(width, { hash: of(DRAFT) })
    await page.getByRole('button', { name: /Please tell us what is not correct/ }).first().click()
    await page.getByLabel('We ask').fill('What is wrong?'); await see('Save part 2 first.'); await fits('with an open answer'); await shot('campaign-after-open')
    assert.ok(await button('Send to 8 customers').isDisabled()); assert.equal(await page.getByRole('button', { name: 'Send later' }).count(), 0)
    await button('Back to Bulk campaigns').click(); await see('Leave without saving?'); await button('Stay here').click()
    await button('Save').click()
    const values = await sent('campaign_flows.turn_on'); assert.ok(JSON.stringify(values.values.nodes).includes('What is wrong?')); assert.equal(values.flow, 'RELAY-FLOW-0000000001')
    await see('“What is wrong?”'); assert.ok(await button('Send to 8 customers').isEnabled()); await done()
  },
  async 'the server refuses the answers: the line opens and nothing can be sent'(width) {
    const { page, button, see, sent, done } = await open(width, { hash: of(DRAFT), refuse: [{ step: 'answer', part: 'reminder', message: 'Template balance_reminder has a document header, but the campaign template has none of that kind' }] })
    await page.getByRole('button', { name: /Please tell us what is not correct/ }).first().click(); await page.getByLabel('We ask').fill('What is wrong?'); await button('Save').click()
    await see('“Balance reminder” needs a PDF, but this message sends none.'); assert.ok(await button('Send to 8 customers').isDisabled())
    await button('Save').click(); const again = await sent('campaign_flows.turn_on', 2); assert.equal(again.flow, 'RELAY-FLOW-0000000001', 'The same flow, no new one'); await button('Save').waitFor({ state: 'detached' }); await done()
  },
  async 'a saved draft becomes a poll'(width) {
    const { button, see, sent, page, done } = await open(width, { hash: of(DRAFT) })
    await page.getByRole('button', { name: /^Change/ }).first().click(); await choose(page, 'What we send', 'A poll'); await button('Use this message').click()
    const values = await sent('campaign_drafts.change'); assert.equal(values.poll, 1); assert.ok(values.template_name)
    await see('A poll: the customer chooses one answer.'); await page.getByLabel('We ask').waitFor(); await see('Set up the poll question and buttons.'); await done()
  },
  async 'a message with other buttons asks what each one does, and it can be tried'(width) {
    const { page, button, sent, see, shot, fits, done } = await open(width, { hash: of(DRAFT), other: true })
    await see('2 buttons have no next step: Correct, Not correct.'); await choose(page, 'What happens after Correct', 'Same as Yes before: Confirmed')
    await see('1 button has no next step: Not correct.'); await fits('with other buttons'); await shot('extra-message-changed')
    await choose(page, 'What happens after Not correct', 'Same as No before: Not confirmed'); await see('Save part 2 first.')
    await button('Try it').click(); await see('You are the customer now. Nothing is sent to anybody.'); await page.getByRole('button', { name: 'Correct', exact: true }).click(); await sent('flows.trial.run', 2); await shot('try-it')
    await page.goBack(); await button('Save').click()
    const values = await sent('campaign_flows.turn_on'); assert.deepEqual(values.values.nodes[0].choices.map(row => row.label), ['Correct', 'Not correct']); assert.equal(values.remove_unused, 1); await done()
  },
  async 'a new campaign starts with a message'(width) {
    const { page, button, sent, see, fits, shot, done } = await open(width, { hash: of('new') })
    await see('Choose a message.'); await page.getByPlaceholder('Type to search…').click(); await page.getByRole('option', { name: /Balance statement/ }).first().click(); await fits('on the new page'); await shot('extra-first-time')
    await button('Go on').click(); const values = await sent('bulk_campaigns.create'); assert.deepEqual([values.template_name, values.language, values.usual], ['balance_statement', 'en', 1])
    await see('Choose the customers.'); assert.match(page.url(), /campaign=Balance/); await done()
  },
  async 'the report: Done with Undo, ticket, chat and send again'(width) {
    const { page, button, menu, calls, desk, sent, see, fits, shot, done } = await open(width, { hash: of(SENT) })
    await see('3 customers need your attention.'); await fits('in the report'); await shot('campaign-report')
    assert.match(await page.getByRole('link', { name: 'Open chat' }).first().getAttribute('href'), /^#\/messages\?contact=RELAY-CON/)
    await menu('More for Chitra Textiles'); await shot('extra-report-menu'); await page.getByRole('menuitem', { name: 'Make a ticket' }).click(); await see('TKT-01051'); assert.equal((await sent('campaign_attention.make_ticket')).row, 4)
    await menu('More for Chitra Textiles'); await page.getByRole('menuitem', { name: 'Done' }).click(); await see(/done by Asha Verma/); await see('2 customers need your attention.')
    await button('Undo').click(); await see('3 customers need your attention.'); assert.equal(calls('campaign_attention.done').length, 2)
    desk.undelivered(); await page.reload(); await see('The message did not arrive'); await button('Send again').click(); await see('Send again to Farah Shop?'); assert.equal(calls('campaign_again.send').length, 0)
    await page.getByRole('dialog').getByRole('button', { name: 'Send again' }).dblclick(); const values = await sent('campaign_again.send'); await page.waitForTimeout(300); assert.equal(calls('campaign_again.send').length, 1); assert.deepEqual([values.row, values.expected], [7, 1])
    await page.getByRole('button', { name: /2 Not confirmed/ }).click(); await see('Not confirmed'); assert.equal((await sent('campaign_flow_report.report')).outcome, 'Not confirmed'); await done()
  },
  async 'the report shows what people wrote and an answer that was changed'(width) {
    const { page, desk, button, see, fits, shot, done } = await open(width, { hash: of(SENT) })
    desk.wrote(); await page.reload(); await see('5 customers need your attention.')
    await see('Yes, then wrote “The amount differs”'); await see('Wrote “From April”'); await see('No, then wrote “I pressed the wrong button”')
    await button('Chitra Textiles').click(); await see('Changed the answer'); await see(/Yes to No/); await button('Farah Shop').click(); await see('Please send the ledger'); await fits('with what people wrote'); await shot('report-wrote')
    await page.getByRole('button', { name: /^All 8/ }).click(); await see('No · changed from Yes to No · wrote “I pressed the wrong button”'); await fits('with all customers'); await shot('report-wrote-all'); await done()
  },
  async 'live counts come by themselves and the list stays still while somebody works in it'(width) {
    const { page, desk, see, calls, phone, done } = await open(width, { hash: of(SENT), live: true })
    await see('Chitra Textiles'); const chat = page.getByRole('link', { name: 'Open chat' }).first(); await chat.focus()
    desk.undelivered(); desk.live({ kind: 'campaign_progress', name: SENT, counts: { failed: 1 }, status: 'Completed', attention: 4 })
    await see(/Show what is new \(1\)/); assert.equal(await page.getByText('Farah Shop').count(), 0)
    await page.getByRole('button', { name: /Show what is new/ }).click(); await see('Farah Shop')
    await page.waitForTimeout(1200); const reads = calls('bulk_campaigns.read').length; desk.drop(); for (let i = 0; i < 120 && calls('bulk_campaigns.read').length === reads; i++) await page.waitForTimeout(50)
    await page.waitForTimeout(900); assert.equal(calls('bulk_campaigns.read').length, reads + 1, 'One read after the line is back'); if (!phone) await page.mouse.move(5, 5); await done()
  },
  async 'details: figures, pausing the reminders and ending the flow with a question'(width) {
    const { page, button, sent, calls, see, fits, shot, done } = await open(width, { hash: of(SENT) })
    await button('Details').click(); await see('Delivery'); await fits('in the details'); await shot('details'); await button('Pause the reminders').click(); assert.equal((await sent('campaign_flows.control')).action, 'pause')
    await button('End the flow').first().click(); await see('End the flow for everybody?'); assert.equal(calls('campaign_flows.control').length, 1); await page.getByRole('dialog').getByRole('button', { name: 'No' }).click(); await done()
  },
  async 'a campaign that only sends shows its deliveries'(width) {
    const { page, see, calls, done } = await open(width, { hash: of('Winter vests') })
    await see('Nobody has answered yet.'); await page.getByRole('button', { name: /^All 8/ }).click(); await see('+919000005101'); assert.equal(calls('campaign_attention.people').length, 0); await done()
  },
  async 'errors are said and a campaign that is gone goes back to the list'(width) {
    const { page, desk, see, button, done } = await open(width, { hash: of('Gone') })
    await see('Bulk campaigns'); await see(SENT); desk.fail('bulk_campaigns.control', 'This campaign changed since you opened it. Check it again.'); await page.getByText(DRAFT).click(); await button('Send to 8 customers').click(); await page.getByRole('dialog').getByRole('button', { name: 'Send to 8 customers' }).click(); await see('This campaign changed since you opened it.'); await done()
  },
  async 'without the right there are no campaigns'(width) { const { page, calls, done } = await open(width, { rights: false }); await page.waitForTimeout(600); assert.equal(calls('campaigns.directory').length, 0); await done() },
  async 'flows use the same lines: list, page, details and a flow from a chat'(width) {
    const { page, see, button, fits, shot, done } = await open(width, { hash: '#/flows' })
    await see('Balance confirmation'); await fits('in the flows'); await shot('flow-list'); await page.getByText('Balance confirmation').first().click(); await see('On, ready to send'); await shot('A-editor')
    await page.getByRole('button', { name: /Please tell us/ }).first().click(); await fits('with an open line'); await shot('step-open'); await button('Details').click(); await see('Colours in the report'); await shot('flow-details')
    await page.goto('http://relay.test/relay#/flows?flow=new'); await see('How does the flow start?'); await page.getByRole('button', { name: /From a chat/ }).click(); await see('Add a step'); await fits('in a flow from a chat'); await shot('flow-chat'); await done()
  },
  async 'dark colours'(width) { for (const [name, hash] of [['campaign-new', of(DRAFT)], ['campaign-report', of(SENT)]]) { const { see, shot, done } = await open(width, { hash, theme: 'dark' }); await see(name === 'campaign-new' ? 'real customers' : 'need your attention'); await shot(name); await done() } },
}
let failed = 0
const queue = widths.split(',').flatMap(width => Object.entries(checks).filter(([name]) => name.includes(only)).map(([name, run]) => ({ name: width + ' px: ' + name, run: () => run(Number(width)) })))
const total = queue.length
await Promise.all([1, 2, 3, 4].map(async () => {
  for (let next; (next = queue.shift());) {
    try { await next.run(); console.log('PASS', next.name) }
    catch (error) { failed++; console.log('FAIL', next.name, '\n ', String(error.stack).split('\n').filter(line => !line.includes('node:internal')).slice(0, 40).join('\n  ')) }
  }
}))
await browser.close()
console.log(`${total - failed} of ${total} passed`)
process.exit(failed ? 1 : 0)
