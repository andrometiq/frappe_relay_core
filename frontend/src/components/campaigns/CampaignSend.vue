<script setup>
// The last step of a campaign. The real number of customers stands on the button, and one tap more confirms it.
import { computed, ref, watch } from 'vue'
import { Button, Dialog, FormControl } from '@relay/ui'
import { people, sentence } from '../../services/campaignPage.js'
import { inputTime, siteTime } from '../../services/campaignAudience.js'
import { windowNotice } from '../../services/campaignProgress.js'

// `hold`: something on this page is open or not saved yet.
const props = defineProps({ campaign: { type: Object, required: true }, hold: String, reach: Object, busy: Boolean, send: { type: Function, required: true }, plan: { type: Function, required: true }, unplan: { type: Function, required: true } })
const total = computed(() => props.campaign.counts?.total || 0), planned = computed(() => props.campaign.status === 'Scheduled')
const why = computed(() => props.hold || (props.campaign.ready.state === 'ready' ? props.reach && !props.reach.open ? windowNotice(props.reach) : '' : props.campaign.ready.message || 'Something is still open.'))
const able = computed(() => !why.value && total.value > 0)
const head = computed(() => planned.value ? `Planned ${sentence(props.campaign.scheduled_at)}. It goes to ${people(total.value)}.` : props.hold && props.campaign.ready.state === 'ready' || able.value ? `This goes to ${total.value.toLocaleString('en-IN')} real ${total.value === 1 ? 'customer' : 'customers'} on WhatsApp.` : 'Not ready to send yet.')
const label = computed(() => total.value ? `Send to ${people(total.value)}` : 'Send')
const asking = ref(false), later = ref(false), at = ref(''), seen = ref(null)
// What the person saw when the question opened; if it changes meanwhile, the question closes.
function ask(kind) { seen.value = { check: props.campaign.check, expected_recipients: total.value }; if (kind === 'later') { at.value = inputTime(props.campaign.scheduled_at); later.value = true } else asking.value = true }
watch(() => [props.campaign.check, total.value, why.value], () => { asking.value = false; later.value = false })
async function go() { const values = seen.value; if (!asking.value || props.busy) return; asking.value = false; await props.send(values) }
async function keep() { const values = { ...seen.value, scheduled_at: siteTime(at.value) }; if (!later.value || props.busy) return; if (await props.plan(values)) later.value = false }
</script>

<template>
  <section class="work-card send" aria-label="Send">
    <div><strong>{{ head }}</strong><p>{{ why || (reach?.closed ? windowNotice(reach) : 'A sent message cannot be taken back.') }}</p></div>
    <button v-if="planned" type="button" class="work-link hit-zone" :disabled="busy" @click="unplan">Do not send then</button>
    <button v-else-if="able" type="button" class="work-link hit-zone" :disabled="busy" @click="ask('later')">Send later</button>
    <Button :label="planned ? 'Send now' : label" icon-left="send" variant="solid" class="send__button" :class="{ 'is-pale': !able }" :loading="busy && able" :disabled="!able || busy" @click="ask('now')" />
    <Dialog v-model="asking" :options="{ title: `Send to ${people(total)} now?`, size: 'sm' }"><p class="work-quiet">The message goes out on WhatsApp at once. A sent message cannot be taken back.</p>
      <template #actions><Button label="Not yet" variant="outline" autofocus @click="asking = false" /><Button :label="label" icon-left="send" variant="solid" :loading="busy" @click="go" /></template></Dialog>
    <Dialog v-model="later" :options="{ title: 'Send later', size: 'sm' }"><FormControl v-model="at" type="datetime-local" class="work-field" :label="`Day and time (${campaign.time_zone})`" /><p class="work-quiet send__note">It then goes to {{ people(total) }} by itself. You can stop it until then.</p>
      <template #actions><Button label="Not now" variant="outline" @click="later = false" /><Button label="Plan it" icon-left="clock" variant="solid" :loading="busy" :disabled="!at" @click="keep" /></template></Dialog>
  </section>
</template>

<style scoped>
.send { display:flex; align-items:center; gap:16px; }
.send > div { flex:1; min-width:0; }
strong { display:block; font-size:16px; font-weight:600; line-height:24px; }
.send p { color:var(--relay-ink-3); font-size:15px; line-height:22px; }
.send__button { flex:none; min-height:42px; padding:0 18px; border-radius:8px; font-size:15px; }
.send__button.is-pale:disabled { border-color:transparent; background:color-mix(in srgb,var(--relay-accent) 48%,var(--relay-layer)); color:var(--relay-accent-ink); opacity:1; }
.send__note { margin-top:12px; }
.send > .work-link { flex:none; }
@media (max-width:820px) { .send { flex-direction:column; align-items:stretch; gap:12px; padding:16px; } .send > .work-link { order:3; justify-content:center; } }
</style>
