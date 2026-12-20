import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import {
  DEFAULT_SUPPORTED_CHANNELS,
  channelStatusBadge,
  channelsRoute,
  formatMetricCount,
  formatReplyRate,
  normalizeChannelMetrics,
  parseChannelsRoute,
  resolveChannelCatalog,
} from '../src/services/channelsHub.js'
import { settingsSections, settingsTab } from '../src/services/settingsSections.js'
import { activeRailGroup, railGroups, whatsappRoute } from '../src/services/navigation.js'

const read = path => readFileSync(new URL('../src/' + path, import.meta.url), 'utf8')

// Extract every Lucide icon name and alias actually supported by RelayIcon.vue.
function supportedRelayIcons() {
  const src = read('ui/RelayIcon.vue')
  const iconsMatch = src.match(/const icons = \{([^}]+)\}/)?.[1] || ''
  const pascalNames = iconsMatch.split(',').map(s => s.trim()).filter(Boolean)
  const kebabNames = new Set(pascalNames.map(name => name.replace(/([a-z0-9])([A-Z])/g, '$1-$2').toLowerCase()))
  const aliasMatch = src.match(/const aliases = \{([^}]+)\}/)?.[1] || ''
  for (const m of aliasMatch.matchAll(/['"]?([a-z0-9-]+)['"]?\s*:/gi)) kebabNames.add(m[1].toLowerCase())
  return kebabNames
}

test('all 5 channels stay visible in Settings even when enabled_channels is WhatsApp only or empty', () => {
  for (const enabled_channels of [['WhatsApp'], [], ['Email']]) {
    const sections = settingsSections({ manage: true, configure: true, enabled_channels })
    const channelSection = sections.find(section => section.key === 'channels')
    assert.ok(channelSection, 'Channels section must exist in Settings')
    assert.deepEqual(
      channelSection.items.map(item => item.key),
      ['whatsapp', 'email', 'telegram', 'messenger', 'instagram'],
    )
    assert.equal(settingsTab(sections, 'email'), 'email')
    assert.equal(settingsTab(sections, 'telegram'), 'telegram')
    assert.equal(settingsTab(sections, 'messenger'), 'messenger')
    assert.equal(settingsTab(sections, 'instagram'), 'instagram')
  }
})

test('resolveChannelCatalog uses backend channel_catalog and falls back cleanly for minimal capability mocks', () => {
  const fallback = resolveChannelCatalog({
    enabled_channels: ['WhatsApp'],
    whatsapp_numbers: [{ name: 'wa-1', label: 'Main Line', address: '+919999999999' }],
  })
  assert.deepEqual(fallback.map(item => item.name), DEFAULT_SUPPORTED_CHANNELS)
  assert.equal(fallback[0].connected, true)
  assert.equal(fallback[0].account_count, 1)
  assert.equal(fallback[1].connected, false)
  assert.equal(fallback[3].label, 'Facebook Messenger')
  assert.equal(fallback[4].label, 'Instagram DM')
  assert.deepEqual(channelStatusBadge(fallback[0]), { label: 'Connected', theme: 'green' })
  assert.deepEqual(channelStatusBadge(fallback[1]), { label: 'Not connected', theme: 'gray' })
  assert.deepEqual(channelStatusBadge(fallback[3]), { label: 'Ready for Meta Connect', theme: 'blue' })
  assert.deepEqual(channelStatusBadge(fallback[4]), { label: 'Ready for Meta Connect', theme: 'blue' })

  const fromBackend = resolveChannelCatalog({
    supported_channels: ['WhatsApp', 'Email', 'Telegram', 'Messenger', 'Instagram'],
    channel_catalog: [
      { name: 'WhatsApp', label: 'WhatsApp', icon: 'message-circle', connected: true, account_count: 2, accounts: [{ name: 'a' }, { name: 'b' }], configurable: true, adapter_ready: true, features: {} },
      { name: 'Messenger', label: 'Facebook Messenger', icon: 'unsupported-icon-name', connected: true, account_count: 1, accounts: [{ label: 'Acme Page' }], configurable: true, adapter_ready: true, features: {} },
    ],
  })
  assert.equal(fromBackend.length, 5)
  assert.equal(fromBackend[0].account_count, 2)
  assert.deepEqual(channelStatusBadge(fromBackend[0]), { label: '2 connected', theme: 'green' })
  const messenger = fromBackend.find(item => item.name === 'Messenger')
  assert.equal(messenger.connected, true)
  assert.equal(messenger.icon, 'message-square', 'Unknown backend icon falls back to verified Lucide icon')
})

test('#/channels and legacy #/whatsapp routing stay 100% compatible', () => {
  assert.deepEqual(parseChannelsRoute('#/channels'), { view: 'overview', channel: '', tab: 'overview', legacy: false })
  assert.deepEqual(parseChannelsRoute('#/channels?tab=metrics'), { view: 'metrics', channel: '', tab: 'metrics', legacy: false })
  assert.deepEqual(parseChannelsRoute('#/channels?channel=email'), { view: 'channel', channel: 'email', tab: '', legacy: false })
  assert.deepEqual(parseChannelsRoute('#/channels?channel=telegram'), { view: 'channel', channel: 'telegram', tab: '', legacy: false })
  assert.deepEqual(parseChannelsRoute('#/channels?channel=messenger'), { view: 'channel', channel: 'messenger', tab: '', legacy: false })
  assert.deepEqual(parseChannelsRoute('#/channels?channel=instagram'), { view: 'channel', channel: 'instagram', tab: '', legacy: false })
  assert.deepEqual(parseChannelsRoute('#/channels?channel=whatsapp'), { view: 'channel', channel: 'whatsapp', tab: 'account', legacy: false })
  assert.deepEqual(parseChannelsRoute('#/channels?channel=whatsapp&tab=campaigns'), { view: 'channel', channel: 'whatsapp', tab: 'campaigns', legacy: false })

  // Legacy #/whatsapp routes map into WhatsApp sub-view with Templates default
  assert.deepEqual(parseChannelsRoute('#/whatsapp'), { view: 'channel', channel: 'whatsapp', tab: 'templates', legacy: true })
  assert.deepEqual(parseChannelsRoute('#/whatsapp?template=abc123'), { view: 'channel', channel: 'whatsapp', tab: 'templates', legacy: true })
  assert.deepEqual(parseChannelsRoute('#/whatsapp?tab=campaigns'), { view: 'channel', channel: 'whatsapp', tab: 'campaigns', legacy: true })
  assert.deepEqual(parseChannelsRoute('#/whatsapp?tab=forms'), { view: 'channel', channel: 'whatsapp', tab: 'forms', legacy: true })
  assert.deepEqual(parseChannelsRoute('#/whatsapp?tab=billing'), { view: 'channel', channel: 'whatsapp', tab: 'billing', legacy: true })
  assert.deepEqual(parseChannelsRoute('#/whatsapp?tab=account'), { view: 'channel', channel: 'whatsapp', tab: 'account', legacy: true })

  assert.equal(channelsRoute(), '#/channels')
  assert.equal(channelsRoute({ tab: 'metrics' }), '#/channels?tab=metrics')
  assert.equal(channelsRoute({ channel: 'messenger' }), '#/channels?channel=messenger')
  assert.equal(channelsRoute({ channel: 'whatsapp', tab: 'campaigns' }), '#/channels?channel=whatsapp&tab=campaigns')
  assert.equal(whatsappRoute('templates'), '#/whatsapp')
  assert.equal(whatsappRoute('campaigns'), '#/whatsapp?tab=campaigns')

  const groups = railGroups(
    ['Messages', 'Channels', 'WhatsApp'].map(name => ({ name, label: name })),
    [{ name: 'templates' }, { name: 'campaigns' }],
  )
  assert.equal(activeRailGroup(groups, 'Channels', '').name, 'Channels')
  assert.equal(activeRailGroup(groups, 'WhatsApp', 'templates').name, 'Templates')
  assert.equal(activeRailGroup(groups, 'WhatsApp', 'campaigns').name, 'Campaigns')
})

test('ChannelMetricsPanel formatting handles percentages, ratios, zero states, and partial backend fallbacks', () => {
  assert.equal(formatMetricCount(12540), '12,540')
  assert.equal(formatMetricCount(null), '0')
  assert.equal(formatReplyRate(84.6, 100, 85), '85%')
  assert.equal(formatReplyRate(0.75, 40, 30), '75%')
  assert.equal(formatReplyRate(0, 0, 0), '—')
  assert.equal(formatReplyRate(null, 20, 10), '50%')

  const emptyMetrics = normalizeChannelMetrics(null, { enabled_channels: ['WhatsApp'] }, 30)
  assert.equal(emptyMetrics.days, 30)
  assert.equal(emptyMetrics.channels.length, 5)
  assert.deepEqual(emptyMetrics.totals, {
    received: 0,
    replied: 0,
    unreplied: 0,
    open_chats: 0,
    unread_chats: 0,
    connected_channels: 1,
  })
  assert.equal(emptyMetrics.channels[0].replyRateText, '—')

  const fullMetrics = normalizeChannelMetrics({
    days: 7,
    from_date: '2026-12-13',
    to_date: '2026-12-20',
    totals: { received: 120, replied: 96, unreplied: 24, open_chats: 18, unread_chats: 5, connected_channels: 2 },
    channels: [
      { channel: 'WhatsApp', label: 'WhatsApp', connected: true, accounts: 2, received: 100, replied: 82, unreplied: 18, open_chats: 14, unread_chats: 4, reply_rate: 82 },
      { channel: 'Email', label: 'Email', connected: true, accounts: 1, received: 20, replied: 14, unreplied: 6, open_chats: 4, unread_chats: 1, reply_rate: 70 },
    ],
  }, { enabled_channels: ['WhatsApp', 'Email'] }, 7)

  assert.equal(fullMetrics.days, 7)
  assert.equal(fullMetrics.from_date, '2026-12-13')
  assert.equal(fullMetrics.totals.unreplied, 24)
  assert.equal(fullMetrics.channels.length, 5)
  assert.equal(fullMetrics.channels[0].replyRateText, '82%')
  assert.equal(fullMetrics.channels[1].unreplied, 6)
  assert.equal(fullMetrics.channels[3].channel, 'Messenger')
  assert.equal(fullMetrics.channels[3].replyRateText, '—')
})

test('channels hub, settings and onboarding meet design, icon, mobile and zero-emoji standards', () => {
  const validIcons = supportedRelayIcons()
  const files = [
    'components/channels/ChannelsWorkspace.vue',
    'components/channels/ChannelMetricsPanel.vue',
    'components/channels/MetaChannelConnectCard.vue',
    'components/SiteSettings.vue',
    'components/onboarding/OnboardingWorkspace.vue',
  ]
  const emojiPattern = /\p{Extended_Pictographic}/u

  for (const file of files) {
    const src = read(file)
    assert.equal(emojiPattern.test(src), false, `${file} must contain zero Unicode emojis`)
    for (const match of src.matchAll(/<FeatherIcon[^>]*\bname="([a-z0-9-]+)"/g)) {
      assert.ok(validIcons.has(match[1]), `${file} uses unsupported FeatherIcon "${match[1]}"`)
    }
  }

  for (const file of [
    'components/channels/ChannelsWorkspace.vue',
    'components/channels/ChannelMetricsPanel.vue',
    'components/channels/MetaChannelConnectCard.vue',
  ]) {
    const src = read(file)
    assert.doesNotMatch(src, /max-width:\s*768px/, `${file} must never use 768px breakpoint`)
    assert.match(src, /@media\s*\(max-width:\s*820px\)/, `${file} uses 820px mobile breakpoint`)
  }

  const metricsSrc = read('components/channels/ChannelMetricsPanel.vue')
  assert.match(metricsSrc, /coreApi\('channel_metrics\.summary'/)
  assert.match(metricsSrc, /cm-range__pill hit-zone/)
  assert.match(metricsSrc, /cm-mobile-cards/)

  const hubSrc = read('components/channels/ChannelsWorkspace.vue')
  assert.doesNotMatch(hubSrc, /WhatsApp.*·.*account/, 'ChannelsWorkspace never labels the whole workspace "WhatsApp · <account>"')
  assert.match(hubSrc, /<ChannelMetricsPanel/)
  assert.match(hubSrc, /<MetaChannelConnectCard/)
  assert.match(hubSrc, /<EmailAccounts/)
  assert.match(hubSrc, /<TelegramAccounts/)

  const settingsSrc = read('components/SiteSettings.vue')
  assert.match(settingsSrc, /<MetaChannelConnectCard/)
  assert.match(settingsSrc, /tab === 'messenger' \|\| tab === 'instagram'/)
  assert.doesNotMatch(settingsSrc, /available\.items\.filter\(row => channelEnabled/)

  const onboardingSrc = read('components/onboarding/OnboardingWorkspace.vue')
  assert.match(onboardingSrc, /#\/settings\?tab=email/)
  assert.match(onboardingSrc, /#\/settings\?tab=telegram/)
  assert.match(onboardingSrc, /#\/channels\?channel=messenger/)
  assert.match(onboardingSrc, /#\/channels\?channel=instagram/)
})
