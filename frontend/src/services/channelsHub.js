// Unified multi-channel catalog, route parsing, and channel metrics helpers.
// Safe fallbacks ensure older capability payloads and minimal test mocks always resolve all 5 channels.

export const DEFAULT_SUPPORTED_CHANNELS = ['WhatsApp', 'Email', 'Telegram', 'Messenger', 'Instagram']

export const METRIC_RANGES = [
  { value: 7, label: '7d' },
  { value: 30, label: '30d' },
  { value: 90, label: '90d' },
]

// Verified Lucide icon names exported by frontend/src/ui/RelayIcon.vue
const VERIFIED_ICONS = new Set([
  'message-circle', 'mail', 'send', 'message-square', 'camera', 'phone', 'radio', 'globe', 'at-sign', 'inbox',
])

export const CHANNEL_META = {
  WhatsApp: {
    name: 'WhatsApp',
    key: 'whatsapp',
    label: 'WhatsApp',
    shortLabel: 'WhatsApp',
    subtitle: 'Meta Cloud API · Embedded Signup',
    icon: 'message-circle',
    tone: 'wa',
    description: 'Official WhatsApp Business numbers with templates, bulk campaigns, Meta flows, and billing.',
    capabilityTags: ['Embedded Signup', 'Templates', 'Campaigns', 'Forms'],
    settingsTab: 'whatsapp',
    metaChannel: false,
  },
  Email: {
    name: 'Email',
    key: 'email',
    label: 'Email',
    shortLabel: 'Email',
    subtitle: 'OAuth / SMTP & IMAP',
    icon: 'mail',
    tone: 'email',
    description: 'Connect shared mailboxes with automatic thread grouping and full attachment support.',
    capabilityTags: ['OAuth / SMTP', 'Shared Mailboxes', 'Thread Grouping'],
    settingsTab: 'email',
    metaChannel: false,
  },
  Telegram: {
    name: 'Telegram',
    key: 'telegram',
    label: 'Telegram',
    shortLabel: 'Telegram',
    subtitle: 'BotFather Webhook API',
    icon: 'send',
    tone: 'tg',
    description: 'Attach Telegram bots for instant direct and group customer messaging.',
    capabilityTags: ['BotFather Setup', 'Direct & Groups', 'Rich Media'],
    settingsTab: 'telegram',
    metaChannel: false,
  },
  Messenger: {
    name: 'Messenger',
    key: 'messenger',
    label: 'Facebook Messenger',
    shortLabel: 'Messenger',
    subtitle: 'Meta Page OAuth',
    icon: 'message-square',
    tone: 'messenger',
    description: 'Connect Facebook Pages to handle Messenger customer conversations in Relay.',
    capabilityTags: ['24h + 7d Human Agent', 'DMs & Media'],
    settingsTab: 'messenger',
    metaChannel: true,
    oauthLabel: 'Connect Facebook Page',
    metaGuide: [
      'A Facebook Page linked to your Meta Business Portfolio with admin access.',
      'Meta Page Messaging permissions granted during Meta OAuth connect via Relay Hub.',
      'Supports 24-hour standard replies plus 7-day Human Agent follow-ups and media attachments.',
    ],
  },
  Instagram: {
    name: 'Instagram',
    key: 'instagram',
    label: 'Instagram DM',
    shortLabel: 'Instagram',
    subtitle: 'Meta Instagram Professional',
    icon: 'camera',
    tone: 'instagram',
    description: 'Connect Instagram Professional accounts for direct messages and story replies.',
    capabilityTags: ['24h + 7d Human Agent', 'DMs & Story Replies'],
    settingsTab: 'instagram',
    metaChannel: true,
    oauthLabel: 'Connect Instagram Account',
    metaGuide: [
      'An Instagram Professional (Business or Creator) account linked to a Facebook Page.',
      'Connected message access enabled under Instagram Settings -> Messages and story replies.',
      'Supports 24-hour standard replies, 7-day Human Agent follow-ups, DMs, and story replies.',
    ],
  },
}

const KEY_TO_NAME = Object.fromEntries(Object.values(CHANNEL_META).map(item => [item.key, item.name]))

export function channelMeta(nameOrKey) {
  if (!nameOrKey) return null
  if (CHANNEL_META[nameOrKey]) return CHANNEL_META[nameOrKey]
  const key = String(nameOrKey).toLowerCase().trim()
  const canonical = KEY_TO_NAME[key]
  if (canonical) return CHANNEL_META[canonical]
  return {
    name: String(nameOrKey),
    key,
    label: String(nameOrKey),
    shortLabel: String(nameOrKey),
    subtitle: 'Channel',
    icon: 'radio',
    tone: 'default',
    description: '',
    capabilityTags: [],
    settingsTab: key,
    metaChannel: false,
  }
}

function safeIcon(candidate, fallback) {
  return candidate && VERIFIED_ICONS.has(candidate) ? candidate : fallback
}

function normalizeEntry(raw, capabilities) {
  const meta = channelMeta(raw?.name || raw)
  const enabled = capabilities?.enabled_channels || []
  const waNumbers = capabilities?.whatsapp_numbers || []
  const hasRawObject = raw && typeof raw === 'object'

  const accounts = hasRawObject && Array.isArray(raw.accounts)
    ? raw.accounts
    : (meta.name === 'WhatsApp' ? waNumbers : [])
  const connected = hasRawObject && typeof raw.connected === 'boolean'
    ? raw.connected
    : (accounts.length > 0 || enabled.includes(meta.name))
  const accountCount = hasRawObject && Number.isFinite(Number(raw.account_count))
    ? Number(raw.account_count)
    : (accounts.length || (connected ? 1 : 0))

  return {
    ...meta,
    label: (hasRawObject && raw.label) || meta.label,
    icon: safeIcon(hasRawObject ? raw.icon : '', meta.icon),
    connected,
    account_count: accountCount,
    accounts,
    configurable: hasRawObject && typeof raw.configurable === 'boolean' ? raw.configurable : true,
    adapter_ready: hasRawObject && typeof raw.adapter_ready === 'boolean' ? raw.adapter_ready : true,
    features: (hasRawObject && raw.features) || capabilities?.channels?.[meta.name] || {},
  }
}

export function resolveChannelCatalog(capabilities) {
  const supported = Array.isArray(capabilities?.supported_channels) && capabilities.supported_channels.length
    ? capabilities.supported_channels
    : DEFAULT_SUPPORTED_CHANNELS
  const rawCatalog = Array.isArray(capabilities?.channel_catalog) ? capabilities.channel_catalog : []
  const byName = new Map()

  for (const row of rawCatalog) {
    if (!row?.name) continue
    const normalized = normalizeEntry(row, capabilities)
    byName.set(normalized.name, normalized)
  }

  const ordered = []
  const seen = new Set()
  for (const name of supported) {
    const entry = byName.get(name) || normalizeEntry(name, capabilities)
    ordered.push(entry)
    seen.add(entry.name)
  }
  for (const entry of byName.values()) {
    if (!seen.has(entry.name)) ordered.push(entry)
  }
  return ordered
}

export function channelStatusBadge(entry) {
  if (!entry) return { label: 'Not connected', theme: 'gray' }
  if (entry.connected) {
    return {
      label: entry.account_count > 1 ? `${entry.account_count} connected` : 'Connected',
      theme: 'green',
    }
  }
  if (entry.metaChannel) {
    return { label: 'Ready for Meta Connect', theme: 'blue' }
  }
  return { label: 'Not connected', theme: 'gray' }
}

export function parseChannelsRoute(hash = '') {
  const raw = String(hash || '')
  const [rawPath, queryString = ''] = raw.replace(/^#/, '').split('?')
  const path = (rawPath || '').toLowerCase()
  const params = new URLSearchParams(queryString)
  const tab = (params.get('tab') || '').toLowerCase()
  const channelParam = (params.get('channel') || '').toLowerCase()

  if (path === '/whatsapp') {
    return {
      view: 'channel',
      channel: 'whatsapp',
      tab: tab || 'templates',
      legacy: true,
    }
  }

  if (channelParam && KEY_TO_NAME[channelParam]) {
    return {
      view: 'channel',
      channel: channelParam,
      tab: tab || (channelParam === 'whatsapp' ? 'account' : ''),
      legacy: false,
    }
  }

  if (tab === 'metrics') {
    return {
      view: 'metrics',
      channel: '',
      tab: 'metrics',
      legacy: false,
    }
  }

  return {
    view: 'overview',
    channel: '',
    tab: 'overview',
    legacy: false,
  }
}

export function channelsRoute({ channel = '', tab = '' } = {}) {
  const params = new URLSearchParams()
  if (channel) params.set('channel', String(channel).toLowerCase())
  if (tab && tab !== 'overview') params.set('tab', String(tab).toLowerCase())
  const query = params.toString()
  return '#/channels' + (query ? '?' + query : '')
}

export function formatMetricCount(value) {
  const num = Number(value)
  return Number.isFinite(num) ? Math.max(0, Math.round(num)).toLocaleString('en-US') : '0'
}

export function formatReplyRate(rate, received = 0, replied = 0) {
  const recv = Number(received) || 0
  if (recv <= 0) return '—'
  if (rate === null || rate === undefined || rate === '') {
    return `${Math.min(100, Math.round(((Number(replied) || 0) / recv) * 100))}%`
  }
  const num = Number(rate)
  if (!Number.isFinite(num)) return '—'
  const rep = Number(replied) || 0
  const pct = num > 0 && num <= 1 && rep > 0 && Math.abs(num - rep / recv) < 0.02 ? num * 100 : num
  return `${Math.max(0, Math.min(100, Math.round(pct)))}%`
}

export function normalizeChannelMetrics(payload, capabilities, fallbackDays = 30) {
  const catalog = resolveChannelCatalog(capabilities)
  const payloadChannels = Array.isArray(payload?.channels) ? payload.channels : []
  const byName = new Map()
  for (const row of payloadChannels) {
    if (!row?.channel) continue
    byName.set(row.channel, row)
  }

  const channels = catalog.map(entry => {
    const row = byName.get(entry.name) || {}
    const received = Number(row.received) || 0
    const replied = Number(row.replied) || 0
    const unreplied = Number(row.unreplied) || 0
    const openChats = Number(row.open_chats) || 0
    const unreadChats = Number(row.unread_chats) || 0
    const connected = typeof row.connected === 'boolean' ? row.connected : entry.connected
    const accounts = Number.isFinite(Number(row.accounts)) ? Number(row.accounts) : entry.account_count
    const status = channelStatusBadge({ ...entry, connected, account_count: accounts })

    return {
      channel: entry.name,
      key: entry.key,
      label: row.label || entry.label,
      shortLabel: entry.shortLabel,
      icon: entry.icon,
      tone: entry.tone,
      connected,
      accounts,
      status,
      received,
      replied,
      unreplied,
      open_chats: openChats,
      unread_chats: unreadChats,
      reply_rate: row.reply_rate ?? (received > 0 ? Math.round((replied / received) * 100) : null),
      replyRateText: formatReplyRate(row.reply_rate, received, replied),
    }
  })

  const rawTotals = payload?.totals || {}
  const sum = key => channels.reduce((acc, row) => acc + (Number(row[key]) || 0), 0)
  const totals = {
    received: Number.isFinite(Number(rawTotals.received)) ? Number(rawTotals.received) : sum('received'),
    replied: Number.isFinite(Number(rawTotals.replied)) ? Number(rawTotals.replied) : sum('replied'),
    unreplied: Number.isFinite(Number(rawTotals.unreplied)) ? Number(rawTotals.unreplied) : sum('unreplied'),
    open_chats: Number.isFinite(Number(rawTotals.open_chats)) ? Number(rawTotals.open_chats) : sum('open_chats'),
    unread_chats: Number.isFinite(Number(rawTotals.unread_chats)) ? Number(rawTotals.unread_chats) : sum('unread_chats'),
    connected_channels: Number.isFinite(Number(rawTotals.connected_channels))
      ? Number(rawTotals.connected_channels)
      : channels.filter(row => row.connected).length,
  }

  return {
    days: Number(payload?.days) || fallbackDays,
    from_date: payload?.from_date || '',
    to_date: payload?.to_date || '',
    totals,
    channels,
  }
}
