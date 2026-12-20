// Phone tab bar: Inbox, Tickets and Channels get a tab when the user may see them; every other allowed page goes to More.
// Legacy callers without Channels fall back to Templates for WhatsApp.
const TABS = [
  { name: 'Messages', label: 'Inbox', icon: 'inbox' },
  { name: 'Tickets', label: 'Tickets', icon: 'ticket' },
  { name: 'Channels', label: 'Channels', icon: 'radio' },
  { name: 'WhatsApp', label: 'Templates', icon: 'layout', section: 'templates', fallbackFor: 'Channels' },
]

export function splitMobileNav(items, sections) {
  const hasChannels = items.some(item => item.name === 'Channels')
  const tabs = TABS.filter(tab => {
    if (tab.fallbackFor === 'Channels' && hasChannels) return false
    return items.some(item => item.name === tab.name)
      && (!tab.section || !sections || sections.some(section => section.name === tab.section))
  })
  const hiddenFromMore = new Set(TABS.map(tab => tab.name))
  return { tabs, more: items.filter(item => !hiddenFromMore.has(item.name)) }
}

// The highlighted tab: Channels lights on Channels (and on WhatsApp when Channels is the tab);
// a legacy Templates section tab lights only on its own section, so Campaigns, Forms and Billing light More instead.
export function activeMobileTab(tabs, view, section) {
  if (view === 'WhatsApp' && tabs.some(tab => tab.name === 'Channels')) return 'Channels'
  return tabs.find(tab => tab.name === view && (!tab.section || tab.section === section))?.name || 'More'
}

// The contact info page is the open chat route plus info=1, so Back returns to the chat.
export function contactInfoRoute(hash) {
  const [path, query = ''] = hash.split('?')
  const params = new URLSearchParams(query)
  params.set('info', '1')
  return `${path}?${params}`
}

export function isContactInfoRoute(hash) {
  return new URLSearchParams(hash.split('?')[1] || '').get('info') === '1'
}
