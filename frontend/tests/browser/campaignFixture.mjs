// Bulk campaigns and flows for browser tests: the answers of a real site with made-up customers, and what the screens change in them.
import { readFileSync } from 'node:fs'

const DATA = JSON.parse(readFileSync(new URL('./campaignData.json', import.meta.url)))
export const SENT = DATA.sent.name, DRAFT = 'January statement'

// `refuse`: what the server says to saving the answers. `next`: the draft starts with a message that has other buttons.
export function campaignDesk({ refuse = null, other = false, rights = true } = {}) {
  const data = structuredClone(DATA), calls = []
  let failure = null
  const set = data.sent.flow, buttons = ['Yes', 'No']
  const ready = { state: 'ready', message: '' }, started = { started_at: null, sent_at: null, phases: [], flow: { ...set, state: '', attention: 0, late: 0, outcomes: [], questions: [] } }
  const draft = { ...structuredClone(data.sent), ...started, name: DRAFT, title: DRAFT, status: 'Draft', ready, next: null, recipients: [], counts: { ...data.sent.counts, queued: 0, sent: 0, delivered: 0, read: 0, failed: 0, replied: 0 } }
  const changed = { flow: null, values: { ...data.flow, name: undefined, nodes: JSON.parse(JSON.stringify(typeof data.flow.nodes === 'string' ? JSON.parse(data.flow.nodes) : data.flow.nodes)) }, before: buttons.map((label, index) => ({ label, next: set.mapping[label], result: ['Confirmed', 'Not confirmed'][index] })) }
  changed.values.nodes[0].choices = [{ label: 'Correct', next: '' }, { label: 'Not correct', next: '' }]
  const askAgain = () => Object.assign(draft, { template: { ...draft.template, buttons: ['Correct', 'Not correct'] }, flow: { buttons: ['Correct', 'Not correct'], mapping: {}, next: changed }, ready: { state: 'needs_flow', message: '2 buttons have no next step: Correct, Not correct.' } })
  if (other) askAgain()
  const campaigns = [draft, data.sent, data.plain], find = name => campaigns.find(row => row.name === name)
  const row = item => ({ name: item.name, title: item.title, status: item.status, listed_at: item.started_at || '2027-01-02 10:30:00', operation: item.operation, template_name: item.template_name, language: item.language, total_count: item.counts.total,
    sent_count: item.counts.sent, replied_count: item.counts.replied, attention_count: item.flow?.attention || 0, flow: item.flow?.flow, started_at: item.started_at, sent_at: item.started_at, scheduled_at: item.scheduled_at,
    now: item.status === 'Draft' ? { state: 'draft', count: 0 } : item.flow?.attention ? { state: 'attention', count: item.flow.attention } : { state: 'replied', count: item.counts.replied } })
  const person = number => data.people.groups.flatMap(group => group.items).find(item => item.sheet_row === Number(number))
  const api = {
    'permissions.capabilities': () => data.capabilities, 'api.capabilities': () => data.capabilities,
    'campaigns.directory': ({ query }) => ({ items: campaigns.map(row).filter(item => !query || item.title.toLowerCase().includes(query.toLowerCase())).sort((one, other) => other.listed_at.localeCompare(one.listed_at)), next: null, time_zone: 'Asia/Kolkata' }),
    'bulk_campaigns.read': ({ name }) => { if (!find(name)) throw Error('This campaign is not there any more.'); return find(name) },
    'bulk_campaigns.create': values => { const made = { ...structuredClone(draft), name: values.title, title: values.title, source_file: null, mapping: null, validated: false, error_rows: [], issues: [], counts: { total: 0, skipped: 0 }, ready: { state: 'needs_customers', message: 'Choose the customers.' } }; campaigns.unshift(made); return made },
    'bulk_campaigns.control': ({ name, action, scheduled_at }) => Object.assign(find(name), { start: { status: 'Running', started_at: '2027-01-02 11:00:00' }, schedule: { status: 'Scheduled', scheduled_at }, unschedule: { status: 'Draft', scheduled_at: null }, cancel: { status: 'Cancelled' }, pause: { status: 'Paused' }, resume: { status: 'Running' } }[action]),
    'campaign_drafts.change': ({ name, template_name, title, poll }) => { if (title) find(name).title = title; if (poll) Object.assign(find(name), { flow: null, poll: { buttons, options: [], results: [], waiting: 0, opted_out: 0 }, ready: { state: 'needs_flow', message: 'Set up the poll question and buttons.' } }); else if (template_name) askAgain(); return { ...find(name), changed: { flow: template_name ? 'needed' : 'same', customers: 'same', example: null } } },
    'campaign_flows.for_template': () => ({ flows: [{ name: data.flow.name, title: data.flow.title, state: 'On', usual: true, errors: [], buttons: set.mapping }], new: changed.values, why_not: '' }),
    'campaign_flows.configure': ({ name }) => find(name),
    'campaign_flows.turn_on': ({ name, values }) => {
      if (refuse) { const errors = refuse; refuse = null; return { saved: false, on: false, errors, flow: null } }
      Object.assign(data.flow, { nodes: JSON.stringify(values.nodes), published_nodes: JSON.stringify(values.nodes), state: 'On' })
      Object.assign(find(name), { flow: { ...started.flow, flow: data.flow.name, buttons: values.nodes[0].choices.map(item => item.label), mapping: Object.fromEntries(values.nodes[0].choices.map(item => [item.label, item.next])), next: null }, ready })
      return { saved: true, on: true, errors: [], flow: data.flow, campaign: find(name) }
    },
    'campaign_flows.control': ({ name, action }) => { find(name).flow.state = { pause: 'Paused', resume: 'Open', close: 'Closed' }[action]; return find(name) },
    'campaign_attention.people': () => ({ ...data.people, groups: data.people.groups.map(group => ({ ...group, items: group.items.filter(item => !item.done) })) }),
    'campaign_attention.done': ({ row: number, done }) => { const found = person(number); found.done = done ? { by: 'asha@example.invalid', name: 'Asha Verma', at: '2027-01-02 11:30:00' } : null; data.people.total += done ? -1 : 1; data.sent.flow.attention = data.people.total; data.people.groups.find(group => group.items.includes(found)).count += done ? -1 : 1; return { person: found, total: data.people.total } },
    'campaign_attention.make_ticket': ({ row: number }) => ({ ticket: person(number).ticket = { name: 'TKT-01051', subject: 'Not confirmed' } }),
    'campaign_again.send': ({ name }) => { data.people.groups = data.people.groups.filter(group => group.kind !== 'undelivered'); data.people.total = data.people.groups.reduce((sum, group) => sum + group.count, 0); find(name).flow.attention = data.people.total; return { campaign: find(name) } },
    'campaign_flow_report.report': ({ outcome }) => ({ ...data.report, items: data.report.items.filter(item => !outcome || item.outcome === outcome) }),
    'flows.service.directory': () => data.flows, 'flows.service.read': () => data.flow, 'flows.actions.catalog': () => [], 'flows.examples.directory': () => [], 'flows.service.defaults': () => ({}),
    'flows.trial.run': ({ moves }) => ({ lines: [{ from: 'flow', template: 'campaign', text: 'Is this correct?', buttons: ['Correct', 'Not correct'], after: 0 }, ...moves.map(move => ({ from: 'person', text: move.answer, after: 0 }))], status: 'Waiting', next_in: 30 }),
    'whatsapp.execute': () => data.templates, 'whatsapp.connection': () => ({ configured: true }), 'settings.connection': () => ({ account: 'Shop' }),
    'collaboration.notifications': () => ({ items: [] }),
    'display.titles': ({ records }) => ({ items: JSON.parse(records).map(item => ({ ...item, title: item.name })) }),
  }
  if (!rights) data.capabilities.channels.WhatsApp.bulk_campaigns = false
  return {
    data, calls, campaigns, fail(method, message = 'The server did not answer. Try again.') { failure = method && { method, message } },
    wrote() {  // Words beside the answers, and an answer that was changed.
      const at = time => '2027-01-02 ' + time, remark = (text, time) => ({ message: 'RELAY-MSG-' + time, text, at: at(time) })
      const details = {
        2: { remarks: [remark('The amount differs', '10:02:10')], wrote: 'The amount differs' },
        4: { remarks: [remark('I pressed the wrong button', '09:55:02')], wrote: 'I pressed the wrong button', changes: [{ at: at('09:53:21'), from: 'Yes', to: 'No', outcome: 'Confirmed', answers: [] }] },
        7: { remarks: [remark('Please send the ledger', '10:04:00'), remark('From April', '10:04:09')], wrote: 'From April' } }
      for (const row of data.report.items) Object.assign(row, details[row.sheet_row])
      Object.assign(person(4), details[4])
      const items = data.report.items.filter(row => [2, 7].includes(row.sheet_row)).map(row => ({ ...row, said: row.sheet_row === 2 ? [{ question: 'Answer to the template', text: 'Yes', at: at('09:53:19') }] : [], note: row.wrote, at: row.remarks.at(-1).at, again: 'no' }))
      data.people.groups.splice(1, 0, { name: 'Wrote a message', kind: 'wrote', count: 2, items }); data.people.total += 2; data.sent.flow.attention += 2
    },
    undelivered() { const sent = structuredClone(person(6)); data.people.groups.push({ name: 'Not delivered', kind: 'undelivered', count: 1, items: [{ ...sent, sheet_row: 7, person: 'Farah Shop', destination: '919000005106', outcome: 'Not delivered', said: [], late_answer: null, late_at: null, again: 'yes', again_note: 'The message did not arrive.', ticket: null }] }); data.people.total++; data.sent.flow.attention++; data.sent.again = { failed: 1, waiting: 0 } },
    reply(method, values) {
      calls.push({ method, values })
      if (failure?.method === method) throw Error(failure.message)
      return api[method]?.(values)
    },
  }
}
