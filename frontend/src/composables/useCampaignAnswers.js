// Part 2 of a campaign: what follows the answer. It reads the flow of the campaign, keeps a draft of it and saves it back.
import { computed, ref, watch } from 'vue'
import { useFlowDraft } from './useFlowDraft.js'
import { campaignError } from '../services/campaignErrors.js'
import { coreApi } from '../services/coreApi.js'
import { used } from '../services/flowLines.js'
import { templateTexts } from '../services/flowWaiting.js'
import { approvedTemplates } from '../services/campaignProgress.js'
import { channelFeature } from '../services/enabledChannels'

export function useCampaignAnswers(work, capabilities) {
  const flow = useFlowDraft(), { campaign } = work
  // plain: nothing can follow. first: nothing is set up. changed: the message has other buttons now. lines: set up.
  const mode = ref('plain'), before = ref([]), flows = ref([]), stored = ref(null)
  let target = '', request = 0
  const possible = computed(() => Boolean(capabilities.value?.flows && channelFeature(capabilities.value, 'WhatsApp', 'campaign_flows') && campaign.value?.template?.buttons.length && !campaign.value.poll))
  const draftable = computed(() => campaign.value?.status === 'Draft')
  const key = computed(() => { const now = campaign.value, set = now?.flow; return now && !now.started_at ? JSON.stringify([now.name, now.template_name, now.language, now.template?.buttons, set?.flow, set?.mapping, set?.next, set?.newer_version]) : '' })

  async function sync() {
    const current = ++request, now = campaign.value
    mode.value = 'loading'; flow.clear(); before.value = []; target = ''; stored.value = null
    if (!key.value || !possible.value) { mode.value = 'plain'; return }
    if (now.flow?.next) { use(now.flow.next.values, now.flow.next.flow, 'changed'); before.value = now.flow.next.before; readTemplates(); return }
    if (!now.flow?.flow) { mode.value = 'first'; return }
    try {
      const read = await coreApi('flows.service.read', { name: now.flow.flow })
      if (current !== request) return
      // The campaign goes with the version in use; changes that were only saved are offered apart.
      const inUse = { ...read, ...read.published_settings, nodes: read.published_nodes || read.nodes }
      if (read.state === 'Changed') stored.value = read
      const nodes = typeof inUse.nodes === 'string' ? JSON.parse(inUse.nodes) : structuredClone(inUse.nodes)
      if (!now.flow.newer_version) nodes[0].choices = now.flow.buttons.map(label => ({ label, next: now.flow.mapping[label] || '' }))
      use({ ...inUse, nodes }, read.name, 'lines')
      readTemplates()
    } catch (e) { if (current === request) { work.error.value = campaignError(e); mode.value = 'failed' } }
  }
  function use(values, name, next) { flow.load(values); target = name || ''; mode.value = next }
  let listed = ''
  async function readTemplates() {
    const channel = campaign.value?.channel || ''
    if (listed === channel && flow.templates.length) return
    listed = channel
    try {
      const rows = await approvedTemplates(after => coreApi('whatsapp.execute', { operation: 'templates.list', arguments: after ? { after } : {}, ...(channel ? { channel } : {}) }, true))
      if (listed === channel) flow.templates = rows
    } catch (e) { work.error.value = campaignError(e) }
  }
  watch(key, sync, { immediate: true })

  // Once every new button leads somewhere, the old steps that none of them took go away.
  watch(() => mode.value === 'changed' && flow.nodes[0].choices.every(row => row.next), full => { if (full) flow.draft.nodes = used(flow.nodes) })

  const options = () => work.run(async () => {
    const now = campaign.value, found = await coreApi('campaign_flows.for_template', { channel: now.channel, template_name: now.template_name, language: now.language })
    flows.value = found.flows
    return found
  })
  // The first time for a message starts empty; a message that had answers before takes those.
  async function setUp() {
    const found = await options()
    if (!found) return
    const usual = found.flows.find(row => !row.errors.length && row.state !== 'Draft')
    if (usual) { await configure(usual.name); return }
    if (!found.new) { work.error.value = found.why_not; return }
    use(found.new, '', 'lines')
    flow.opened = 'button:0'
    readTemplates()
  }
  const configure = name => work.write('campaign_flows.configure', { flow: name })
  function startNew() { return options().then(found => { if (found?.new) { use(found.new, '', 'lines'); flow.opened = 'button:0' } }) }
  const fresh = computed(() => mode.value === 'lines' && (!flow.draft?.name || campaign.value?.flow?.flow !== flow.draft.name))
  const unsaved = computed(() => mode.value === 'changed' || flow.dirty || fresh.value)
  async function save() {
    if (!flow.check()) return false
    const answer = await work.write('campaign_flows.turn_on', { values: flow.values(), flow: target || undefined, remove_unused: 1 }, found => found.campaign)
    if (!answer) return false
    if (answer.on) { if (mode.value !== 'lines' || flow.dirty || fresh.value) await sync(); return true }
    // The draft is kept on the server, so the next try changes the same flow.
    if (answer.flow?.name) target = answer.flow.name
    flow.refuse(answer.errors)
    if (answer.errors.some(row => !row.step)) work.error.value = answer.errors.filter(row => !row.step).map(row => row.message).join(' ')
    return false
  }
  function throwAway() { return sync() }
  function takeStored() { if (stored.value) { const read = stored.value; stored.value = null; const { nodes, settings } = read; const keep = flow.draft; flow.draft = { ...keep, settings: typeof settings === 'string' ? JSON.parse(settings || '{}') : settings || {}, nodes: typeof nodes === 'string' ? JSON.parse(nodes) : nodes } } }
  const texts = computed(() => ({ ...templateTexts(flow.templates), ...(campaign.value?.template ? { campaign: { text: campaign.value.template.text, buttons: campaign.value.template.buttons } } : {}) }))
  // For trying: a value shows as its column of the sheet.
  const row = computed(() => Object.fromEntries(Object.entries(campaign.value?.mapping?.fields || {}).map(([name, column]) => [name.replace(':', '_'), `[${column}]`])))
  return { flow, mode, row, before, flows, stored, possible, draftable, unsaved, texts, options, setUp, startNew, configure, save, throwAway, takeStored }
}
