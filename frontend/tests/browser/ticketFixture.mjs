// A made-up ticket desk for browser tests: it answers the Relay API from memory and keeps what the screen changes.
const minutesAgo = (now, minutes) => {
  const date = new Date(now - minutes * 60000), pad = value => String(value).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}
const ME = 'asha@example.invalid'
const PEOPLE = { [ME]: 'Asha Verma', 'bala@example.invalid': 'Bala Kumaran', 'chitra@example.invalid': 'Chitra Devi Ramanathan Subramaniam',
  'dev@example.invalid': 'Dev Anand', Administrator: 'Administrator' }
const SETTINGS = {
  can_manage: true, status_types: ['Open', 'Closed'], reopen_days: 3, agents_take: true, can_create_tags: true,
  statuses: [['Open', 'Open', 'blue'], ['Waiting for customer', 'Open', 'gray'], ['In progress', 'Open', 'green'], ['Closed', 'Closed', 'gray']]
    .map(([label, state, colour], index) => ({ name: label, label, state, colour, sort_order: index, tickets: 3 })),
  types: [['Delivery', 'blue'], ['Payment', 'green'], ['Return', 'red'], ['Order change', 'gray']].map(([label, colour], index) => ({ name: label, label, colour, sort_order: index, tickets: 2, description: index ? '' : 'Parcels, cartons and lorries', fallback: index === 3 ? 1 : 0 })),
  tags: [['Big customer', 'green'], ['North', 'blue'], ['Old stock', 'gray', 0], ['Transport', 'gray'], ['Urgent', 'red']].map(([label, colour, enabled = 1]) => ({ name: label, label, colour, enabled, tickets: 1 })),
}
// What the AI wrote on a ticket, by its place in the list: need, facts and tags.
const PROBLEMS = { 0: ['Find the 2 missing cartons and tell Meena before Saturday.', [['6 of 8 cartons arrived, the driver signed for 6'], ['The transporter says all 8 were loaded'], ['Bala Kumaran is asking the godown', true]], ['Transport', 'Urgent', 'Big customer', 'North']],
  1: ['பார்சல் எங்கே இருக்கிறது என்று பார்த்து இன்று பதில் சொல்லுங்கள்.', [['போன வாரம் ஆர்டர் செய்தார்']], ['Transport']] }
// [subject, customer, person, type, status, owner, minutes old, business type, state, brief, messages [in|out, text, minutes ago]]
const SEEDS = [
  ['Two cartons missing from invoice 1182', 'Lotus Trade House', 'Meena Prabhu', 'Delivery', 'Open', ME, 42, 'Customer', 'Tamil Nadu',
    'The customer received 6 of 8 cartons for invoice 1182. The transporter says all 8 were loaded. They need the last two before Saturday.',
    [['in', 'Good morning. We got only 6 cartons today, invoice 1182 says 8.', 42], ['in', 'Can you check with the transport please? We need them before Saturday.', 41],
      ['out', 'Good morning Meena. I am checking with the transporter now.', 30], ['in', 'Thank you. Here is the LR copy. The driver signed for 6 only.', 12]]],
  ['பார்சல் இன்னும் வரவில்லை, எப்போது கிடைக்கும் என்று சொல்லுங்கள்', 'ஸ்ரீ முருகன் டெக்ஸ்டைல்ஸ், திருப்பூர்', 'முருகேசன்', 'Delivery', 'Open', '', 95, 'Customer', 'Tamil Nadu', '',
    [['in', 'வணக்கம். போன வாரம் ஆர்டர் செய்த பார்சல் இன்னும் வரவில்லை. எப்போது கிடைக்கும் என்று சொல்லுங்கள்.', 95]]],
  ['Credit note for the October return is not in our ledger', 'Northstar Trading and General Merchandise Wholesale Distributors Private Limited', 'Venkatasubramanian Krishnamoorthy', 'Payment', 'Waiting for customer', ME, 1700, 'Customer', 'Karnataka',
    'The October return is booked, the credit note is missing in their ledger copy.', [['in', 'Our ledger does not show the credit note for the October return.', 1700], ['out', 'I have sent the credit note again. Please check and confirm.', 1500]]],
  ['Change the size set in order 2207 to 80-100', 'Ravi Garments', 'Ravi', 'Order change', 'In progress', 'bala@example.invalid', 260, 'Customer', 'Kerala', 'Swap 75 cm for 80 cm in all three colours.', [['in', 'Please change order 2207, we need 80 to 100 only.', 260]]],
  ['Yarn delivery moved to next week', 'Kaveri Spinners', '', 'Delivery', 'Open', ME, 4400, 'Supplier', '', 'Call the mill and confirm the new date for 40s combed yarn.', []],
  ['Wrong colour in the last parcel', 'Sunrise Apparels', 'Farida', 'Return', 'Open', 'chitra@example.invalid', 3100, 'Customer', 'Gujarat', '', [['in', 'We ordered navy, black came.', 3100]]],
  ['Need the GST invoice copy again', 'Blue Hill Stores', 'Joseph', '', 'Open', '', 180, 'Customer', 'Kerala', '', [['in', 'Please send the GST invoice copy again.', 180]]],
  ['Payment of 48,200 made, please confirm', 'Green Leaf Mart', 'Sunita', 'Payment', 'Open', '', 320, 'Customer', 'Maharashtra', '', [['in', 'Payment made today, please confirm.', 320]]],
  ['Return pickup is pending for 4 days', 'Coastal Hosiery', 'Imran', 'Return', 'In progress', ME, 5900, 'Customer', 'Gujarat', 'Pickup was booked, nobody came.', [['in', 'Nobody came for the pickup.', 5900], ['out', 'I am sorry. I will book it again for tomorrow.', 5800]]],
  ['New shop address for deliveries', 'Star Knit Wear', 'Latha', 'Order change', 'Closed', 'dev@example.invalid', 8000, 'Customer', 'Tamil Nadu', 'Address updated.', [['in', 'We moved to a new shop.', 8000]]],
  ['Price of thermal set for 50 pieces', 'Hill View Traders', 'Tenzin', '', 'Closed', ME, 9000, 'Customer', 'Sikkim', '', [['in', 'What is the price for 50 sets?', 9000]]],
]

export function ticketDesk({ now = Date.now(), empty = false, ai = true, windowOpen = true, provider = 'WhatsApp', canManage = true, canEdit = true, canAssign = true } = {}) {
  const calls = [], comments = new Map(), hours = { WhatsApp: 24, Instagram: 24, Messenger: 24 }[provider] || 0
  let serial = 0, failure = null
  const message = ([direction, content, age]) => ({ message: 'RELAY-MSG-' + String(++serial).padStart(10, '0'), channel: 'RELAY-CH-0000000001',
    content, direction: direction === 'in' ? 'Incoming' : 'Outgoing', creation: minutesAgo(now, age) })
  const settings = structuredClone({ ...SETTINGS, can_manage: canManage })
  const tagOf = label => { const { name, colour } = settings.tags.find(tag => tag.label === label); return { name, label, colour } }
  const files = new Map()
  const tickets = (empty ? [] : SEEDS).map(([subject, customer, person, ticket_type, ticket_status, assigned_to, age, business_doctype, state, brief, messages], index) => {
    const contact = messages.length ? 'RELAY-CON-' + String(index + 1).padStart(10, '0') : null
    return { name: 'TKT-' + String(1042 - index).padStart(5, '0'), subject, brief, ticket_type, ticket_status, assigned_to, owner: 'Administrator', creation: minutesAgo(now, age),
      modified: minutesAgo(now, Math.min(age, 12)), history: [], business_doctype, business_name: customer, business_title: customer, contact_title: person, contact, state,
      messages: messages.map(row => ({ ...message(row), contact })), need: PROBLEMS[index]?.[0] || '', facts: (PROBLEMS[index]?.[1] || []).map(([text, note = false]) => ({ text, note })), tags: (PROBLEMS[index]?.[2] || []).map(tagOf), came_from: null, ai_disabled: index !== 1, conversation_key: contact ? 'key-' + index : null, company: contact ? 'Example Company' : null }
  })
  if (tickets.length) {
    // The last message of the first ticket is a photo with a text, and a chat with two open tickets has one message that fits neither.
    Object.assign(tickets[0].messages.at(-1), { message_type: 'photo' }); files.set(tickets[0].messages.at(-1).message, 'LR-copy.jpg')
    Object.assign(tickets[6].messages[0], { unmatched: true })
    for (const field of ['contact', 'contact_title', 'business_name', 'business_title']) tickets[7][field] = tickets[6][field]
    for (const row of tickets[7].messages) row.contact = tickets[6].contact
    comments.set(tickets[0].name, [{ name: 'C1', body: 'Responded via text\nGood morning Meena. I am checking with the transporter now.', author: ME, author_name: PEOPLE[ME], creation: minutesAgo(now, 29.9) },
      { name: 'C2', body: '@Bala Kumaran please ask the godown if two cartons stayed back. The same lorry was late for TKT-01035. Not ours: TKT-99999.', author: ME, author_name: PEOPLE[ME], creation: minutesAgo(now, 20) }])
  }
  if (tickets.length) {
    tickets[0].history = [{ field: 'assigned_to', old: '', new: PEOPLE[ME], by: 'bala@example.invalid', by_name: 'Bala Kumaran', reason: '', creation: minutesAgo(now, 35) }]
    tickets[8].history = [{ field: 'ticket_status', old: 'Open', new: 'Closed', by: ME, by_name: PEOPLE[ME], reason: '', creation: minutesAgo(now, 5700) },
      { field: 'ticket_status', old: 'Closed', new: 'Open', by: '', by_name: '', reason: 'Customer wrote again', creation: minutesAgo(now, 4000) }]
    tickets[8].messages.push({ ...message(['in', 'Again nobody came today.', 4000]), contact: tickets[8].contact })
  }
  // The customer's first message after the last answer, as the server works it out.
  const waitingSince = row => {
    if (closed(row) || !row.messages.length) return null
    const answered = row.messages.findLastIndex(entry => entry.direction === 'Outgoing')
    return row.messages.slice(answered + 1)[0]?.creation || null
  }
  const reply = row => closed(row) || !row.messages.length ? '' : waitingSince(row) ? 'needed' : 'waiting'
  const closed = row => row.ticket_status === 'Closed'
  const find = name => tickets.find(row => row.name === name)
  const counted = (rows, field) => [...rows.reduce((map, row) => map.set(row[field] || '', (map.get(row[field] || '') || 0) + 1), new Map())].map(([value, count]) => ({ [field]: value, tickets: count }))
  const listRow = ({ messages, history, ...row }) => ({ ...row, can_take: canEdit && !row.assigned_to && (canManage || settings.agents_take), group_values: { state: row.state }, reply: reply({ ...row, messages }), waiting_since: waitingSince({ ...row, messages }) })
  const change = (row, field, value) => row.history.push({ field, old: row[field] || '', new: value, by: ME, by_name: PEOPLE[ME], reason: '', creation: minutesAgo(Date.now(), 0) })
  function directory(query) {
    const words = (query.query || '').toLowerCase().split(/\s+/).filter(Boolean)
    const rows = tickets.filter(row => words.every(word => (row.name + ' ' + row.subject + ' ' + row.brief).toLowerCase().includes(word))
      && (!query.ticket_status || row.ticket_status === query.ticket_status)
      && (!query.state || query.ticket_status || closed(row) === (query.state === 'Closed'))
      && (!query.contact || row.contact === query.contact) && (query.group === undefined || row.state === query.group) && (!query.reply || reply(row) === query.reply) && (!Number(query.mine) || row.assigned_to === ME) && (query.assigned_to === undefined || row.assigned_to === query.assigned_to)
      && (!query.ticket_type || (query.ticket_type.startsWith('[') ? JSON.parse(query.ticket_type) : [query.ticket_type]).includes(row.ticket_type)) && (!query.tags || JSON.parse(query.tags).every(label => row.tags.some(tag => tag.label === label)))
      && (!query.business_type || row.business_doctype === query.business_type) && (!Number(query.mentioned) || row.name === tickets[3]?.name))
      .sort((a, b) => query.reply === 'needed' ? waitingSince(a).localeCompare(waitingSince(b)) : b.creation.localeCompare(a.creation))
    return { items: rows.map(listRow), next: null, group_fields: query.business_type === 'Customer' ? [{ fieldname: 'state', label: 'State' }] : [] }
  }
  function tabCounts(query) {
    const shown = values => directory({ state: 'Open', ...query, ...values }).items.length, own = { assigned_to: undefined }
    return { needs_reply: shown({ reply: 'needed' }), waiting: shown({ reply: 'waiting' }), mine: shown({ ...own, mine: 1 }), unassigned: shown({ ...own, assigned_to: '' }) }
  }
  function dashboard() {
    const open = tickets.filter(row => !closed(row)), oldest = [...open].sort((a, b) => a.creation.localeCompare(b.creation))[0]
    return { totals: { open: open.length, assigned: open.filter(row => row.assigned_to).length, unassigned: open.filter(row => !row.assigned_to).length, resolved_today: 1, mentioned: open.length ? 1 : 0, needs_reply: open.filter(row => reply(row) === 'needed').length, waiting: open.filter(row => reply(row) === 'waiting').length },
      oldest_open: oldest ? listRow(oldest) : null, statuses: counted(tickets, 'ticket_status'), assignees: counted(open, 'assigned_to'),
      business_types: counted(open, 'business_doctype'), ticket_types: counted(open, 'ticket_type'), recent: open.slice(0, 10).map(listRow) }
  }
  const range = () => ({ period: '7d', start: minutesAgo(now, 7 * 1440), end: minutesAgo(now, 0), today: minutesAgo(now, 0).slice(0, 10), overdue_before: minutesAgo(now, 2880) })
  const work = rows => ({ open: rows.length, overdue: rows.filter(row => row.creation < minutesAgo(now, 2880)).length, oldest_open: rows.length ? listRow(rows.at(-1)) : null })
  const metrics = () => ({ range: range(), totals: { created: 7, resolved: 2, first_response_avg: 1400, first_response_waiting: 1, resolution_avg: 90000 }, people: [], groups: [],
    messages: { totals: { needs_reply: 3, waiting: 2, unread_chats: 1, unread_messages: 4 }, types: [], oldest_needs_reply: [] } })
  function todo() {
    const open = tickets.filter(row => !closed(row))
    return { overdue_before: minutesAgo(now, 2880), overdue_hours: 48, today: { start: minutesAgo(now, 600), end: minutesAgo(now, -800) }, manager: canManage, assignees: [],
      types: SETTINGS.types.map(row => ({ ticket_type: row.name, label: row.label, colour: row.colour, ...work(open.filter(ticket => ticket.ticket_type === row.name)), created_today: 1, closed_today: 0 })),
      mine: work(open.filter(row => row.assigned_to === ME)) }
  }
  const read = ({ name }) => {
    const row = find(name)
    if (!row) throw Error('Ticket was not found')
    const { history, ...ticket } = row
    return { ...ticket, can_take: canEdit && !row.assigned_to && settings.agents_take, linked_drafts: row === tickets[0] ? [{ doctype: 'Delivery Note', name: 'DN-DRAFT-0007', docstatus: 0 }] : [], contact_person: row.contact ? 'Person ' + row.name : null, can_edit: canEdit, can_assign: canAssign,
      ownership_actor: row.ai_disabled ? row.ownership_actor || null : null, ownership_at: row.ownership_at || null, generation: 1,
      can_resume: Boolean(row.conversation_key && row.ai_disabled && !closed(row)), can_take_over: Boolean(row.conversation_key), mentions: row === tickets[3] ? [ME] : row === tickets[0] ? ['bala@example.invalid'] : [] }
  }
  const write = (name, values) => { Object.assign(find(name), values, { modified: minutesAgo(Date.now(), 0) }); return { name } }
  const colleagues = ({ query = '' }) => Object.entries(PEOPLE).filter(([user, label]) => user !== 'Administrator' && label.toLowerCase().includes(query.toLowerCase())).map(([value, label]) => ({ value, label }))
  const addComment = (name, body) => comments.set(name, [...(comments.get(name) || []), { name: 'C' + ++serial, body, author: ME, author_name: PEOPLE[ME], creation: minutesAgo(Date.now(), 0) }])
  const api = {
    'api.capabilities': () => ({  manage: canManage, configure: false, billing: false, ai, skills: false, flows: canManage, enabled_channels: ['WhatsApp'], channels: { WhatsApp: { media: { photo: ['image/jpeg', 'image/png'], document: ['application/pdf'] }, max_media_bytes: { photo: 5e6, document: 1e7 } }, Email: { media: { document: ['*/*'] }, email_threading: true } }, whatsapp_numbers: [], inbox_channels: [], onboarding: { required: false }, max_file_bytes: 1e7 }),
    'ticket_settings.read': () => settings,
    'ticket_settings.save_reopen_days': ({ days }) => Object.assign(settings, { reopen_days: Number(days) }),
    'ticket_settings.save_agents_take': ({ allowed }) => Object.assign(settings, { agents_take: allowed === '1' }),
    'ticket_chat.read': ({ name }) => ({ messages: find(name).messages.map(row => ({ ...row, status: row.direction === 'Outgoing' ? 'Delivered' : 'Received', message_type: row.message_type || 'text',
      author: row.direction === 'Outgoing' ? ME : null, author_name: row.direction === 'Outgoing' ? PEOPLE[ME] : '' })), more: name === tickets[2]?.name, history: find(name).history, waiting_since: waitingSince(find(name)),
      other_tickets: name === tickets[6]?.name ? [{ name: tickets[7].name, subject: tickets[7].subject, ticket_status: 'Open' }] : [] }),
    'ticket_refs.resolve': ({ names }) => ({ items: JSON.parse(names).map(find).filter(Boolean).map(({ name, subject, ticket_status }) => ({ name, subject, ticket_status })) }),
    'ticket_refs.search': ({ query = '', ticket }) => ({ items: tickets.filter(row => row.name !== ticket && (row.name + ' ' + row.subject).toLowerCase().includes(query.toLowerCase())).slice(0, 8)
      .map(({ name, subject, ticket_status }, index) => ({ name, subject, ticket_status, same_customer: index < 1 })) }),
    'business_types.list_types': () => [{ business_doctype: 'Customer', label: 'Customer', enabled: 1 }, { business_doctype: 'Supplier', label: 'Supplier', enabled: 1 }],
    'tickets.directory': directory, 'tickets.dashboard': dashboard, 'tickets.tab_counts': tabCounts, 'tickets.read': read,
    'ticket_dashboard.metrics': metrics, 'ticket_dashboard.todo': todo,
    'tickets.update_status': ({ name, status }) => { change(find(name), 'ticket_status', status); return write(name, { ticket_status: status }) },
    'tickets.assign': ({ name, user }) => { change(find(name), 'assigned_to', PEOPLE[user] || ''); return write(name, { assigned_to: user }) },
    'tickets.update_type': ({ name, ticket_type }) => write(name, { ticket_type }),
    'ticket_problems.update_tags': ({ name, tags }) => {
      const labels = JSON.parse(tags)
      for (const label of labels) if (!settings.tags.some(tag => tag.label === label)) settings.tags.push({ name: label, label, colour: 'gray', enabled: 1, tickets: 0 })
      return write(name, { tags: labels.map(tagOf) })
    },
    'ticket_problems.update_need': ({ name, need, facts }) => write(name, { need, facts: JSON.parse(facts) }),
    'ticket_problems.add_messages': ({ name, messages }) => { for (const row of find(name).messages) if (JSON.parse(messages).includes(row.message)) row.unmatched = false; return { name } },
    'ticket_problems.split': ({ name, messages, subject, ticket_type }) => {
      const from = find(name), moved = from.messages.filter(row => JSON.parse(messages).includes(row.message))
      tickets.unshift({ ...from, name: 'TKT-01101', subject, ticket_type: ticket_type || '', need: '', facts: [], tags: [], brief: '', assigned_to: '', came_from: name, history: [], messages: moved, creation: minutesAgo(Date.now(), 0) })
      from.messages = from.messages.filter(row => !moved.includes(row))
      addComment(name, 'Moved to TKT-01101'); return { name: 'TKT-01101', subject, ticket_status: 'Open' }
    },
    'ticket_settings.save': ({ kind, name, label, ...values }) => {
      const rows = settings[{ status: 'statuses', type: 'types', tag: 'tags' }[kind]], row = rows.find(item => item.name === name)
      row ? Object.assign(row, { label, ...values }) : rows.push({ name: label, label, colour: 'gray', enabled: 1, tickets: 0, ...values })
      return settings
    },
    'attachments.upload': ({ filename }) => ({ name: 'FILE-1', filename, size: 10 }),
    'messaging.send': ({ message: source, kind, data }) => {
      const ticket = tickets.find(row => row.messages.some(item => item.message === source)), sent = { ...message(['out', data.caption || 'Photo', 0]), creation: minutesAgo(Date.now(), 0), message_type: kind, contact: ticket.contact }
      files.set(sent.message, 'bill.png'); ticket.messages.push(sent)
      return { status: 'Submitted', message: sent.message }
    },
    'tickets.take': ({ name }) => {
      if (find(name).assigned_to) throw Error(PEOPLE[find(name).assigned_to] + ' already has this ticket. Only a manager can move it.')
      change(find(name), 'assigned_to', PEOPLE[ME])
      return write(name, { assigned_to: ME })
    },
    'tickets.close_and_release': ({ name }) => { change(find(name), 'ticket_status', 'Closed'); return write(name, { ticket_status: 'Closed', ai_disabled: true }) },
    'tickets.claim': ({ name }) => write(name, { ai_disabled: true, ownership_actor: ME, ownership_at: minutesAgo(Date.now(), 0) }),
    'tickets.resume_ai': ({ name }) => write(name, { ai_disabled: false, ownership_actor: null }),
    'tickets.colleagues': colleagues, 'collaboration.colleagues': colleagues,
    'ticket_tags.comments': ({ name }) => comments.get(name) || [],
    'ticket_tags.add_comment': ({ name, body }) => { addComment(name, body); return comments.get(name) },
    'ticket_responses.options': ({ name }) => ({ provider, channel: 'RELAY-CH-0000000001', label: 'Sales desk', window: { open: windowOpen }, window_hours: hours,
      kinds: [...(windowOpen ? ['text'] : []), ...(provider === 'WhatsApp' ? ['template'] : [])], customer_message: find(name).messages.findLast(row => row.direction === 'Incoming')?.content || '' }),
    'ticket_responses.send': ({ name, kind, data }) => {
      const text = kind === 'text' ? data.text : 'Template ' + data.name
      const sent = message(['out', text, 0]); sent.creation = minutesAgo(Date.now(), 0)
      find(name).messages.push({ ...sent, contact: find(name).contact })
      addComment(name, `Responded via ${kind === 'text' ? 'text' : 'template ' + data.name}\n${text}`)
      return { status: 'Submitted', message: sent.message }
    },
    'whatsapp.execute': () => ({ data: [{ id: 'T1', name: 'order_update', language: 'en', status: 'APPROVED', category: 'UTILITY', components: [{ type: 'BODY', text: 'Hello {{1}}, here is an update on your order {{2}}.' }] }], paging: {} }),
    'ai_reply.availability': () => ({ available: true, reason: '', window_open: windowOpen }),
    'ai_reply.request': ({ ticket, body }) => { addComment(ticket, 'Asked the AI to reply\n' + body); return { name: 'N' + ++serial } },
    'business_groups.directory': () => ({ field: 'state', items: [...new Set(tickets.map(row => row.state).filter(Boolean))].map(value => ({ value, label: value })) }),
    'api.contact_details': () => ({ links: [{ doctype: 'Address', name: 'Main Road Shop' }] }),
    'display.titles': ({ records }) => ({ items: JSON.parse(records).map(({ doctype, name }) => ({ doctype, name, title: PEOPLE[name] || name })) }),
    'user_profiles.cards': ({ users }) => ({ items: JSON.parse(users).map(user => ({ user, full_name: PEOPLE[user] || user, status: 'Available' })) }),
    'user_profiles.start': () => ({}), 'user_profiles.my_profile': () => ({}),
    'api.business_records': () => [{ value: 'Lotus Trade House', label: 'Lotus Trade House' }],
    'tickets.create': values => { const row = { ...tickets[0], ...values, name: 'TKT-01100', business_doctype: values.business_type, business_name: values.business_record, business_title: values.business_record, history: [], contact: null, contact_title: '', messages: [], ticket_status: 'Open', creation: minutesAgo(Date.now(), 0), conversation_key: null, company: null }; tickets.unshift(row); return { name: row.name, subject: row.subject } },
  }
  // One chat of the inbox, the one of the first ticket, with its notes: for the ticket links and "#" in a chat.
  const chatRow = { contact: 'RELAY-CON-0000000001', channel: 'RELAY-CH-0000000001', endpoint: '919000000001' }
  const chatMessages = () => tickets[0].messages.map(row => ({ name: row.message, relay_contact: chatRow.contact, frappe_contact: 'Meena Prabhu', contact_label: 'Meena Prabhu', channel: chatRow.channel, sender_endpoint: chatRow.endpoint,
    content: row.content, direction: row.direction, status: row.direction === 'Incoming' ? 'Received' : 'Read', creation: row.creation, provider_context: { provider }, message_type: 'text', message_data: { kind: 'text', text: row.content } }))
  const chatNotes = [['TKT-01035 had the same lorry. #TKT-01041 waits for it too, TKT-99999 is not ours. <b>Call first</b>', 'Relay AI', 25]].map(([body, author_name, age]) => ({ name: 'N' + ++serial, body, author: 'Administrator', author_name, creation: minutesAgo(now, age), messages: [], mentions: [], files: [] }))
  const named = { name: chatRow.contact, contact: 'Meena Prabhu', display_name: 'Meena Prabhu' }
  Object.assign(api, {
    'inbox.directory': () => ({ items: [{ ...named, unread: 0, latest_preview: 'Thank you. Here is the LR copy.', last_message_at: minutesAgo(now, 12) }] }),
    'api.messages': () => { const items = chatMessages(); return { items, first: items[0].name, last: items.at(-1).name, ingestion_cursor: items.at(-1).name, has_more: false } },
    'api.message_snapshots': ({ contact, names }) => ({ items: contact === chatRow.contact && !names ? chatMessages() : tickets.flatMap(row => row.messages).filter(row => JSON.parse(names).includes(row.message)).map(row => ({ name: row.message, relay_contact: row.contact, content: row.content, direction: row.direction, status: 'Received', creation: row.creation, provider_context: { provider },
      message_type: row.message_type || 'text', message_data: files.has(row.message) ? { kind: row.message_type, caption: row.content, media: { file_name: files.get(row.message) } } : { kind: 'text', text: row.content } })) }), 'api.contact_profile': () => named,
    'conversation_threads.threads': () => ({ items: [{ key: Object.values(chatRow).join('|'), relay_contact: chatRow.contact, contact_label: 'Meena Prabhu', frappe_contact: 'Meena Prabhu', channel: chatRow.channel, provider, channel_label: 'Sales desk', channel_address: '', endpoint: chatRow.endpoint, endpoint_label: '', handle: '',
      last_message: chatMessages().at(-1).name, last_at: minutesAgo(now, 12), last_direction: 'Incoming', preview: 'Thank you. Here is the LR copy.', unread: 0, first_unread: null }] }),
    'api.channel_options': () => ({ items: [{ name: chatRow.channel, channel: provider, enabled: 1, label: 'Sales desk', address: '', is_default: 1 }] }),
    'api.conversation_channels': () => ({ items: [{ value: chatRow.channel, label: provider }] }),
    'collaboration.comments': () => ({ items: chatNotes, more: false }),
    'collaboration.add': values => { chatNotes.push({ name: 'N' + ++serial, body: values.body, author: ME, author_name: PEOPLE[ME], creation: minutesAgo(Date.now(), 0), messages: [], mentions: [], files: [] }); return {} },
    'messaging.reply_window': () => ({ open: windowOpen, remaining_seconds: 3600 }), 'messaging.pending_messages': () => ({ items: [] }), 'messaging.action_snapshots': () => ({ items: [] }),
    'message_reads.cursors': () => ({ readers: [] }), 'inbox.presence': () => ({ users: [] }), 'inbox.read': () => ({ unread: 0, can_assign: true, assignment: {} }),
  })
  return {
    tickets, calls, fail(method, message = 'The server did not answer. Try again.') { failure = method ? { method, message } : null },
    reply(method, values) {
      calls.push({ method, values })
      if (failure?.method === method) throw Error(failure.message)
      if (!api[method]) return undefined
      return api[method](values)
    },
  }
}

// Serve the built UI and the desk on one origin, without a server process. With `live` the page also gets a
// made-up live connection: desk.live(event) sends an event and desk.drop() breaks the line, which the page connects again. `delays` holds answers back by method.
export async function openTicketDesk(page, { dist, desk, hash = '#/tickets', theme = 'light', delays = {}, live = false, origin = 'http://relay.test' }) {
  const { readFile } = await import('node:fs/promises')
  const types = { html: 'text/html', js: 'text/javascript', css: 'text/css', woff2: 'font/woff2', svg: 'image/svg+xml' }
  const unknown = []
  await page.addInitScript(value => { try { localStorage.setItem('theme', value) } catch {} }, theme)
  if (live) await page.routeWebSocket(/\/socket.io\//, socket => {
    let space = ''
    desk.live = event => socket.send('42' + space + JSON.stringify(['relay_changed', event]))
    desk.drop = () => socket.close()
    socket.onMessage(text => {
      if (text === '3') return
      if (text.startsWith('40')) { space = text.slice(2).replace(/,?$/, ','); socket.send('40' + space + JSON.stringify({ sid: 'made-up' })) }
    })
    socket.send('0' + JSON.stringify({ sid: 'made-up', upgrades: [], pingInterval: 60000, pingTimeout: 60000 }))
  })
  await page.context().route(origin + '/**', async route => {
    const url = new URL(route.request().url())
    if (url.pathname.startsWith('/api/method/')) {
      const method = url.pathname.slice('/api/method/'.length).replace(/^relay_core\./, '')
      const values = route.request().method() === 'POST' ? route.request().postDataJSON() || {} : Object.fromEntries(url.searchParams)
      if (delays[method]) await new Promise(resolve => setTimeout(resolve, delays[method]))
      try {
        const result = desk.reply(method, values)
        if (result === undefined) unknown.push(method)
        await route.fulfill({ json: { message: result ?? {} } })
      } catch (error) {
        await route.fulfill({ status: 417, json: { exc_type: 'ValidationError', _server_messages: JSON.stringify([JSON.stringify({ message: error.message })]) } })
      }
      return
    }
    const path = url.pathname === '/relay' ? 'site.html' : url.pathname.replace('/assets/relay_core/relay/', '')
    try {
      let body = await readFile(dist + '/' + path)
      if (path === 'site.html') body = String(body).replace('<div id="app"></div>', `<div id="app" data-user="${ME}" data-csrf="test-token"${live ? ' data-site="relay.test"' : ''}></div>`)
      await route.fulfill({ body, contentType: types[path.split('.').pop()] || 'application/octet-stream' })
    } catch { await route.fulfill({ status: 404, body: '' }) }
  })
  await page.goto(origin + '/relay' + hash)
  return { unknown }
}
