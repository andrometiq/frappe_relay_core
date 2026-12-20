import test from 'node:test'
import assert from 'node:assert/strict'
import { navAllowed } from '../src/services/navigation.js'
import { activeMobileTab, contactInfoRoute, isContactInfoRoute, splitMobileNav } from '../src/services/mobileNav.js'
import { mediumChips } from '../src/services/enabledChannels.js'

const navigation = [
  { name: 'Messages' }, { name: 'Contacts' }, { name: 'Tickets' }, { name: 'Skills', configure: true },
  { name: 'WhatsApp', channel: 'WhatsApp' }, { name: 'Teams', teams: true }, { name: 'Settings', configure: true },
]
const names = items => items.map(item => item.name)

test('the tab bar shows Inbox, Tickets and Templates and More keeps the other allowed pages', () => {
  const admin = { configure: true, teams: true, enabled_channels: ['WhatsApp'] }
  const { tabs, more } = splitMobileNav(navigation.filter(item => navAllowed(item, admin)))
  assert.deepEqual(names(tabs), ['Messages', 'Tickets', 'WhatsApp'])
  assert.deepEqual(tabs.map(tab => tab.label), ['Inbox', 'Tickets', 'Templates'])
  assert.equal(tabs[2].section, 'templates')
  assert.deepEqual(names(more), ['Contacts', 'Skills', 'Teams', 'Settings'])
})

test('the tab bar uses the same gating as the rail', () => {
  const user = { configure: false, teams: false, enabled_channels: [] }
  const { tabs, more } = splitMobileNav(navigation.filter(item => navAllowed(item, user)))
  assert.deepEqual(names(tabs), ['Messages', 'Tickets'])
  assert.deepEqual(names(more), ['Contacts'])
})

test('Templates tab hides when the templates WhatsApp section is disabled', () => {
  const admin = { configure: true, teams: true, enabled_channels: ['WhatsApp'] }
  const items = navigation.filter(item => navAllowed(item, admin))
  const withoutTemplates = splitMobileNav(items, [{ name: 'campaigns', label: 'Bulk campaigns' }])
  assert.deepEqual(names(withoutTemplates.tabs), ['Messages', 'Tickets'])
  const withTemplates = splitMobileNav(items, [{ name: 'templates', label: 'Templates' }, { name: 'campaigns', label: 'Bulk campaigns' }])
  assert.deepEqual(names(withTemplates.tabs), ['Messages', 'Tickets', 'WhatsApp'])
})

test('Templates lights only on its own section; other WhatsApp sections and More pages light More', () => {
  const { tabs } = splitMobileNav(navigation)
  assert.equal(activeMobileTab(tabs, 'WhatsApp', 'templates'), 'WhatsApp')
  for (const section of ['campaigns', 'forms', 'billing', 'account']) assert.equal(activeMobileTab(tabs, 'WhatsApp', section), 'More')
  assert.equal(activeMobileTab(tabs, 'Messages', ''), 'Messages')
  assert.equal(activeMobileTab(tabs, 'Contacts', ''), 'More')
})

test('when Channels is present, mobile tab bar shows Inbox, Tickets and Channels and lights Channels on Channels or WhatsApp', () => {
  const withChannels = [...navigation, { name: 'Channels', label: 'Channels', icon: 'radio' }]
  const admin = { configure: true, teams: true, enabled_channels: ['WhatsApp'] }
  const { tabs, more } = splitMobileNav(withChannels.filter(item => navAllowed(item, admin)), [{ name: 'templates' }, { name: 'campaigns' }])
  assert.deepEqual(names(tabs), ['Messages', 'Tickets', 'Channels'])
  assert.deepEqual(tabs.map(tab => tab.label), ['Inbox', 'Tickets', 'Channels'])
  assert.equal(tabs[2].icon, 'radio')
  assert.deepEqual(names(more), ['Contacts', 'Skills', 'Teams', 'Settings'])
  assert.equal(activeMobileTab(tabs, 'Channels', ''), 'Channels')
  assert.equal(activeMobileTab(tabs, 'WhatsApp', 'templates'), 'Channels')
  assert.equal(activeMobileTab(tabs, 'WhatsApp', 'campaigns'), 'Channels')
  assert.equal(activeMobileTab(tabs, 'Contacts', ''), 'More')
})

test('contact info is the chat route with info=1', () => {
  const route = contactInfoRoute('#/messages?contact=RELAY-CON-1')
  assert.equal(route, '#/messages?contact=RELAY-CON-1&info=1')
  assert.equal(isContactInfoRoute(route), true)
  assert.equal(isContactInfoRoute('#/messages?contact=RELAY-CON-1'), false)
  assert.equal(contactInfoRoute(route), route)
})

test('channel chips keep switched-off providers visible but disabled', () => {
  assert.deepEqual(mediumChips({ enabled_channels: ['WhatsApp'] }), [
    { value: 'WhatsApp', label: 'WhatsApp', enabled: true },
    { value: 'Email', label: 'Email', enabled: false },
    { value: 'Telegram', label: 'Telegram', enabled: false },
  ])
  assert.deepEqual(mediumChips({ enabled_channels: ['WhatsApp', 'Telegram', 'Email'] }).map(chip => [chip.value, chip.enabled]),
    [['all', true], ['WhatsApp', true], ['Email', true], ['Telegram', true]])
})
