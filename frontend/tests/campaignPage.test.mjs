import test from 'node:test'
import assert from 'node:assert/strict'
import { answerTime, customersLine, keepZone, listDetail, listNow, listTime, messageLine, personLine, preview, sentence, sentLine, siteNow, steadyGroups, suggestedTitle, templateOptions } from '../src/services/campaignPage.js'
import { campaignError } from '../src/services/campaignErrors.js'

const now = new Date('2027-01-02T18:00:00')
test('the list says when and what', () => {
  const time = row => listTime(row, now).text
  assert.deepEqual([time({ sent_at: '2027-01-02 11:00:00' }), time({ sent_at: '2027-01-01 16:30:00' }), time({ sent_at: '2026-12-28 09:00:00' }), time({ scheduled_at: '2027-01-10 09:00:00' }), time({})],
    ['Today, 11:00', 'Yesterday, 16:30', '28 December 2026', '10 January, 09:00', 'Not sent'])
  const word = (state, count) => listNow({ now: { state, count } })
  assert.deepEqual([word('attention', 4), word('attention', 1).text, word('replied', 41).text, word('done').text, word('draft').text], [{ text: '4 need attention', urgent: true }, '1 needs attention', '41 replied', 'All done', 'Draft'])
  assert.equal(listDetail({ total_count: 8, template_name: 'balance_statement' }), '8 customers · Balance statement')
  assert.equal(listDetail({ total_count: 0, operation: 'messages.send' }), 'No customers yet · A text')
})
test('today is the day of the site, not of the browser', () => {
  const late = Date.parse('2027-01-02T20:30:00Z')  // 02:00 of 3 January in Kolkata, still 2 January in Europe and America.
  keepZone('Asia/Kolkata')
  assert.deepEqual([siteNow(late).getDate(), siteNow(late).getHours()], [3, 2])
  assert.equal(sentence('2027-01-03 01:10:00', siteNow(late)), 'today at 01:10'); assert.equal(sentence('2027-01-02 23:10:00', siteNow(late)), 'yesterday at 23:10')
  assert.equal(answerTime('2027-01-03 01:10:00', siteNow(late)), '01:10')
  keepZone(undefined); assert.equal(siteNow(late).getDate(), 3)
  keepZone('America/New_York'); assert.deepEqual([siteNow(late).getDate(), siteNow(late).getHours()], [2, 15])
})
test('the message, the customers and the sending in one sentence each', () => {
  const template = { name: 'balance_statement', header: 'DOCUMENT', buttons: ['Yes', 'No'], text: 'Dear {{1}}, is {{2}} right?', fields: [{ key: 'body:1' }, { key: 'body:2' }] }
  assert.equal(messageLine({ template }), 'Balance statement, with their PDF and the buttons Yes and No')
  assert.equal(messageLine({ message: { kind: 'text', body: 'Hi' } }), 'A text')
  const shown = preview({ template, mapping: { fields: { 'body:1': 'Name' } } })
  assert.deepEqual(shown.parts.map(part => part.text), ['Dear ', 'Name', ', is ', 'value 2', ' right?']); assert.equal(shown.file.label, 'Their PDF')
  const campaign = { template, counts: { total: 8, skipped: 1 }, issues: [{ reason: 'Invalid phone number', count: 1 }], error_rows: [{ destination: '', reason: 'Invalid phone number' }] }
  assert.deepEqual(customersLine(campaign), { ready: '8 are ready', own: ', each with their own PDF', left: '1 row is left out: no mobile number.' })
  assert.match(customersLine({ ...campaign, error_rows: [{ destination: '12', reason: 'Invalid phone number' }] }).left, /number is wrong/)
  assert.equal(sentLine({ status: 'Running', counts: { total: 8, queued: 5 } }), 'Sending now: 3 of 8 customers')
  assert.match(sentLine({ status: 'Completed', started_at: '2026-01-02 11:00:00', counts: { total: 1 }, flow: { waiting: 1 } }), /^Sent to 1 customer on 2 January 2026 at 11:00 · 1 can still answer$/)
  assert.equal(suggestedTitle('balance_statement', now), 'Balance statement, 2 January 2027')
  assert.deepEqual(templateOptions([{ name: 'b_x', language: 'en' }, { name: 'a', language: 'en' }, { name: 'a', language: 'ta' }]).map(row => row.label), ['A (en)', 'A (ta)', 'B x'])
})
test('a person of the report in one line', () => {
  assert.equal(personLine({ said: [{ text: 'No' }, { text: 'Bill not received' }] }, 'result'), 'No: Bill not received')
  assert.equal(personLine({ outcome: 'Accepted by silence', late_answer: 'No' }, 'late'), 'Said No after “Accepted by silence”')
  assert.equal(personLine({ outcome: 'Confirmed', said: [{ text: 'Yes' }], wrote: 'The amount differs' }, 'wrote'), 'Yes, then wrote “The amount differs”')
  assert.equal(personLine({ outcome: 'Waiting', said: [], wrote: 'Please send the ledger' }, 'wrote'), 'Wrote “Please send the ledger”')
  assert.equal(personLine({ outcome: 'Not delivered', note: 'x' }, 'undelivered'), 'The message did not arrive')
})
test('a list in use keeps its rows in place and counts the new ones', () => {
  const item = (sheet_row, note = '') => ({ sheet_row, note }), group = (...items) => ({ total: items.length, groups: [{ name: 'No', count: items.length, items }] })
  const { groups, news } = steadyGroups(group(item(3), item(5)), group(item(2), item(5, 'new')))
  assert.deepEqual(groups.groups[0].items, [item(3), item(5, 'new')]); assert.equal(news, 1); assert.equal(groups.total, 2)
})
test('the sentences of the server about a campaign are shown as they are', () => {
  for (const text of ['1 button has no next step: Not correct.', 'This campaign now goes to 7 people, not to 8. Look at it again and send it then.', 'WhatsApp paused the message balance_statement because of low quality. Wait until it is active again, or choose another message.', 'Save what happens after the answer first.'])
    assert.equal(campaignError(Object.assign(Error(text), { status: 417 })), text)
  assert.equal(campaignError(Error('The message {"a": 1} Traceback')), 'The action could not finish. Check the campaign details and try again.')
})
