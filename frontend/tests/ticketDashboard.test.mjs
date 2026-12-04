import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const read = file => readFileSync(new URL('../src/components/' + file, import.meta.url), 'utf8')

test('the owner KPI is named Assigned, so it cannot be read as the In progress status row', () => {
  const dashboard = read('tickets/TicketDashboard.vue')
  assert.match(dashboard, /label: 'Assigned', [^}]*value: totals\.assigned,/)
  assert.doesNotMatch(dashboard, /totals\.in_progress|label: 'In progress'/)
})

test('Others gets a group icon, not the Unassigned person avatar', () => {
  const dashboard = read('tickets/TicketDashboard.vue')
  assert.match(dashboard, /row\.key === 'others'" class="ticket-bar__group"[^>]*><Users /)
})

test('bars show a visible track and give phone names the full row width', () => {
  const dashboard = read('tickets/TicketDashboard.vue')
  assert.match(dashboard, /\.ticket-bar__track \{[^}]*background: var\(--surface-gray-4\)/)
  assert.match(dashboard, /@media \(max-width: 900px\)[\s\S]*grid-template-areas: 'label value' 'track track'/)
})

test('the second press of a double-click on the mask does not close the ticket', () => {
  const dialog = read('tickets/TicketDialog.vue')
  const handler = new Function('event', dialog.match(/const keepOpenOnDoubleClick = event => \{ (.*) \}\n/)[1])
  const press = (detail, mask) => {
    let stopped = false
    handler({ detail, target: { classList: { contains: name => mask && name === 'relay-dialog-mask' } }, stopPropagation: () => { stopped = true } })
    return stopped
  }
  assert.equal(press(2, true), true)
  assert.equal(press(1, true), false)
  assert.equal(press(2, false), false)
  assert.match(dialog, /addEventListener\('mousedown', keepOpenOnDoubleClick, true\)/)
  assert.match(dialog, /removeEventListener\('mousedown', keepOpenOnDoubleClick, true\)/)
})

test('every range, people, group and message number is a link to its filtered list or chat', () => {
  const dashboard = read('tickets/TicketDashboard.vue')
  assert.match(dashboard, /<a v-if="kpi\.filters" class="ticket-kpi" :href="ticketFilterRoute\(kpi\.filters\)"/)
  assert.match(dashboard, /'Open tickets by ticket type'/)
  assert.match(dashboard, /filters: \{ state: 'Open', ticket_type: row\.key \}/)
  const people = read('tickets/dashboard/DashboardPeople.vue')
  for (const value of ['row.open', 'row.overdue', 'row.resolved', 'duration(row.resolution_avg)']) {
    assert.match(people, new RegExp(`<a :href="row\\.routes\\.\\w+"[^>]*>\\{\\{ ${value.replace(/[.()]/g, '\\$&')} \\}\\}</a>`), value)
  }
  assert.match(people, /@click="emit\('open', row\.oldest_open\)"/)
  const groups = read('tickets/dashboard/DashboardGroups.vue')
  for (const value of ['row.open', 'row.created']) {
    assert.match(groups, new RegExp(`<a :href="routes\\([^"]*\\)\\.\\w+"[^>]*>\\{\\{ ${value.replace('.', '\\.')} \\}\\}`), value)
  }
  for (const value of ['group.open', 'group.created']) {
    assert.match(groups, new RegExp(`<component :is="tag\\(group\\)" :href="link\\(group, '\\w+'\\)"[^>]*>\\{\\{ ${value.replace('.', '\\.')} \\}\\}`), value)
  }
  assert.match(groups, /v-for="kind in row\.types"[^>]*:href="routes\(group, row, kind\)\.open"/)
  const messages = read('tickets/dashboard/DashboardMessages.vue')
  assert.match(messages, /class="dashboard-tile" :href="tile\.route"/)
  assert.match(messages, /<a :href="link\.route"[^>]*>\{\{ row\.counts\[link\.key\] \}\}<\/a>/)
  assert.match(messages, /class="dashboard-chat" :href="chatRoute\(chat\)"/)
})

test('first-response averages count a cohort no ticket list filters, so they are plain text', () => {
  const dashboard = read('tickets/TicketDashboard.vue')
  assert.match(dashboard, /\{ label: 'Avg first response', value: duration\(totals\.first_response_avg\), hint: [^}]*' waiting for a first reply' \},/)
  assert.match(dashboard, /<div v-else class="ticket-kpi"/)
  assert.match(read('tickets/dashboard/DashboardPeople.vue'), /<span>\{\{ duration\(row\.first_response\.avg\) \}\}<\/span>/)
})

test('a business type the user cannot browse is a group without links', () => {
  const groups = read('tickets/dashboard/DashboardGroups.vue')
  const tag = new Function('group', 'return ' + groups.match(/const tag = group => (.*)\n/)[1])
  assert.deepEqual([tag({ linked: true }), tag({ linked: false })], ['a', 'span'])
  assert.match(groups, /const link = \(group, list, row, ticketType\) => group\.linked \? routes\(group, row, ticketType\)\[list\] : undefined/)
  assert.match(groups, /<component :is="tag\(group\)" v-for="kind in group\.types"[^>]*:href="link\(group, 'open', undefined, kind\)"/)
})

test('a custom range ends by the server date once the figures arrive', () => {
  const dashboard = read('tickets/TicketDashboard.vue')
  assert.match(dashboard, /const today = computed\(\(\) => props\.metrics\?\.range\.today \|\| new Date\(\)\.toLocaleDateString\('en-CA'\)\)/)
  assert.match(dashboard, /aria-label="To" :min="range\.start" :max="today"/)
})

test('the range control offers today, 7 days, 30 days and custom dates', async () => {
  const { RANGE_OPTIONS } = await import('../src/services/ticketDashboard.js')
  assert.deepEqual(RANGE_OPTIONS.map(([value]) => value), ['today', '7d', '30d', 'custom'])
  const dashboard = read('tickets/TicketDashboard.vue')
  assert.match(dashboard, /v-for="\[value, label\] in RANGE_OPTIONS"[^>]*:aria-pressed="range\.period === value"/)
  assert.equal((dashboard.match(/type="date"/g) || []).length, 2)
})

test('the phone layout stacks every table into cards without a fixed width', () => {
  for (const file of ['tickets/dashboard/DashboardPeople.vue', 'tickets/dashboard/DashboardMessages.vue', 'tickets/dashboard/DashboardTodo.vue']) {
    const source = read(file)
    assert.match(source, /@media \(max-width: 900px\)[\s\S]*\.dashboard-table thead \{ display: none; \}[\s\S]*\.dashboard-table tr \{ display: grid;/, file)
    assert.doesNotMatch(source, /(^|[^-])width: \d{3,}px|min-width: \d{3,}px/m, file)
  }
  assert.match(read('tickets/TicketDashboard.vue'), /@media \(max-width: 900px\)[\s\S]*grid-template-areas: 'todo' 'range' 'kpis' 'rangekpis'/)
})

test('dashboard routes land on the counted rows', async () => {
  const { chatRoute, duration, groupRoutes, inboxRoute, messageLinks, personRoutes } = await import('../src/services/ticketDashboard.js')
  const { ticketFiltersFromRoute } = await import('../src/services/ticketSettings.js')
  const range = { start: '2026-11-27 00:00:00', end: '2026-12-04 00:00:00', overdue_before: '2026-12-01 12:00:00' }
  const routes = personRoutes({ user: '' }, range)
  assert.deepEqual(ticketFiltersFromRoute(routes.overdue), { query: '', ticket_status: '', mine: 0, state: 'Open', assigned_to: '', created_before: range.overdue_before })
  assert.deepEqual(ticketFiltersFromRoute(routes.resolved), { query: '', ticket_status: '', mine: 0, assigned_to: '', resolved_after: range.start, resolved_before: range.end })
  const group = groupRoutes(range, 'Customer', '', 'Complaint')
  assert.deepEqual(ticketFiltersFromRoute(group.open), { query: '', ticket_status: '', mine: 0, state: 'Open', business_type: 'Customer', group: '', ticket_type: 'Complaint' })
  assert.equal(ticketFiltersFromRoute(groupRoutes(range, '').open).unlinked, '1', 'Not linked is the unlinked list')
  assert.equal(inboxRoute({ reply: 'needed', businessType: '', group: undefined }), '#/messages?reply=needed&business_type=none')
  assert.deepEqual(messageLinks({ businessType: 'Customer', group: 'Retail' }).map(link => link.route), [
    '#/messages?reply=needed&business_type=Customer&group=Retail', '#/messages?reply=waiting&business_type=Customer&group=Retail',
    '#/messages?tab=unread&business_type=Customer&group=Retail', '#/messages?tab=unread&business_type=Customer&group=Retail'])
  assert.equal(chatRoute({ kind: 'contact', contact: 'RELAY-CON-1' }), '#/messages?contact=RELAY-CON-1')
  assert.equal(chatRoute({ kind: 'business', doctype: 'Customer', record: 'C 1' }), '#/messages?business_doctype=Customer&business_name=C+1')
  assert.deepEqual([duration(null), duration(30), duration(1500), duration(5400), duration(172800)], ['—', '1 min', '25 min', '1.5 h', '2 d'])
})

test('the to-do board links every number to the list it counts, overdue in red, and keeps the assignee table for managers', async () => {
  const { todoRoutes } = await import('../src/services/ticketDashboard.js')
  const todo = { overdue_before: '2026-12-02 15:00:00', today: { start: '2026-12-03 00:00:00', end: '2026-12-04 00:00:00' } }
  const routes = todoRoutes({ ticket_type: 'Complaint' }, todo)
  assert.equal(routes.open, '#/tickets?state=Open&ticket_type=Complaint')
  assert.equal(routes.overdue, '#/tickets?state=Open&ticket_type=Complaint&created_before=2026-12-02+15%3A00%3A00')
  assert.equal(routes.created, '#/tickets?ticket_type=Complaint&created_after=2026-12-03+00%3A00%3A00&created_before=2026-12-04+00%3A00%3A00')
  assert.equal(routes.closed, '#/tickets?ticket_type=Complaint&resolved_after=2026-12-03+00%3A00%3A00&resolved_before=2026-12-04+00%3A00%3A00')
  assert.equal(todoRoutes({ ticket_type: '' }, todo).open, '#/tickets?state=Open&ticket_type=', 'No type is a filter of its own')
  assert.equal(todoRoutes({ mine: 1 }, todo).overdue, '#/tickets?mine=1&state=Open&created_before=2026-12-02+15%3A00%3A00')
  const board = read('tickets/dashboard/DashboardTodo.vue')
  assert.match(board, /<Badge :label="card\.label" :theme="card\.theme" \/>/)
  assert.match(board, /theme: ticketColour\(type\)/)
  for (const list of ['open', 'overdue', 'created', 'closed']) assert.match(board, new RegExp(`:href="card\\.routes\\.${list}"`), list)
  assert.match(board, /class="dashboard-todo__overdue" :class="\{ 'dashboard-alert': card\.overdue \}"/)
  assert.match(board, /\.dashboard-alert, \.dashboard-alert strong \{ color: var\(--ink-red-4/)
  assert.match(board, /<table v-if="todo\.manager && assignees\.length"/)
  assert.match(board, /:href="mine\.open"[\s\S]*:href="mine\.overdue"/)
  const dashboard = read('tickets/TicketDashboard.vue')
  assert.match(dashboard, /grid-template-areas: 'todo todo' 'range range'/, 'The board sits at the top')
  const workspace = read('TicketsWorkspace.vue')
  assert.match(workspace, /coreApi\('ticket_dashboard\.todo'\)/)
  assert.match(workspace, /Promise\.all\(\[loadCounts\(\), loadMetrics\(\), loadTodo\(\)\]\)/, 'Ticket events refresh the board')
})
