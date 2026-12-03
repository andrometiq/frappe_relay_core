// Inbox view (sidebar), tab (All, Unread or Read) and filters: some channels and one customer type or record. Each user keeps them in this browser.
export const NO_RECORD = 'none'
export const TABS = Object.freeze([
  ['all', 'All', 'All chats you can see'],
  ['unread', 'Unread', 'Chats with messages no one has read yet'],
  ['read', 'Read', 'Chats with no unread message'],
])
// Sidebar views: [value, label, icon]. Each narrows the tab's list with a server filter.
export const VIEWS = Object.freeze([
  ['all', 'All chats', 'inbox'],
  ['mine', 'Assigned to me', 'user'],
  ['starred', 'Starred', 'star'],
  ['unlinked', 'Not linked', 'link-2'],
])
export const EMPTY_FILTERS = Object.freeze({ tab: 'all', view: 'all', channels: [], businessType: '', businessName: '', businessLabel: '', reply: '', group: null })
// Reply states the server filters on: the last message is incoming, or it is outgoing and the chat has an open ticket.
export const REPLY_FILTERS = Object.freeze({ needed: 'Needs reply', waiting: 'Waiting on customer' })

const text = value => typeof value === 'string' ? value.slice(0, 140) : ''

export function storageKey(user) {
  return 'relay-inbox-filters:' + (user || 'Guest')
}

// A missing, blocked or damaged store gives the default filters.
export function loadFilters(storage, user) {
  try {
    const saved = JSON.parse(storage.getItem(storageKey(user)) || '{}') || {}
    const businessType = text(saved.businessType)
    const businessName = businessType && businessType !== NO_RECORD ? text(saved.businessName) : ''
    // Not linked was a tab before it became a sidebar view.
    const view = saved.tab === 'unlinked' ? 'unlinked' : VIEWS.some(([value]) => value === saved.view) ? saved.view : 'all'
    return {
      tab: TABS.some(([value]) => value === saved.tab) ? saved.tab : 'all', view,
      channels: Array.isArray(saved.channels) ? saved.channels.filter(name => typeof name === 'string').slice(0, 50) : [],
      businessType, businessName, businessLabel: businessName ? text(saved.businessLabel) || businessName : '',
      reply: REPLY_FILTERS[saved.reply] ? saved.reply : '',
      group: savedGroup(saved.group, businessType),
    }
  } catch {
    return { ...EMPTY_FILTERS, channels: [] }
  }
}

export function saveFilters(storage, user, filters) {
  try { storage.setItem(storageKey(user), JSON.stringify(filters)) } catch { /* Private windows can block storage; filters still apply. */ }
}

// The site channels of one medium from api.capabilities inbox_channels; 'all' gives every channel.
export function channelOptions(capabilities, medium) {
  return (capabilities?.inbox_channels || []).filter(row => medium === 'all' || row.medium === medium)
}

// Request parameters for inbox.directory and queue_counts.read. A saved channel that the medium does not offer is
// left out, and no chosen channel means every channel of the medium.
export function filterParams(filters, options) {
  const offered = new Set(options.map(row => row.name))
  const channels = filters.channels.filter(name => offered.has(name))
  return {
    ...(channels.length ? { channels: JSON.stringify(channels) } : {}),
    ...(filters.businessType ? { business_type: filters.businessType } : {}),
    ...(filters.businessType && filters.businessType !== NO_RECORD && filters.businessName ? { business_name: filters.businessName } : {}),
  }
}

// The reply state and group parameters of the chat-row list and its counts. The record browser takes neither.
export function replyParams(filters) {
  return {
    ...(REPLY_FILTERS[filters.reply] ? { reply: filters.reply } : {}),
    ...(hasGroup(filters) ? { group: filters.group.value } : {}),
  }
}

// A group is { type, value } of the chosen business type's first grouping field; '' is the records without a value.
// It applies only while that business type is chosen, so picking another type drops it.
const hasGroup = filters => Boolean(filters.group) && filters.group.type === filters.businessType && filters.businessType !== NO_RECORD
const savedGroup = (group, businessType) => group && typeof group.value === 'string' && group.type === businessType && businessType !== NO_RECORD
  ? { type: businessType, value: text(group.value) } : null

// inbox.directory parameters for the filters and a sidebar view. Not linked is the no-record business filter, so it replaces a chosen record.
const VIEW_PARAMS = Object.freeze({ mine: { assigned: 'me' }, starred: { starred: 1 } })
export function listParams(filters, options, view) {
  const params = { ...filterParams(filters, options), ...replyParams(filters) }
  if (view !== 'unlinked') return { ...params, ...VIEW_PARAMS[view] }
  const { business_name: _record, group: _group, ...rest } = params
  return { ...rest, business_type: NO_RECORD }
}

// Chips that name each active filter, for the line under the tabs and the filter button count.
export function filterChips(filters, options) {
  const names = options.filter(row => filters.channels.includes(row.name)).map(row => row.label)
  const business = filters.businessType === NO_RECORD ? 'No business record'
    : filters.businessName ? `${filters.businessType}: ${filters.businessLabel || filters.businessName}`
      : filters.businessType ? `Any ${filters.businessType}` : ''
  return [
    ...(names.length ? [{ key: 'channels', label: names.join(', ') }] : []),
    ...(business ? [{ key: 'business', label: business }] : []),
    ...(hasGroup(filters) ? [{ key: 'group', label: 'Group: ' + (filters.group.value || 'Not set') }] : []),
    ...(REPLY_FILTERS[filters.reply] ? [{ key: 'reply', label: REPLY_FILTERS[filters.reply] }] : []),
  ]
}

// Remove one chip's filter; the business filter takes its group with it.
export function withoutFilter(filters, key) {
  if (key === 'channels') return { ...filters, channels: [] }
  if (key === 'reply') return { ...filters, reply: '' }
  if (key === 'group') return { ...filters, group: null }
  return { ...filters, businessType: '', businessName: '', businessLabel: '', group: null }
}

// Filters that a link puts in the inbox hash, such as the dashboard's #/messages?reply=needed&business_type=Customer&group=Retail.
// Returns null when the hash names none; `tab` is the tab to show, and the rest replaces the channel, business, reply and group filters.
export function routeFilters(hash) {
  const params = new URLSearchParams(hash.split('?')[1] || '')
  if (hash.split('?')[0] !== '#/messages' || !['reply', 'tab', 'business_type', 'group'].some(key => params.has(key))) return null
  const businessType = text(params.get('business_type') || '')
  const tab = TABS.some(([value]) => value === params.get('tab')) ? params.get('tab') : 'all'
  return {
    tab,
    filters: { tab, view: 'all', channels: [], businessType, businessName: '', businessLabel: '', reply: REPLY_FILTERS[params.get('reply')] ? params.get('reply') : '',
      group: params.has('group') ? savedGroup({ type: businessType, value: params.get('group') }, businessType) : null },
    hash: '#/messages' + without(params, ['reply', 'tab', 'business_type', 'group']),
  }
}

function without(params, keys) {
  const rest = new URLSearchParams(params)
  for (const key of keys) rest.delete(key)
  return rest.toString() ? '?' + rest.toString() : ''
}

// Remove every filter and keep the tab and view.
export function withoutFilters(filters) {
  return { ...EMPTY_FILTERS, tab: filters.tab, view: filters.view || 'all', channels: [] }
}
