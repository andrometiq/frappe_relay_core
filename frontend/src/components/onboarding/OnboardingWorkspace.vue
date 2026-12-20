<script setup>
import { computed, inject, onBeforeUnmount, onMounted, ref } from 'vue'
import { Badge, Button, ErrorMessage, FeatherIcon } from '@relay/ui'
import { coreApi } from '../../services/coreApi'
import { onRealtime, subscribeRoom } from '../../services/realtime'
import { CLOSED, STEPS, activeStep, readQueue, setupQuery, setupRoute, watchSetup } from '../../services/onboarding'
import { resolveChannelCatalog } from '../../services/channelsHub'
import { useMobileLayout } from '../../composables/useMobileLayout'
import LoadingRows from '../LoadingRows.vue'
import OnboardingHub from './OnboardingHub.vue'
import OnboardingBusiness from './OnboardingBusiness.vue'
import OnboardingNumber from './OnboardingNumber.vue'
import OnboardingReady from './OnboardingReady.vue'
import OnboardingRecords from './OnboardingRecords.vue'

const views = { hub: OnboardingHub, business: OnboardingBusiness, number: OnboardingNumber, ready: OnboardingReady, records: OnboardingRecords }
const STEP_DESCRIPTIONS = {
  hub: 'Link this site to Relay Hub with your setup code.',
  business: 'Pre-fill business profile details for Meta Embedded Signup.',
  number: 'Connect a new, existing, or WhatsApp Business app number.',
  ready: 'Verify delivery limits, send a test message, and check channels.',
  records: 'Choose which business records link directly to conversations.',
}

const capabilities = inject('relayCapabilities', ref({}))
const state = ref(null), error = ref(''), loading = ref(false)
const query = ref(setupQuery(location.hash))
const isMobile = useMobileLayout()
const step = computed(() => state.value ? activeStep(state.value.step, query.value.step) : 'hub')
const index = computed(() => STEPS.findIndex(item => item.name === step.value))
const reached = computed(() => state.value?.step === 'done' ? STEPS.length : Math.max(0, STEPS.findIndex(item => item.name === state.value?.step)))
const percentComplete = computed(() => Math.round((Math.min(reached.value, STEPS.length) / STEPS.length) * 100))
const session = computed(() => state.value?.signup?.session_id || '')

const channelCards = computed(() => {
  if (!state.value) return []
  const waActive = (state.value.channels || []).filter(row => row.enabled)
  const others = state.value.other_channels || []
  const catalog = resolveChannelCatalog(capabilities.value)
  const byName = Object.fromEntries(catalog.map(row => [row.name, row]))
  const emailRows = others.filter(row => row.channel === 'Email')
  const tgRows = others.filter(row => row.channel === 'Telegram')
  const msgRows = others.filter(row => row.channel === 'Messenger')
  const igRows = others.filter(row => row.channel === 'Instagram')
  const enabledList = capabilities.value?.enabled_channels || []
  const waReachable = activeStep(state.value.step, 'number') === 'number'
  const signupWorking = state.value.signup && ['created', 'waiting_for_meta', 'working'].includes(state.value.signup.state)
  const msgCount = msgRows.length || (byName.Messenger?.connected ? byName.Messenger.account_count : 0)
  const igCount = igRows.length || (byName.Instagram?.connected ? byName.Instagram.account_count : 0)

  return [
    {
      key: 'whatsapp',
      name: 'WhatsApp',
      subtitle: 'Embedded Signup',
      icon: 'message-circle',
      tone: 'wa',
      connected: waActive.length > 0,
      statusLabel: waActive.length ? `${waActive.length} connected` : signupWorking ? 'In progress' : 'Ready to connect',
      statusTheme: waActive.length ? 'green' : signupWorking ? 'blue' : 'gray',
      detail: waActive.length
        ? waActive.map(row => row.address || row.label).filter(Boolean).slice(0, 2).join(', ')
        : 'Connect via Meta Partner Embedded Signup in Step 3.',
      action: !waActive.length && waReachable ? { label: 'Connect', onClick: () => go('number') } : null,
      href: waActive.length ? '#/channels?channel=whatsapp' : '',
    },
    {
      key: 'email',
      name: 'Email',
      subtitle: 'OAuth / SMTP',
      icon: 'mail',
      tone: 'email',
      connected: emailRows.length > 0 || Boolean(byName.Email?.connected),
      statusLabel: emailRows.length ? `${emailRows.length} connected` : enabledList.includes('Email') ? 'Available' : 'Ready to connect',
      statusTheme: emailRows.length ? 'green' : 'gray',
      detail: emailRows.length
        ? emailRows.map(row => row.address || row.label).filter(Boolean).slice(0, 2).join(', ')
        : 'Sync shared mailboxes with automatic thread grouping.',
      href: '#/settings?tab=email',
    },
    {
      key: 'telegram',
      name: 'Telegram',
      subtitle: 'BotFather',
      icon: 'send',
      tone: 'tg',
      connected: tgRows.length > 0 || Boolean(byName.Telegram?.connected),
      statusLabel: tgRows.length ? `${tgRows.length} connected` : enabledList.includes('Telegram') ? 'Available' : 'Ready to connect',
      statusTheme: tgRows.length ? 'green' : 'gray',
      detail: tgRows.length
        ? tgRows.map(row => row.label || row.address).filter(Boolean).slice(0, 2).join(', ')
        : 'Attach a bot token for instant direct & group messaging.',
      href: '#/settings?tab=telegram',
    },
    {
      key: 'messenger',
      name: 'Facebook Messenger',
      subtitle: 'Meta Page OAuth',
      icon: 'message-square',
      tone: 'messenger',
      connected: msgCount > 0,
      statusLabel: msgCount ? `${msgCount} connected` : 'Ready for Meta Connect',
      statusTheme: msgCount ? 'green' : 'blue',
      detail: msgRows.length
        ? msgRows.map(row => row.label || row.address).filter(Boolean).slice(0, 2).join(', ')
        : '24h + 7d Human Agent replies, DMs & media via Facebook Pages.',
      href: '#/channels?channel=messenger',
    },
    {
      key: 'instagram',
      name: 'Instagram DM',
      subtitle: 'Instagram Professional',
      icon: 'camera',
      tone: 'instagram',
      connected: igCount > 0,
      statusLabel: igCount ? `${igCount} connected` : 'Ready for Meta Connect',
      statusTheme: igCount ? 'green' : 'blue',
      detail: igRows.length
        ? igRows.map(row => row.label || row.address).filter(Boolean).slice(0, 2).join(', ')
        : '24h + 7d Human Agent replies, DMs & story replies.',
      href: '#/channels?channel=instagram',
    },
  ]
})

async function load() {
  loading.value = true; error.value = ''
  try { state.value = await coreApi('onboarding.api.state') }
  catch (e) { error.value = e.message }
  finally { loading.value = false }
}
// A step that saved something reads the whole setup again, then moves on when it asks to.
async function next(name) {
  await load()
  go(name)
}
function go(name, sessionId = '') {
  history.replaceState(null, '', setupRoute(name, sessionId))
  query.value = setupQuery(location.hash)
}
function readRoute() { query.value = setupQuery(location.hash) }
// The Hub window's message, a visible tab or a reconnect may come before the Hub callback, so an open
// session is read from the Hub once; a realtime change already updated Core's copy.
const reread = readQueue(async reason => {
  const open = query.value.session || (state.value?.signup && !['completed', ...CLOSED].includes(state.value.signup.state) ? session.value : '')
  if (open && reason !== 'onboarding' && reason !== 'channels') {
    try { await coreApi('onboarding.api.signup_status', { session: open }) } catch { /* Core's last copy is shown instead. */ }
  }
  await load()
})

let stopWatch, stopRoom
onMounted(() => {
  reread('open')
  window.addEventListener('hashchange', readRoute)
  stopRoom = subscribeRoom('Relay WhatsApp Signup')
  stopWatch = watchSetup({
    hubOrigin: () => state.value?.hub?.hub_origin,
    sessionId: () => query.value.session || session.value,
    reread,
    onRealtime,
  })
})
onBeforeUnmount(() => { window.removeEventListener('hashchange', readRoute); stopWatch?.(); stopRoom?.() })
</script>

<template>
  <section class="onboarding-shell" aria-label="Get started onboarding">
    <header class="onboarding-header">
      <div class="onboarding-header__title">
        <h1>Get Started</h1>
        <p>Guided 5-step self-onboarding<template v-if="state"> · {{ Math.min(reached, STEPS.length) }} of {{ STEPS.length }} complete</template></p>
      </div>
      <span v-if="state" class="onboarding-pct-badge">{{ percentComplete }}% Complete</span>
    </header>

    <div class="onboarding-scroll">
      <div class="onboarding-container">
        <ErrorMessage :message="error" />
        <div v-if="error && !state"><Button label="Try again" variant="outline" @click="load" /></div>
        <LoadingRows v-if="!state && !error" label="Loading setup…" :count="3" />

        <template v-else-if="state">
          <!-- Zero-Clutter Channel Readiness Strip (All 5 Channels) -->
          <div class="onboarding-channels" aria-label="Channel readiness">
            <article v-for="card in channelCards" :key="card.key" class="channel-card" :class="['is-' + card.tone, { 'is-connected': card.connected }]">
              <div class="channel-card__top">
                <span class="channel-card__icon" :class="'is-' + card.tone">
                  <FeatherIcon :name="card.icon" :size="16" />
                </span>
                <Badge class="channel-card__badge" :label="card.statusLabel" :theme="card.statusTheme" />
              </div>
              <div class="channel-card__heading">
                <strong>{{ card.name }}</strong>
                <small>{{ card.subtitle }}</small>
              </div>
              <p class="channel-card__detail">{{ card.detail }}</p>
              <div v-if="card.action || card.href" class="channel-card__foot">
                <Button v-if="card.action" size="xs" variant="outline" :label="card.action.label" class="hit-zone" @click="card.action.onClick" />
                <a v-else-if="card.href" class="channel-card__link hit-zone" :href="card.href">{{ card.connected ? 'Manage' : 'Configure' }} →</a>
              </div>
            </article>
          </div>

          <p v-if="!state.can_configure" class="workflow-card">Relay is being set up. Ask your administrator to finish setup.</p>

          <!-- Guided 5-Step Wizard -->
          <div v-else class="onboarding-layout">
            <nav v-if="!isMobile" class="onboarding-stepper" aria-label="Setup steps">
              <ol>
                <li v-for="(item, position) in STEPS" :key="item.name" :class="{ 'is-current': item.name === step, 'is-done': position < reached }">
                  <button type="button" :disabled="!state || activeStep(state.step, item.name) !== item.name"
                    :aria-current="item.name === step ? 'step' : undefined" @click="go(item.name)">
                    <span class="onboarding-stepper__mark">
                      <FeatherIcon v-if="position < reached" name="check" :size="13" />
                      <template v-else>{{ position + 1 }}</template>
                    </span>
                    <span class="onboarding-stepper__copy">
                      <strong>{{ item.label }}</strong>
                      <small>{{ STEP_DESCRIPTIONS[item.name] }}</small>
                    </span>
                  </button>
                </li>
              </ol>
            </nav>

            <div class="onboarding-main">
              <header v-if="isMobile" class="onboarding-progress">
                <span>Step {{ index + 1 }} of {{ STEPS.length }} · {{ STEPS[index]?.label }}</span>
                <span class="onboarding-progress__bar" aria-hidden="true">
                  <span :style="{ width: ((index + 1) / STEPS.length * 100) + '%' }" />
                </span>
              </header>
              <component :is="views[step]" :state="state" :session-id="query.session" @next="next" @go="go" @reload="load" />
            </div>
          </div>
        </template>
      </div>
    </div>
  </section>
</template>

<style>
.onboarding-shell { display:flex; flex-direction:column; flex:1 1 0%; min-width:0; min-height:0; height:100%; overflow:hidden; background:var(--relay-layer); color:var(--relay-ink); }
.onboarding-header { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:10px; min-height:56px; padding:10px 22px; border-bottom:1px solid var(--relay-stroke); background:var(--relay-layer); flex-shrink:0; }
.onboarding-header__title h1 { font-size:16px; font-weight:700; color:var(--relay-ink); letter-spacing:-0.01em; }
.onboarding-header__title p { font-size:12px; color:var(--relay-ink-3); margin-top:1px; }
.onboarding-pct-badge { display:inline-flex; align-items:center; height:24px; padding:0 10px; border-radius:999px; background:var(--surface-blue-1); color:var(--relay-accent-text); font-size:12px; font-weight:600; white-space:nowrap; }

.onboarding-scroll { flex:1 1 0%; min-height:0; overflow-y:auto; padding:20px 22px 32px; background:var(--relay-panel); }
.onboarding-container { max-width:1040px; margin:0 auto; display:flex; flex-direction:column; gap:18px; }

.onboarding-channels { display:grid; grid-template-columns:repeat(auto-fill, minmax(min(280px, 100%), 1fr)); gap:12px; }
.channel-card { display:flex; flex-direction:column; gap:8px; padding:14px; border:1px solid var(--relay-stroke); border-radius:11px; background:var(--relay-layer); min-width:0; transition:border-color .14s ease; }
.channel-card.is-connected.is-wa { border-color:color-mix(in srgb, var(--relay-whatsapp) 35%, var(--relay-stroke)); }
.channel-card.is-connected.is-email { border-color:var(--outline-blue-1); }
.channel-card.is-connected.is-tg { border-color:color-mix(in srgb, var(--relay-telegram) 35%, var(--relay-stroke)); }
.channel-card.is-connected.is-messenger { border-color:color-mix(in srgb, var(--relay-messenger, var(--relay-accent)) 35%, var(--relay-stroke)); }
.channel-card.is-connected.is-instagram { border-color:color-mix(in srgb, var(--relay-instagram, var(--relay-purple)) 35%, var(--relay-stroke)); }
.channel-card__top { display:flex; align-items:center; justify-content:space-between; gap:9px; min-width:0; }
.channel-card__icon { display:grid; place-items:center; width:32px; height:32px; border-radius:8px; flex-shrink:0; }
.channel-card__icon.is-wa { background:var(--surface-green-1); color:var(--relay-whatsapp); }
.channel-card__icon.is-email { background:var(--surface-blue-1); color:var(--relay-accent-text); }
.channel-card__icon.is-tg { background:color-mix(in srgb, var(--relay-telegram) 14%, transparent); color:var(--relay-telegram); }
.channel-card__icon.is-messenger { background:color-mix(in srgb, var(--relay-messenger, var(--relay-accent)) 14%, transparent); color:var(--relay-messenger, var(--relay-accent-text)); }
.channel-card__icon.is-instagram { background:color-mix(in srgb, var(--relay-instagram, var(--relay-purple)) 14%, transparent); color:var(--relay-instagram, var(--relay-purple)); }
.channel-card__heading { display:flex; flex-direction:column; min-width:0; }
.channel-card__heading strong { font-size:14px; font-weight:600; color:var(--relay-ink); line-height:1.25; }
.channel-card__heading small { font-size:11.5px; color:var(--relay-ink-soft); margin-top:1px; }
.channel-card__badge { flex-shrink:0; white-space:nowrap; }
.channel-card__detail { font-size:12.5px; color:var(--relay-ink-3); line-height:1.45; overflow-wrap:anywhere; }
.channel-card__foot { margin-top:auto; padding-top:2px; }
.channel-card__link { font-size:12px; font-weight:600; color:var(--relay-accent-text); text-decoration:none; }
.channel-card__link:hover { text-decoration:underline; }

.onboarding-layout { display:grid; grid-template-columns:minmax(260px, 340px) minmax(0, 1fr); gap:20px; align-items:start; }
.onboarding-stepper ol { display:flex; flex-direction:column; gap:8px; margin:0; padding:0; list-style:none; }
.onboarding-stepper button { display:flex; width:100%; align-items:flex-start; gap:11px; border:1px solid var(--relay-stroke); border-radius:11px; padding:12px 13px; background:var(--relay-layer); color:var(--ink-gray-6); font-size:13px; text-align:left; transition:border-color .14s ease, background-color .14s ease; }
.onboarding-stepper button:not(:disabled):hover { border-color:var(--relay-stroke-strong); background:var(--relay-hover); }
.onboarding-stepper button:disabled { cursor:default; opacity:.62; }
.onboarding-stepper .is-current button { border-color:var(--relay-accent); background:var(--surface-blue-1); color:var(--ink-gray-9); }
.onboarding-stepper__mark { display:grid; width:26px; height:26px; flex:none; place-items:center; border-radius:50%; background:var(--surface-gray-2); color:var(--relay-ink-2); font-size:12px; font-weight:600; margin-top:1px; }
.onboarding-stepper .is-current .onboarding-stepper__mark { background:var(--relay-accent); color:var(--relay-accent-ink); }
.onboarding-stepper .is-done .onboarding-stepper__mark { background:var(--relay-whatsapp); color:#fff; }
.onboarding-stepper__copy { display:flex; flex-direction:column; gap:2px; min-width:0; }
.onboarding-stepper__copy strong { font-size:13px; font-weight:600; color:var(--relay-ink); }
.onboarding-stepper__copy small { font-size:11.5px; color:var(--relay-ink-3); line-height:1.4; }

.onboarding-main { display:flex; min-width:0; flex-direction:column; gap:16px; }
.onboarding-card { border-radius:12px !important; border-color:var(--relay-stroke) !important; background:var(--relay-layer) !important; padding:22px !important; }
.onboarding-card h2 { font-size:17px; font-weight:700; color:var(--relay-ink); letter-spacing:-0.01em; }
.onboarding-card p, .onboarding-card li { color:var(--ink-gray-7); font-size:13.5px; line-height:1.5; }
.onboarding-hint { color:var(--ink-gray-5) !important; font-size:12.5px !important; }
.onboarding-fields { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:14px; }
.onboarding-fields .is-wide { grid-column:1 / -1; }
.onboarding-actions { display:flex; flex-wrap:wrap; align-items:center; gap:8px; }
.onboarding-row { display:flex; align-items:center; gap:10px; }
.onboarding-ok { color:var(--relay-whatsapp); font-weight:500; }
.onboarding-steps { display:flex; flex-direction:column; gap:10px; margin:0; padding:12px 14px; list-style:none; border:1px solid var(--relay-stroke); border-radius:10px; background:var(--relay-panel); }
.onboarding-steps li { display:flex; align-items:center; gap:10px; font-size:13px; }
.onboarding-steps .is-done { color:var(--relay-whatsapp); font-weight:500; }
.onboarding-steps .is-failed { color:var(--ink-red-3, #c42b1c); font-weight:500; }
.onboarding-steps .is-pending { color:var(--ink-gray-5); }
.onboarding-choices { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:12px; }
.onboarding-choice { position:relative; display:flex; flex-direction:column; gap:8px; border:1px solid var(--outline-gray-2); border-radius:11px; padding:14px; background:var(--relay-panel); cursor:pointer; text-align:left; transition:border-color .14s ease, background-color .14s ease, box-shadow .14s ease; }
.onboarding-choice:hover { border-color:var(--relay-stroke-strong); }
.onboarding-choice:has(input:checked) { border-color:var(--outline-blue-2); box-shadow:0 0 0 2px color-mix(in srgb,var(--outline-blue-2) 18%,transparent); background:var(--surface-selected); }
.onboarding-choice input { position:absolute; opacity:0; pointer-events:none; }
.onboarding-choice strong { color:var(--ink-gray-9); font-size:13.5px; }
.onboarding-choice span, .onboarding-choice small { color:var(--ink-gray-6); font-size:12.5px; line-height:1.45; }
.onboarding-alert { border:1px solid var(--outline-gray-2); border-left:3px solid var(--relay-warning-ink); border-radius:8px; padding:12px 14px; background:var(--relay-warning-bg); color:var(--relay-ink); }
.onboarding-number { padding:16px; border:1px solid var(--relay-stroke); border-radius:10px; background:var(--relay-panel); }
.onboarding-number dl { display:grid; gap:8px; margin:0; }
.onboarding-number dl > div { display:grid; grid-template-columns:160px minmax(0,1fr); align-items:center; gap:12px; }
.onboarding-number dt { color:var(--ink-gray-5); font-size:12.5px; }
.onboarding-number dd { margin:0; color:var(--ink-gray-8); font-size:13.5px; overflow-wrap:anywhere; }
.onboarding-records { display:flex; flex-direction:column; gap:10px; }

@media (max-width:1023px) {
  .onboarding-channels { grid-template-columns:1fr; }
  .onboarding-choices { grid-template-columns:1fr; }
  .onboarding-layout { grid-template-columns:1fr; }
}
@media (max-width:820px) {
  .onboarding-header { padding:10px 14px; }
  .onboarding-scroll { padding:12px 14px 24px; }
  .onboarding-progress { display:flex; flex-direction:column; gap:6px; color:var(--ink-gray-7); font-size:13px; font-weight:500; }
  .onboarding-progress__bar { display:block; height:4px; overflow:hidden; border-radius:999px; background:var(--surface-gray-3, var(--outline-gray-2)); }
  .onboarding-progress__bar span { display:block; height:100%; background:var(--relay-accent); border-radius:999px; transition:width .2s ease; }
  .onboarding-card { padding:16px !important; }
  .onboarding-fields { grid-template-columns:1fr; }
  .onboarding-actions.is-primary { position:sticky; bottom:0; z-index:4; margin:0 -16px -16px; border-top:1px solid var(--outline-gray-2); padding:12px 16px calc(12px + env(safe-area-inset-bottom)); background:var(--surface-white); }
  .onboarding-actions.is-primary > .relay-button { flex:1 1 auto; }
  .onboarding-number dl > div { grid-template-columns:1fr; gap:2px; }
}
</style>
