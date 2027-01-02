// The steps of a flow while a person changes them: what was read, what is open and what is missing. Used by the flow page and by a campaign.
import { computed, reactive, ref } from 'vue'
import { flowValues } from '../services/flowEditor.js'
import { attentionTicks, flowLines, gaps, plainProblem, problemLine } from '../services/flowLines.js'
import { isCampaignFlow } from '../services/flowWaiting.js'

const copy = value => typeof value === 'string' ? JSON.parse(value || 'null') : value && JSON.parse(JSON.stringify(value))
export function useFlowDraft() {
  const draft = ref(null), saved = ref(''), opened = ref(''), tried = ref(false), templates = ref([]), refused = ref({ at: '', errors: [] })
  const nodes = computed(() => draft.value?.nodes || [])
  const now = computed(() => draft.value ? JSON.stringify([flowValues(draft.value), nodes.value.map(step => step._arguments)]) : '')
  const campaign = computed(() => isCampaignFlow(nodes.value))
  const lines = computed(() => draft.value ? flowLines(nodes.value) : [])
  // What the server said holds until the next change.
  const errors = computed(() => [...(tried.value ? gaps(nodes.value) : []), ...(refused.value.at === now.value ? refused.value.errors : [])])
  const problemsOf = key => [...new Set(errors.value.filter(row => problemLine(row, lines.value) === key).map(row => row.message))]

  function load(flow) {
    const steps = copy(flow.nodes)
    for (const step of steps) if (step.kind === 'action') step._arguments = JSON.stringify(step.arguments || {})
    draft.value = { ...flow, nodes: steps, settings: copy(flow.settings) || {} }
    saved.value = now.value; tried.value = false; opened.value = ''; refused.value = { at: '', errors: [] }
  }
  function clear() { draft.value = null; saved.value = ''; opened.value = ''; tried.value = false }
  function open(problem) { opened.value = problemLine(problem, lines.value) }
  function refuse(list) { refused.value = { at: now.value, errors: list.map(row => ({ ...row, message: plainProblem(row.message) })) }; if (list.length) open(list[0]) }
  // Everything filled in? If not, the first open place shows.
  function check() {
    tried.value = true
    const [gap] = gaps(nodes.value)
    if (gap) { open(gap); return false }
    for (const step of nodes.value.filter(item => item.kind === 'action')) {
      try { step.arguments = JSON.parse(step._arguments || '{}') }
      catch { refuse([{ step: step.id, message: 'The values of the action must be JSON, such as {"title": {"var": "title"}}.' }]); return false }
    }
    return true
  }
  return reactive({ draft, nodes, campaign, lines, opened, tried, templates, errors, dirty: computed(() => Boolean(draft.value) && now.value !== saved.value),
    ticks: computed(() => attentionTicks(nodes.value, draft.value?.settings)), problemsOf, load, clear, refuse, check, values: () => flowValues(draft.value) })
}
