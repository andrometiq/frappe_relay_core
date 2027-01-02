<script setup>
import { computed, defineAsyncComponent, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Badge, Button, ErrorMessage, FeatherIcon } from '@relay/ui'
import { coreApi } from '../../services/coreApi'
import { whatsappRoute, whatsappSections } from '../../services/navigation'
import { setupRoute } from '../../services/onboarding'
import {
  channelStatusBadge,
  channelsRoute,
  parseChannelsRoute,
  resolveChannelCatalog,
} from '../../services/channelsHub'
import ChannelMetricsPanel from './ChannelMetricsPanel.vue'
import MetaChannelConnectCard from './MetaChannelConnectCard.vue'
import WhatsAppWorkspace from '../WhatsAppWorkspace.vue'
import WhatsAppAccounts from '../whatsapp/WhatsAppAccounts.vue'

const EmailAccounts = defineAsyncComponent(() => import('../email/EmailAccounts.vue'))
const TelegramAccounts = defineAsyncComponent(() => import('../telegram/TelegramAccounts.vue'))
const CampaignsWorkspace = defineAsyncComponent(() => import('../CampaignsWorkspace.vue'))
const WhatsAppForms = defineAsyncComponent(() => import('../whatsapp/WhatsAppForms.vue'))
const WhatsAppBilling = defineAsyncComponent(() => import('../whatsapp/WhatsAppBilling.vue'))

const capabilities = inject('relayCapabilities', ref({}))
const hash = ref(location.hash)
const subbarTabsEl = ref(null)

function centerActiveSubbarTab() {
  const nav = subbarTabsEl.value
  if (!nav) return
  const active = nav.querySelector('.ch-pill.is-active')
  if (!active) return
  const target = active.offsetLeft - (nav.clientWidth - active.offsetWidth) / 2
  nav.scrollLeft = Math.max(0, target)
}

function readRoute() {
  hash.value = location.hash
}

const route = computed(() => parseChannelsRoute(hash.value))
const catalog = computed(() => resolveChannelCatalog(capabilities.value))
const connectedCount = computed(() => catalog.value.filter(item => item.connected).length)
const activeEntry = computed(() => {
  if (route.value.view !== 'channel') return null
  return catalog.value.find(item => item.key === route.value.channel) || null
})

const waSections = computed(() => whatsappSections(capabilities.value))
const waTabs = computed(() => [
  ...waSections.value,
  { name: 'account', label: 'Accounts', icon: 'phone' },
])
const activeWaTab = computed(() => {
  if (route.value.channel !== 'whatsapp') return 'account'
  const requested = route.value.tab
  if (waTabs.value.some(item => item.name === requested)) return requested
  return route.value.legacy ? (waTabs.value[0]?.name || 'account') : 'account'
})

const waViews = {
  templates: WhatsAppWorkspace,
  campaigns: CampaignsWorkspace,
  forms: WhatsAppForms,
  billing: WhatsAppBilling,
}

const waAccount = ref('')
const waConfigured = ref(null)
const waError = ref('')
let waLoaded = false

async function loadWhatsAppMeta() {
  if (waLoaded) return
  waError.value = ''
  try {
    const [settings, channel] = await Promise.all([
      coreApi('settings.connection'),
      coreApi('whatsapp.connection'),
    ])
    waAccount.value = settings?.account || ''
    waConfigured.value = Boolean(channel?.configured)
    waLoaded = true
  } catch (e) {
    waError.value = e?.message || ''
  }
}

watch(
  () => [route.value.view, route.value.channel, activeWaTab.value],
  ([, ch]) => {
    if (ch === 'whatsapp') loadWhatsAppMeta()
    nextTick(centerActiveSubbarTab)
  },
  { immediate: true },
)

function openOverview() {
  location.hash = channelsRoute()
}

function openMetrics() {
  location.hash = channelsRoute({ tab: 'metrics' })
}

function openChannel(key) {
  if (key === 'whatsapp') {
    location.hash = channelsRoute({ channel: 'whatsapp', tab: 'account' })
    return
  }
  location.hash = channelsRoute({ channel: key })
}

function openWaTab(name) {
  if (name === 'templates' || route.value.legacy) {
    location.hash = whatsappRoute(name)
  } else {
    location.hash = channelsRoute({ channel: 'whatsapp', tab: name })
  }
}

function accountSummary(entry) {
  const list = Array.isArray(entry.accounts) ? entry.accounts : []
  if (list.length) {
    const labels = list.map(row => row.address || row.label || row.name).filter(Boolean)
    if (labels.length) return labels.slice(0, 2).join(', ') + (labels.length > 2 ? ` +${labels.length - 2} more` : '')
  }
  return entry.description
}

const quickAction = computed(() => {
  if (capabilities.value?.configure) {
    return { label: 'Connect WhatsApp', href: setupRoute('number'), icon: 'plus' }
  }
  if (capabilities.value?.manage) {
    return { label: 'Channel settings', href: '#/settings?tab=whatsapp', icon: 'settings' }
  }
  return null
})

onMounted(() => {
  window.addEventListener('hashchange', readRoute)
  nextTick(centerActiveSubbarTab)
})
onBeforeUnmount(() => {
  window.removeEventListener('hashchange', readRoute)
})
</script>

<template>
  <section class="channels-hub" :class="{ 'channel-section': route.channel === 'whatsapp' }" aria-label="Channels workspace">
    <!-- Top Hub Header (Overview & Metrics) -->
    <template v-if="route.view !== 'channel'">
      <header class="ch-header">
        <div class="ch-header__left">
          <span class="ch-header__icon" aria-hidden="true">
            <FeatherIcon name="radio" :size="18" />
          </span>
          <div class="ch-header__title">
            <h2>Channels</h2>
            <p>{{ connectedCount }} of {{ catalog.length }} connected</p>
          </div>
        </div>

        <div class="ch-header__right">
          <nav class="ch-view-tabs" aria-label="Channels views">
            <button
              type="button"
              class="ch-pill hit-zone"
              :aria-current="route.view === 'overview' ? 'page' : undefined"
              :class="{ 'is-active': route.view === 'overview' }"
              @click="openOverview"
            >
              Overview
            </button>
            <button
              type="button"
              class="ch-pill hit-zone"
              :aria-current="route.view === 'metrics' ? 'page' : undefined"
              :class="{ 'is-active': route.view === 'metrics' }"
              @click="openMetrics"
            >
              <FeatherIcon name="chart-column" :size="13" />
              <span>Metrics</span>
            </button>
          </nav>

          <a
            v-if="quickAction"
            :href="quickAction.href"
            class="relay-button relay-button--solid relay-button--sm hit-zone"
          >
            <FeatherIcon :name="quickAction.icon" :size="14" />
            <span>{{ quickAction.label }}</span>
          </a>
        </div>
      </header>

      <div class="ch-scroll">
        <div class="ch-container">
          <!-- Overview: 5-Channel Cards Grid + Live Metrics Panel -->
          <template v-if="route.view === 'overview'">
            <section class="ch-section" aria-label="All channels">
              <div class="ch-grid">
                <article
                  v-for="entry in catalog"
                  :key="entry.name"
                  class="ch-card"
                  :class="['is-' + entry.tone, { 'is-connected': entry.connected }]"
                  tabindex="0"
                  @click="openChannel(entry.key)"
                  @keydown.enter.prevent="openChannel(entry.key)"
                >
                  <div class="ch-card__top">
                    <span class="ch-card__icon" :class="'is-' + entry.tone">
                      <FeatherIcon :name="entry.icon" :size="18" />
                    </span>
                    <Badge
                      class="ch-card__badge"
                      :label="channelStatusBadge(entry).label"
                      :theme="channelStatusBadge(entry).theme"
                    />
                  </div>

                  <div class="ch-card__heading">
                    <h3>{{ entry.label }}</h3>
                    <small>{{ entry.subtitle }}</small>
                  </div>

                  <p class="ch-card__desc">{{ accountSummary(entry) }}</p>

                  <div v-if="entry.capabilityTags?.length" class="ch-card__tags">
                    <span v-for="tag in entry.capabilityTags" :key="tag" class="ch-tag">{{ tag }}</span>
                  </div>

                  <div class="ch-card__foot">
                    <span class="ch-card__cta">
                      <span>{{ entry.connected ? 'Manage channel' : entry.metaChannel ? 'Meta setup' : 'Configure' }}</span>
                      <FeatherIcon name="chevron-right" :size="14" />
                    </span>
                  </div>
                </article>
              </div>
            </section>

            <section class="ch-section" aria-label="Channel performance">
              <ChannelMetricsPanel @select-channel="openChannel" />
            </section>
          </template>

          <!-- Metrics-focused view -->
          <template v-else-if="route.view === 'metrics'">
            <ChannelMetricsPanel @select-channel="openChannel" />
          </template>
        </div>
      </div>
    </template>

    <!-- Channel Sub-View -->
    <template v-else-if="activeEntry">
      <header class="ch-subbar">
        <div class="ch-subbar__nav">
          <button
            type="button"
            class="ch-back hit-zone"
            aria-label="Back to all channels"
            @click="openOverview"
          >
            <FeatherIcon name="arrow-left" :size="15" />
            <span>Channels</span>
          </button>

          <span class="ch-subbar__sep" aria-hidden="true">/</span>

          <div class="ch-subbar__current">
            <span class="ch-subbar__icon" :class="'is-' + activeEntry.tone">
              <FeatherIcon :name="activeEntry.icon" :size="15" />
            </span>
            <strong>{{ activeEntry.label }}</strong>
            <Badge
              class="ch-subbar__badge"
              :label="channelStatusBadge(activeEntry).label"
              :theme="channelStatusBadge(activeEntry).theme"
            />
          </div>
        </div>

        <!-- WhatsApp sub-tabs -->
        <nav v-if="activeEntry.key === 'whatsapp'" ref="subbarTabsEl" class="ch-subbar__tabs" aria-label="WhatsApp sections">
          <button
            v-for="item in waTabs"
            :key="item.name"
            type="button"
            class="ch-pill hit-zone"
            :class="{ 'is-active': activeWaTab === item.name }"
            :aria-current="activeWaTab === item.name ? 'page' : undefined"
            @click="openWaTab(item.name)"
          >
            <FeatherIcon v-if="item.icon" :name="item.icon" :size="13" />
            <span>{{ item.label }}</span>
          </button>
        </nav>

        <!-- Quick channel switcher for non-WhatsApp views -->
        <nav v-else ref="subbarTabsEl" class="ch-subbar__tabs" aria-label="Switch channel">
          <button
            v-for="item in catalog"
            :key="item.key"
            type="button"
            class="ch-pill hit-zone"
            :class="{ 'is-active': item.key === activeEntry.key }"
            :aria-current="item.key === activeEntry.key ? 'page' : undefined"
            @click="openChannel(item.key)"
          >
            <FeatherIcon :name="item.icon" :size="13" />
            <span>{{ item.shortLabel }}</span>
          </button>
        </nav>
      </header>

      <!-- WhatsApp Sub-Views -->
      <template v-if="activeEntry.key === 'whatsapp'">
        <div v-if="activeWaTab === 'account'" class="ch-scroll">
          <div class="ch-container ch-container--narrow">
            <ErrorMessage :message="waError" />
            <section class="settings-card" aria-label="WhatsApp numbers">
              <header>
                <div>
                  <h3>Connected WhatsApp numbers</h3>
                  <p>Numbers linked through Meta Embedded Signup. Messages to these numbers arrive in Relay Inbox.</p>
                </div>
                <a
                  v-if="capabilities.configure"
                  class="relay-button relay-button--solid relay-button--sm hit-zone"
                  :href="setupRoute('number')"
                >
                  <FeatherIcon name="plus" :size="14" />
                  <span>{{ waConfigured ? 'Add number' : 'Connect WhatsApp' }}</span>
                </a>
              </header>
              <div class="settings-card-body">
                <WhatsAppAccounts v-if="waConfigured && capabilities.manage" />
                <p v-else-if="waConfigured" class="text-sm text-ink-gray-6">
                  A Relay manager can view connected WhatsApp number details here.
                </p>
                <p v-else-if="!capabilities.configure" class="text-sm text-ink-gray-6">
                  Relay is being set up. Ask your administrator to connect WhatsApp.
                </p>
                <p v-else class="text-sm text-ink-gray-6">
                  Connect your WhatsApp Business Account via Meta Embedded Signup to start sending and receiving messages.
                </p>
              </div>
            </section>

            <section v-if="waSections.length" class="settings-card" aria-label="WhatsApp tools">
              <header>
                <div>
                  <h3>WhatsApp tools</h3>
                  <p>Manage approved templates, bulk campaigns, Meta forms, and usage billing.</p>
                </div>
              </header>
              <button
                v-for="sec in waSections"
                :key="sec.name"
                type="button"
                class="settings-row ch-tool-row"
                @click="openWaTab(sec.name)"
              >
                <span class="settings-row-icon whatsapp">
                  <FeatherIcon :name="sec.icon" :size="16" />
                </span>
                <span class="settings-row-text">
                  <b>{{ sec.label }}</b>
                  <small>Open {{ sec.label.toLowerCase() }}</small>
                </span>
                <FeatherIcon name="chevron-right" :size="16" />
              </button>
            </section>
          </div>
        </div>
        <component
          :is="waViews[activeWaTab]"
          v-else
          class="ch-embedded-view"
          v-bind="activeWaTab === 'billing' ? { account: waAccount } : {}"
        />
      </template>

      <!-- Email Sub-View -->
      <div v-else-if="activeEntry.key === 'email'" class="ch-scroll">
        <div class="ch-container ch-container--narrow">
          <section class="settings-card" aria-label="Email mailboxes">
            <header>
              <div>
                <h3>Connected mailboxes</h3>
                <p>Connect shared mailboxes via OAuth or SMTP/IMAP. Relay Hub stores credentials securely.</p>
              </div>
              <a v-if="capabilities.manage" href="#/settings?tab=email" class="relay-button relay-button--outline relay-button--sm hit-zone">
                <FeatherIcon name="settings" :size="14" />
                <span>Settings</span>
              </a>
            </header>
            <div class="settings-card-body">
              <EmailAccounts />
            </div>
          </section>
        </div>
      </div>

      <!-- Telegram Sub-View -->
      <div v-else-if="activeEntry.key === 'telegram'" class="ch-scroll">
        <div class="ch-container ch-container--narrow">
          <section class="settings-card" aria-label="Telegram bots">
            <header>
              <div>
                <h3>Connected Telegram bots</h3>
                <p>Attach BotFather tokens for direct and group conversations. Relay Hub manages webhooks automatically.</p>
              </div>
              <a v-if="capabilities.manage" href="#/settings?tab=telegram" class="relay-button relay-button--outline relay-button--sm hit-zone">
                <FeatherIcon name="settings" :size="14" />
                <span>Settings</span>
              </a>
            </header>
            <div class="settings-card-body">
              <TelegramAccounts />
            </div>
          </section>
        </div>
      </div>

      <!-- Facebook Messenger & Instagram DM Sub-Views -->
      <div v-else-if="activeEntry.key === 'messenger' || activeEntry.key === 'instagram'" class="ch-scroll">
        <div class="ch-container ch-container--narrow">
          <MetaChannelConnectCard :channel="activeEntry.name" :entry="activeEntry" />
        </div>
      </div>
    </template>
  </section>
</template>

<style scoped>
.channels-hub {
  display: flex;
  flex-direction: column;
  flex: 1 1 0%;
  min-width: 0;
  min-height: 0;
  height: 100%;
  overflow: hidden;
  background: var(--relay-layer);
  color: var(--relay-ink);
}

.ch-header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 14px;
  min-height: 56px;
  padding: 10px 22px;
  border-bottom: 1px solid var(--relay-stroke);
  background: var(--relay-layer);
  flex-shrink: 0;
}

.ch-header__left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.ch-header__icon {
  display: grid;
  place-items: center;
  width: 34px;
  height: 34px;
  border-radius: 9px;
  background: var(--relay-accent-soft);
  color: var(--relay-accent-text);
  flex-shrink: 0;
}

.ch-header__title {
  min-width: 0;
}

.ch-header__title h2 {
  font-size: 16px;
  font-weight: 700;
  color: var(--relay-ink);
  letter-spacing: -0.01em;
  line-height: 1.2;
}

.ch-header__title p {
  font-size: 12px;
  color: var(--relay-ink-3);
  margin-top: 1px;
}

.ch-header__right {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.ch-view-tabs {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 2px;
  border: 1px solid var(--relay-stroke);
  border-radius: 999px;
  background: var(--relay-panel);
}

.ch-pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  height: 28px;
  padding: 0 11px;
  border-radius: 999px;
  color: var(--relay-ink-3);
  font-size: 12.5px;
  font-weight: 500;
  white-space: nowrap;
  flex-shrink: 0;
  transition: background-color var(--relay-fast) ease, color var(--relay-fast) ease;
}

.ch-pill:hover {
  color: var(--relay-ink);
  background: var(--relay-hover);
}

.ch-pill.is-active {
  background: var(--relay-ink);
  color: var(--relay-layer);
  font-weight: 600;
}

.ch-scroll {
  flex: 1 1 0%;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 20px 22px 32px;
  background: var(--relay-panel);
}

.ch-container {
  max-width: 1120px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 22px;
  min-width: 0;
}

.ch-container--narrow {
  max-width: 860px;
  gap: 16px;
}

.ch-section {
  min-width: 0;
}

.ch-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(290px, 100%), 1fr));
  gap: 12px;
}

.ch-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 15px;
  border: 1px solid var(--relay-stroke);
  border-radius: 12px;
  background: var(--relay-layer);
  min-width: 0;
  cursor: pointer;
  transition: border-color var(--relay-fast) ease, box-shadow var(--relay-fast) ease;
}

.ch-card:hover {
  border-color: var(--relay-stroke-strong);
  box-shadow: var(--relay-shadow-1);
}

.ch-card:focus-visible {
  outline: 2px solid var(--relay-accent);
  outline-offset: 2px;
}

.ch-card.is-connected.is-wa {
  border-color: color-mix(in srgb, var(--relay-whatsapp) 36%, var(--relay-stroke));
}

.ch-card.is-connected.is-email {
  border-color: color-mix(in srgb, var(--relay-email) 36%, var(--relay-stroke));
}

.ch-card.is-connected.is-tg {
  border-color: color-mix(in srgb, var(--relay-telegram) 36%, var(--relay-stroke));
}

.ch-card.is-connected.is-messenger {
  border-color: color-mix(in srgb, var(--relay-messenger, var(--relay-accent)) 36%, var(--relay-stroke));
}

.ch-card.is-connected.is-instagram {
  border-color: color-mix(in srgb, var(--relay-instagram, var(--relay-purple)) 36%, var(--relay-stroke));
}

.ch-card__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  min-width: 0;
}

.ch-card__icon,
.ch-subbar__icon {
  display: grid;
  place-items: center;
  width: 36px;
  height: 36px;
  border-radius: 9px;
  flex-shrink: 0;
}

.ch-subbar__icon {
  width: 26px;
  height: 26px;
  border-radius: 7px;
}

.ch-card__icon.is-wa,
.ch-subbar__icon.is-wa {
  background: var(--surface-green-1);
  color: var(--relay-whatsapp);
}

.ch-card__icon.is-email,
.ch-subbar__icon.is-email {
  background: var(--surface-blue-1);
  color: var(--relay-email);
}

.ch-card__icon.is-tg,
.ch-subbar__icon.is-tg {
  background: color-mix(in srgb, var(--relay-telegram) 14%, transparent);
  color: var(--relay-telegram);
}

.ch-card__icon.is-messenger,
.ch-subbar__icon.is-messenger {
  background: color-mix(in srgb, var(--relay-messenger, var(--relay-accent)) 14%, transparent);
  color: var(--relay-messenger, var(--relay-accent-text));
}

.ch-card__icon.is-instagram,
.ch-subbar__icon.is-instagram {
  background: color-mix(in srgb, var(--relay-instagram, var(--relay-purple)) 14%, transparent);
  color: var(--relay-instagram, var(--relay-purple));
}

.ch-card__heading {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.ch-card__heading h3 {
  font-size: 14.5px;
  font-weight: 600;
  color: var(--relay-ink);
  line-height: 1.25;
}

.ch-card__heading small {
  font-size: 11.5px;
  color: var(--relay-ink-soft);
  margin-top: 2px;
}

.ch-card__badge {
  flex-shrink: 0;
  white-space: nowrap;
}

.ch-card__desc {
  font-size: 12.5px;
  color: var(--relay-ink-3);
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.ch-card__tags {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.ch-tag {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--relay-panel);
  border: 1px solid var(--relay-stroke);
  color: var(--relay-ink-3);
  font-size: 11px;
  font-weight: 500;
  white-space: nowrap;
}

.ch-card__foot {
  margin-top: auto;
  padding-top: 8px;
  border-top: 1px solid var(--relay-stroke);
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.ch-card__cta {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--relay-accent-text);
}

/* Sub-view bar */
.ch-subbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 14px;
  min-height: 50px;
  padding: 8px 18px;
  border-bottom: 1px solid var(--relay-stroke);
  background: var(--relay-layer);
  flex-shrink: 0;
}

.ch-subbar__nav {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.ch-back {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 28px;
  padding: 0 8px;
  border-radius: 7px;
  color: var(--relay-ink-3);
  font-size: 12.5px;
  font-weight: 500;
  white-space: nowrap;
  flex-shrink: 0;
}

.ch-back:hover {
  background: var(--relay-hover);
  color: var(--relay-ink);
}

.ch-subbar__sep {
  color: var(--relay-stroke-strong);
  font-size: 13px;
  flex-shrink: 0;
}

.ch-subbar__current {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.ch-subbar__current strong {
  font-size: 14px;
  font-weight: 600;
  color: var(--relay-ink);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.ch-subbar__tabs {
  display: flex;
  align-items: center;
  gap: 4px;
  overflow-x: auto;
  max-width: 100%;
  scrollbar-width: none;
}

.ch-subbar__tabs::-webkit-scrollbar {
  display: none;
}

.ch-embedded-view {
  display: flex;
  flex: 1 1 0%;
  flex-direction: column;
  min-height: 0;
  min-width: 0;
}

.ch-tool-row {
  width: 100%;
  text-align: left;
  cursor: pointer;
}

.ch-tool-row:hover {
  background: var(--relay-hover);
}

@media (max-width: 820px) {
  .ch-header {
    padding: 10px 14px;
    gap: 8px;
  }

  .ch-header__right {
    width: 100%;
    justify-content: space-between;
  }

  .ch-scroll {
    padding: 12px 14px 24px;
  }

  .ch-grid {
    grid-template-columns: 1fr;
    gap: 10px;
  }

  .ch-card {
    padding: 13px;
  }

  .ch-subbar {
    padding: 8px 12px;
    gap: 8px;
  }

  .ch-subbar__nav {
    width: 100%;
  }

  .ch-subbar__badge {
    display: none;
  }

  .ch-subbar__tabs {
    width: 100%;
    padding-bottom: 2px;
  }

  .channels-hub:has(.frappe-form-view) > .ch-subbar {
    display: none;
  }
}

@media (max-width: 420px) {
  .ch-header__right {
    gap: 6px;
  }

  .ch-header__right .ch-pill {
    padding: 0 9px;
    font-size: 12px;
  }

  .ch-header__right .relay-button--sm {
    padding: 0 9px;
    font-size: 12px;
  }
}
</style>
