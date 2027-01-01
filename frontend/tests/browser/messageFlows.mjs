// Message flow screens with intercepted HTTP and made-up people; the trial run uses the server's own rules through Python.
// RELAY_BUILD=<build folder> RELAY_PLAYWRIGHT=<playwright/index.mjs> RELAY_PYTHON=<bench python> RELAY_SHOTS=<folder> node tests/browser/messageFlows.mjs
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { readFile } from 'node:fs/promises';
const { chromium } = await import(process.env.RELAY_PLAYWRIGHT || '../../../.runtime/browser/node_modules/playwright/index.mjs');
const root = new URL('../../../', import.meta.url).pathname, build = process.env.RELAY_BUILD || root + 'relay_core/public/relay';
const html = await readFile(build + '/site.html', 'utf8');
const SITE = 'relay-flows-test.localhost', CAMPAIGN = 'Balance December';
const capabilities = { manage: true, flows: true, enabled_channels: ['WhatsApp'], channels: { WhatsApp: { templates: true, bulk_campaigns: true,
  campaign_flows: true, choice_buttons: true, reply_window_hours: 24, media: { document: ['application/pdf'] } } } };
const python = (code, input) => JSON.parse(execFileSync(process.env.RELAY_PYTHON || root + '../../env/bin/python', ['-B', '-c',
  `import json,sys\nsys.path.insert(0, ${JSON.stringify(root)})\n${code}`], { input: JSON.stringify(input) }));
const example = python('from relay_core.flows.examples import EXAMPLES\nrow=EXAMPLES["balance_confirmation"]\nprint(json.dumps({**row,"name":"balance_confirmation"}))', null);
const simulate = body => python('from relay_core.flows.trial import simulate\nv=json.load(sys.stdin)\nprint(json.dumps(simulate(v["nodes"],v["settings"],v["moves"],texts=v.get("texts"))))', body);
const quick = names => [{ type: 'BUTTONS', buttons: names.map(text => ({ type: 'QUICK_REPLY', text })) }];
const templates = [{ name: 'balance_statement', language: 'en', status: 'APPROVED', components: [{ type: 'HEADER', format: 'DOCUMENT' }, { type: 'BODY', text: 'Dear {{1}}, your balance on 31 December is {{2}}. Is it correct?' }, ...quick(['Yes', 'No'])] },
  { name: 'balance_reminder', language: 'en', status: 'APPROVED', components: [{ type: 'HEADER', format: 'DOCUMENT' }, { type: 'BODY', text: 'Dear {{1}}, please confirm your balance.' }, ...quick(['Yes', 'No'])] },
  { name: 'season_offer', language: 'en', status: 'APPROVED', components: [{ type: 'BODY', text: 'New season is here' }] }];
const steps = { confirmed: 'Confirmed', reason: 'Please tell us why the balance is not correct.', thanks: 'Not confirmed', STOP: 'Opt the number out' };
const names = ['Asha Traders', 'Bright Stores', 'City Garments', 'Dawn Textiles', 'Elite Hosiery', 'Fine Knits', 'Green Mart', 'Hill View Stores'];
const ends = ['Confirmed', 'Confirmed', 'Not confirmed', 'Accepted by silence', 'Waiting', 'Confirmed', 'Opted out', 'Not delivered'];
const everyone = () => names.map((person, index) => ({ sheet_row: index + 2, destination: '9190000000' + String(10 + index), person, delivery: 'Read', outcome: ends[index],
  run: 'run-' + index, contact: ends[index] === 'Not delivered' ? null : 'RELAY-CON-' + index, document: 'Statement ' + person + '.pdf', ended_at: ['Waiting', 'Not delivered'].includes(ends[index]) ? null : '2027-01-04 11:2' + index + ':00', late_at: index === 3 ? '2027-01-04 15:10:00' : null,
  late_answer: index === 3 ? 'No' : null, reminders: [0, 1, 0, 2, 1, 0, 0, 0][index], reminders_refused: index === 7 ? 1 : 0, reason: index === 7 ? 'The message was sent, but it was not delivered in time' : '', values: {},
  answers: { ...(ends[index] === 'Confirmed' ? { answer: { text: 'Yes', at: '2027-01-04 11:20:00' } } : {}),
    ...(index === 2 ? { answer: { text: 'No', at: '2027-01-04 11:20:00' }, reason: { text: 'Bill not received', at: '2027-01-04 11:22:00' } } : {}) } }));

const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH || '/usr/bin/google-chrome', headless: true, args: ['--no-sandbox'] });
const passed = [];
async function check(width) {
  const context = await browser.newContext({ viewport: { width, height: 900 } }), page = await context.newPage(), errors = [], writes = [], reads = [], people = everyone();
  page.setDefaultTimeout(8000);
  page.on('pageerror', error => errors.push(error.message));
  let socket, joined = false, flow = null, refuse = '';
  let campaign = { name: CAMPAIGN, title: CAMPAIGN, channel: 'CH-1', status: 'Draft', template_name: 'balance_statement', language: 'en', time_zone: 'Asia/Kolkata', reply_window_hours: 72,
    fields: [], validated: true, counts: { total: 8, skipped: 0 }, recipients: [], error_rows: [], issues: [], phases: [], flow: { buttons: ['Yes', 'No'], mapping: {}, flow: null, state: '' } };
  await page.routeWebSocket(/\/socket.io\//, ws => {
    socket = ws;
    ws.send('0' + JSON.stringify({ sid: 'local', upgrades: [], pingInterval: 25000, pingTimeout: 20000 }));
    ws.onMessage(message => { if (String(message).startsWith('40/' + SITE)) { ws.send(`40/${SITE},` + JSON.stringify({ sid: 'local' })); joined = true; } if (message === '2') ws.send('3'); });
  });
  const answer = {
    'flows.service.directory': () => ({ items: flow ? [flow] : [], next: null }),
    'flows.examples.directory': () => [{ name: example.name, title: example.title, summary: example.summary }],
    'flows.examples.read': () => example,
    'flows.service.defaults': () => ({ execution_user: 'office@example.invalid', channel: '', campaign_channel: 'CH-1' }),
    'flows.service.references': query => [{ value: query.get('kind') === 'channel' ? 'CH-1' : 'office@example.invalid', label: query.get('kind') === 'channel' ? 'Main number' : 'Office' }],
    'display.titles': query => ({ items: JSON.parse(query.get('records')).map(row => ({ ...row, title: row.doctype === 'User' ? 'Office' : 'Main number' })) }),
    'flows.service.runs': () => ({ items: [] }),
    'flows.service.save': (_, body) => (flow = { ...body.values, name: 'FLOW-1', enabled: 0, published_version: null, published_nodes: null, nodes: JSON.stringify(body.values.nodes), settings: JSON.stringify(body.values.settings), problems: [], campaign: true, missing_actions: [] }),
    'flows.trial.run': (_, body) => simulate(body),
    'whatsapp.execute': () => ({ data: templates }),
    'campaigns.directory': () => ({ items: [campaign], next: null }),
    'bulk_campaigns.read': () => campaign,
    'bulk_campaigns.create': () => campaign,
    'campaign_flows.choices': () => [{ value: 'FLOW-1', label: 'Balance confirmation', buttons: { Yes: 'confirmed', No: '' }, steps: Object.entries(steps).slice(0, 3).map(([value, label]) => ({ value, label, kind: 'end' })) }],
    'campaign_flows.configure': (_, body) => (campaign = { ...campaign, flow: { ...campaign.flow, flow: body.flow, mapping: body.buttons, title: 'Balance confirmation', enabled: true, steps } }),
    'campaign_flows.control': (_, body) => (campaign = { ...campaign, flow: { ...campaign.flow, state: { pause: 'Paused', resume: 'Open', close: 'Closed' }[body.action] } }),
    'campaign_flow_report.report': query => ({ name: CAMPAIGN, questions: campaign.flow.questions.map(({ variable, label }) => ({ variable, label })), next: null,
      items: people.filter(row => (!query.get('late') || row.late_answer) && (!query.get('outcome') || row.outcome === query.get('outcome')) && (!query.get('query') || row.person.toLowerCase().includes(query.get('query').toLowerCase())) && (!query.get('variable') || row.answers[query.get('variable')]?.text === query.get('answer'))) }),
  };
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.pathname === '/relay') return route.fulfill({ contentType: 'text/html', body: html.replace('id="app"', `id="app" data-site="${SITE}" data-user="office@example.invalid" data-capabilities='${JSON.stringify(capabilities)}'`) });
    if (url.pathname.startsWith('/assets/relay_core/relay/')) {
      const file = url.pathname.replace('/assets/relay_core/relay/', '');
      return route.fulfill({ body: await readFile(build + '/' + file), contentType: file.endsWith('.js') ? 'text/javascript' : file.endsWith('.css') ? 'text/css' : 'application/octet-stream' });
    }
    const method = url.pathname.split('/api/method/relay_core.')[1], post = route.request().method() === 'POST', body = post ? route.request().postDataJSON() : null;
    (post ? writes : reads).push({ method, body, query: Object.fromEntries(url.searchParams) });
    if (refuse && method === 'flows.service.save') return route.fulfill({ status: 417, contentType: 'application/json', body: JSON.stringify({ exc_type: 'ValidationError', _server_messages: JSON.stringify([JSON.stringify({ message: refuse })]) }) });
    const result = answer[method] ? answer[method](url.searchParams, body) : method?.includes('directory') || method?.includes('notifications') ? { items: [] } : {};
    return route.fulfill({ contentType: 'application/json', body: JSON.stringify({ message: result }) });
  });
  const still = () => page.evaluate(() => Promise.all(document.getAnimations().filter(one => one.effect.getTiming().iterations !== Infinity).map(one => one.finished.catch(() => null))));
  const shot = async name => { await still(); if (process.env.RELAY_SHOTS) await page.screenshot({ path: `${process.env.RELAY_SHOTS}/${name}-${width}.png`, fullPage: true }); };
  const tall = async (height = 900) => { await page.setViewportSize({ width, height }); };
  const fits = async what => { await still(); const wide = await page.evaluate(() => [...document.querySelectorAll('.flow-workspace, .flow-bar, .campaign-workspace, .flow-step, .flow-trial, .flow-report')].filter(el => el.scrollWidth > el.clientWidth + 1).map(el => el.className + ' <- ' + [...el.querySelectorAll('*')].filter(one => one.getBoundingClientRect().right > el.getBoundingClientRect().right + 1).slice(0, 4).map(one => one.tagName + '.' + one.className).join(', ')).concat(document.documentElement.scrollWidth > innerWidth + 1 ? ['page'] : [])); assert.deepEqual(wide, [], `${what} is too wide at ${width}`); };
  // Controls in one row stand on one line: same height, same bottom.
  const aligned = async selector => { await still(); const rows = await page.evaluate(selector => [...document.querySelectorAll(selector)].map(row => [...row.querySelectorAll('.relay-control, .relay-button')].map(one => one.getBoundingClientRect())).map(boxes => boxes.filter(box => box.width && Math.abs(box.top - boxes[0].top) < 20).map(box => [Math.round(box.bottom), Math.round(box.height)].join())), selector); assert.ok(rows.length, selector); for (const row of rows) assert.equal(new Set(row).size, 1, `${selector} at ${width}: ${row.join(' | ')}`); };
  const pick = async (scope, label, option) => { await scope.getByRole('combobox', { name: label, exact: true }).click(); await page.getByRole('option', { name: option, exact: true }).click(); };
  const inView = async button => { const box = await button.boundingBox(); assert.ok(box && box.y >= 0 && box.y + box.height <= 900, 'The button is in view'); };
  const sent = method => writes.filter(row => row.method === method).at(-1)?.body;

  // The editor: a ready example, saved without a change, then played.
  await page.goto(`http://${SITE}:8001/relay#/flows`);
  await page.getByRole('button', { name: 'New flow' }).first().click();
  await page.getByText('How does the flow start?').waitFor(); await fits('New flow'); await shot('flow-new');
  await page.getByRole('button', { name: /Balance confirmation/ }).click();
  const step = number => page.locator('.flow-step').nth(number - 1), save = page.getByRole('button', { name: 'Save draft' }), phone = width < 900;
  await step(4).waitFor(); assert.equal(await page.locator('.flow-step.is-open').count(), 0, 'Every step starts as one line');
  assert.match(await step(1).innerText(), /Yes → 2[^]*No → 3[^]*2 reminders, then “Accepted by silence”/);
  await save.click(); await page.getByText('Saved.', { exact: true }).waitFor();
  assert.deepEqual(sent('flows.service.save').values.nodes, example.nodes, 'The editor keeps every setting of the example');
  assert.deepEqual(sent('flows.service.save').values.settings, example.settings);
  assert.deepEqual([sent('flows.service.save').values.channel, sent('flows.service.save').values.execution_user], ['CH-1', 'office@example.invalid'], 'The only channel and the signed-in user are filled in');
  const chips = await page.locator('.flow-fields .choice-chip').allInnerTexts(); assert.deepEqual(chips.map(text => text.replace('×', '').trim()), ['Main number', 'Office']);
  await page.getByText('Not published yet').waitFor(); await fits('Editor'); await shot('flow-editor');
  await step(1).getByRole('button', { expanded: false }).click(); await step(1).getByRole('button', { name: 'Add button' }).waitFor();
  await aligned('.flow-button'); await aligned('.flow-delay'); await aligned('.flow-target'); await fits('Open step');
  await page.locator('.flow-editor').evaluate(form => { form.scrollTop = form.scrollHeight }); await inView(save); await inView(page.getByRole('button', { name: 'Publish' }));
  await tall(phone ? 2300 : 1750); await shot('flow-step'); await tall();
  await page.getByText('For the whole flow:').click(); await page.getByRole('group', { name: 'Colours of the results' }).scrollIntoViewIfNeeded(); await shot('flow-colours');
  await pick(page.getByRole('group', { name: 'Colours of the results' }), 'Colour of Accepted by silence', 'Blue');

  // The trial: beside the steps, and its own view on a phone.
  const trial = page.getByRole('region', { name: 'Try the flow' });
  if (phone) { assert.equal(await trial.isVisible(), false); await page.getByRole('button', { name: 'Try it' }).click(); }
  else { const [left, right] = [await page.locator('.flow-editor').boundingBox(), await trial.boundingBox()]; assert.ok(right.x >= left.x + left.width && right.y < 400, 'Try it is beside the steps'); }
  await trial.getByRole('button', { name: 'Start' }).click(); await trial.getByRole('button', { name: 'No', exact: true }).click();
  await trial.getByRole('button', { name: 'Bill not received' }).click(); await trial.getByText('The flow has ended.').waitFor();
  assert.match(await trial.innerText(), /Not confirmed/); await shot('flow-try-no');
  await trial.getByRole('button', { name: 'Start again' }).click();
  await trial.getByLabel('Write an answer').fill('What is this?'); await trial.getByRole('button', { name: 'Send' }).click(); await trial.getByText('Please select one of the given options.').waitFor();
  for (const wait of ['30 minutes', '1 hour', '1 hour']) await trial.getByRole('button', { name: `Nobody answers for ${wait}` }).click();
  await trial.getByText('Accepted by silence').waitFor(); await trial.getByText('please confirm your balance').first().waitFor(); await fits('Trial'); await shot('flow-try-silence');
  if (phone) await page.getByRole('button', { name: 'Steps', exact: true }).click();

  // Changing a waiting step. A step that misses something opens by itself and says what.
  await step(1).getByRole('button', { name: 'Add reminder' }).click(); await step(1).getByRole('button', { name: 'Limit wrong answers' }).click();
  await page.getByText('Unsaved changes').waitFor(); await page.getByLabel('Wrong answers allowed').fill('2');
  await step(1).getByRole('button', { expanded: true }).click(); await save.click();
  await step(1).getByText('Choose the template of reminder 3.').waitFor(); assert.match(await step(1).getAttribute('class'), /is-open/); await fits('Missing value'); await shot('flow-error');
  await pick(step(1).getByRole('listitem').nth(2), 'Approved template', 'balance_reminder (en)');
  await save.click(); await page.getByText('Saved.', { exact: true }).waitFor();
  const first = sent('flows.service.save').values.nodes[0];
  assert.equal(first.reminders.length, 3); assert.deepEqual(first.wrong, { limit: 2, outcome: 'Unclear answer' });
  assert.deepEqual(sent('flows.service.save').values.settings.colors, { ...example.settings.colors, 'Accepted by silence': 'blue' });
  await page.getByRole('button', { name: 'Add step' }).click(); assert.match(await step(5).getAttribute('class'), /is-open/, 'A new step is open');
  refuse = 'Step thanks: Each answer must lead to another step'; await step(5).locator('textarea').first().fill('Another question?'); await step(5).getByLabel('Choices', { exact: false }).fill('A\nB');
  await save.click(); await step(4).getByText('Step 4: Each answer must lead to another step').waitFor(); assert.match(await step(4).getAttribute('class'), /is-open/); refuse = '';

  // The campaign: type, flow and buttons.
  await page.goto(`http://${SITE}:8001/relay#/whatsapp?tab=campaigns&campaign=new`);
  await page.getByPlaceholder('Winter launch Oct 2026').fill(CAMPAIGN); await page.getByLabel('Message type').selectOption('flow');
  await page.getByLabel('Approved template').click();
  assert.equal(await page.getByRole('option', { name: /season_offer/ }).count(), 0, 'Only templates with buttons');
  await page.getByRole('option', { name: /balance_statement/ }).click(); await fits('New campaign'); await shot('campaign-new');
  await page.getByRole('button', { name: 'Create campaign' }).click();
  await page.getByLabel('Flow', { exact: true }).selectOption('FLOW-1');
  assert.equal(sent('bulk_campaigns.create').flow, 1);
  assert.equal(await page.getByRole('button', { name: 'Save flow' }).isDisabled(), true, 'No still needs a step');
  await page.getByLabel('When a person taps No').selectOption('reason'); await page.getByRole('button', { name: 'Save flow' }).click(); await page.getByText('Saved. This campaign keeps').waitFor();
  assert.deepEqual(sent('campaign_flows.configure'), { name: CAMPAIGN, flow: 'FLOW-1', buttons: { Yes: 'confirmed', No: 'reason' } });
  await tall(1900); await fits('Campaign set-up'); await shot('campaign-setup'); await tall();

  // The report, live through the socket.
  const counted = rows => Object.entries(rows).map(([outcome, count]) => ({ outcome, count }));
  campaign = { ...campaign, status: 'Completed', started_at: '2027-01-04 11:00:00', counts: { total: 8, sent: 7, delivered: 7, read: 6, replied: 4, failed: 1, queued: 0 },
    flow: { ...campaign.flow, state: 'Open', reminders: 4, reminders_refused: 1, late: 1, late_answers: [{ answer: 'No', count: 1 }], colors: example.settings.colors, wrote: 4, outcomes: counted({ Confirmed: 3, 'Not confirmed': 1, 'Accepted by silence': 1, Waiting: 1, 'Opted out': 1, 'Not delivered': 1 }),
      questions: [{ variable: 'answer', label: 'Answer to the template', answers: [{ answer: 'Yes', count: 3 }, { answer: 'No', count: 1 }] }, { variable: 'reason', label: 'Please tell us why the balance is not correct.', answers: [{ answer: 'Bill not received', count: 1 }] }] } };
  await page.goto('about:blank'); joined = false; await page.goto(`http://${SITE}:8001/relay#/whatsapp?tab=campaigns&campaign=${encodeURIComponent(CAMPAIGN)}`);
  const list = page.getByRole('list', { name: 'People' });
  await list.getByText('Asha Traders', { exact: true }).waitFor(); assert.equal(await list.getByRole('listitem').count(), 8);
  while (!joined) await page.waitForTimeout(50);
  await page.getByText('Reminders sent: 4 · not sent: 1').waitFor(); await list.getByText('The message was sent, but it was not delivered in time · 1 reminder not sent').waitFor();
  await tall(2600); await shot('campaign-report'); await fits('Report'); await aligned('.flow-report-filters'); await tall();
  assert.equal(await page.getByText('2. Validate').count(), 0, 'Nothing to validate any more');
  const titles = await page.locator('.frappe-form-main .frappe-section-head strong').allInnerTexts(); assert.ok(titles.indexOf('Answers') < titles.indexOf('Progress'), titles.join());
  assert.match(await list.getByRole('listitem').first().locator('.relay-badge').getAttribute('class'), /green/);
  const row = list.getByRole('listitem').filter({ hasText: 'Dawn Textiles' });
  assert.equal(await row.getByRole('link', { name: 'Open chat' }).getAttribute('href'), '#/messages?contact=RELAY-CON-3'); assert.equal(await row.getByRole('link', { name: 'Open chat' }).getAttribute('target'), '_blank');
  assert.match(await row.getByRole('link', { name: 'Statement Dawn Textiles.pdf' }).getAttribute('href'), /campaign_flow_report\.document\?name=Balance\+December&row=5$/);
  await page.getByRole('button', { name: /^Answered late/ }).click(); await page.waitForFunction(() => document.querySelectorAll('.flow-report-people li').length === 1); await list.getByText('Answered late: No').waitFor();
  assert.match(await page.getByRole('link', { name: 'Download Excel' }).getAttribute('href'), /late=1/); await page.getByRole('button', { name: /^Answered late/ }).click();
  await page.getByRole('group', { name: 'Results' }).getByRole('button', { name: /^Not confirmed/ }).click();
  await page.waitForFunction(() => document.querySelectorAll('.flow-report-people li').length === 1);
  assert.match(await page.getByRole('link', { name: 'Download Excel' }).getAttribute('href'), /outcome=Not\+confirmed/);
  const report = page.getByRole('region', { name: 'Answers' });
  await pick(report, 'Result', 'All results'); await pick(report, 'Answer', 'Bill not received (1)');
  await page.waitForFunction(() => document.querySelectorAll('.flow-report-people li').length === 1);
  await pick(report, 'Answer', 'All answers');
  people[4].outcome = 'Confirmed';
  campaign = { ...campaign, flow: { ...campaign.flow, outcomes: counted({ Confirmed: 4, 'Not confirmed': 1, 'Accepted by silence': 1, 'Opted out': 1, 'Not delivered': 1 }) } };
  socket.send(`42/${SITE},` + JSON.stringify(['relay_campaign_progress', { name: CAMPAIGN, status: 'Completed', counts: campaign.counts }]));
  await page.getByRole('group', { name: 'Results' }).getByRole('button', { name: /^Confirmed 4/ }).waitFor();
  await page.waitForTimeout(900); const settled = reads.length; await page.waitForTimeout(1500); assert.equal(reads.length, settled, 'The report does not poll');
  await page.getByRole('button', { name: 'Pause reminders' }).click(); await page.getByText('No reminder goes out and no time limit ends.').waitFor();
  await page.getByRole('button', { name: 'End the flow' }).click(); await page.getByText('End the flow for everyone?').waitFor(); await shot('campaign-end');
  await page.getByRole('dialog').getByRole('button', { name: 'End the flow' }).click(); await page.getByText('Closed', { exact: true }).waitFor();
  assert.deepEqual(writes.filter(row => row.method === 'campaign_flows.control').map(row => row.body.action), ['pause', 'close']);
  assert.deepEqual(errors, []);
  passed.push(`${width}px: passed`);
  await context.close();
}
try { await Promise.all([1440, 390].map(check)); console.log(JSON.stringify(passed)); } finally { await browser.close(); }
