// One bulk campaign: reading it, every change of it, and its live progress. A read that started before a change never wins over it.
import { onBeforeUnmount, ref, watch } from 'vue'
import { campaignError } from '../services/campaignErrors.js'
import { applyProgress, mergeCampaign } from '../services/campaignProgress.js'
import { keepZone } from '../services/campaignPage.js'
import { coreApi } from '../services/coreApi.js'
import { onRealtime, subscribeRoom } from '../services/realtime'
import { realtimeRefreshQueue } from '../services/realtimeRefreshQueue.js'
import { uploadFile } from '../services/uploadFile'

export function useCampaign() {
  const campaign = ref(null), busy = ref(false), error = ref(''), reach = ref(null)
  let changes = 0
  // One action at a time, so a second tap does nothing.
  async function run(work) {
    if (busy.value) return undefined
    busy.value = true; error.value = ''
    try { return await work() } catch (e) { error.value = campaignError(e); return undefined } finally { busy.value = false }
  }
  // A method that changes the campaign; `pick` finds the campaign in its answer.
  const write = (method, values = {}, pick = answer => answer) => run(async () => {
    changes++
    try {
      const answer = await coreApi(method, { name: campaign.value?.name, ...values }, true), fresh = pick(answer)
      if (fresh?.name) campaign.value = fresh
      return answer
    } catch (e) { reread.schedule('change'); throw e } finally { changes++ }
  })
  async function load(name, status) {
    const before = changes, fresh = await coreApi('bulk_campaigns.read', { name, status: status || undefined })
    keepZone(fresh.time_zone)
    if (before !== changes) { reread.schedule('change'); return }
    campaign.value = campaign.value?.name === name ? mergeCampaign(campaign.value, fresh) : fresh
  }
  const open = name => run(() => load(name))
  const reread = realtimeRefreshQueue(async () => {
    if (!campaign.value) return
    try { await load(campaign.value.name) } catch (e) { error.value = campaignError(e) }
  }, () => document.visibilityState === 'visible', 500)
  const create = values => write('bulk_campaigns.create', { ...values, name: undefined })
  const upload = (file, failure) => run(() => uploadFile(file, failure))
  const download = method => run(async () => {
    const response = await fetch(`/api/method/relay_core.bulk_campaigns.${method}?name=${encodeURIComponent(campaign.value.name)}`, { credentials: 'same-origin' })
    if (!response.ok || !response.headers.get('Content-Type')?.includes('spreadsheetml')) throw Object.assign(Error('Download unavailable'), { status: response.status })
    const url = URL.createObjectURL(await response.blob()), link = document.createElement('a')
    link.href = url; link.download = method === 'sample_sheet' ? 'customers.xlsx' : 'rows-left-out.xlsx'
    link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000)
  })

  // Text and media reach only people who wrote in the last 24 hours; before sending, the page says how many.
  watch(() => [campaign.value?.name, campaign.value?.status, campaign.value?.counts?.total], async () => {
    const now = campaign.value
    reach.value = null
    if (!now?.message || !['Draft', 'Scheduled'].includes(now.status) || !now.counts?.total) return
    try { const found = await coreApi('bulk_campaigns.window', { name: now.name }); if (campaign.value?.name === now.name) reach.value = found } catch (e) { error.value = campaignError(e) }
  })
  let leave = null
  watch(() => campaign.value?.name, name => { leave?.(); leave = name ? subscribeRoom('Relay Campaign', name) : null })
  // Counters apply at once; the rest follows in one read.
  const off = onRealtime(event => {
    if (event.kind === 'campaign_progress' && event.name === campaign.value?.name) { campaign.value = applyProgress(campaign.value, event); reread.schedule('progress') }
    else if (event.kind === 'reconnect' && campaign.value) reread.schedule('reconnect')
  })
  const visible = () => { if (document.visibilityState === 'visible') reread.schedule('visible') }
  document.addEventListener('visibilitychange', visible)
  onBeforeUnmount(() => { off(); leave?.(); reread.dispose(); document.removeEventListener('visibilitychange', visible) })
  return { campaign, busy, error, reach, run, write, open, create, upload, download }
}
