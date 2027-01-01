<script setup>
// How the people of a message flow campaign answered: counts, a list to filter, and the same list as Excel.
import { computed, ref, watch } from 'vue';
import { Badge, Button, ErrorMessage, FormControl } from '@relay/ui';
import { coreApi } from '../../services/coreApi';
import { campaignError } from '../../services/campaignErrors.js';
import { percent } from '../../services/campaignProgress';
import { resultTheme } from '../../services/flowWaiting.js';
import { useDebouncedSearch } from '../../composables/useDebouncedSearch';
import { useLoadMore } from '../../composables/useLoadMore';
import { dateTime } from '../relativeTime';

const props = defineProps({ campaign: Object });
const flow = computed(() => props.campaign.flow);
const people = computed(() => flow.value.outcomes.reduce((total, row) => total + row.count, 0));
const outcome = ref(''), pick = ref(''), query = ref(''), late = ref(false);
const items = ref([]), next = ref(null), questions = ref([]), busy = ref(false), error = ref('');
// Choice questions filter the list by answer.
const answers = computed(() => flow.value.questions.flatMap((question) => question.answers.map((row) => ({ value: `${question.variable}|${row.answer}`, label: `${row.answer} (${row.count})` }))));
const filters = computed(() => {
  const [variable, ...answer] = pick.value.split('|');
  return { outcome: outcome.value || undefined, late: late.value ? 1 : undefined, ...(pick.value ? { variable, answer: answer.join('|') } : {}), query: query.value.trim() || undefined };
});
let request = 0;
async function load(after) {
  const current = ++request;
  busy.value = true; error.value = '';
  try {
    const page = await coreApi('campaign_flow_report.report', { name: props.campaign.name, ...filters.value, after: after || undefined });
    if (current !== request) return;
    items.value = after ? [...items.value, ...page.items] : page.items; next.value = page.next; questions.value = page.questions;
  } catch (e) { if (current === request) error.value = campaignError(e); }
  finally { if (current === request) busy.value = false; }
}
watch([() => props.campaign.name, outcome, pick, late], () => load(), { immediate: true });
useDebouncedSearch(query, () => load(), () => { ++request; });
// New counts mean new answers. A list the user paged further down stays until they filter again.
watch(() => JSON.stringify([flow.value.outcomes, flow.value.questions, flow.value.late, flow.value.reminders]), () => { if (items.value.length <= 50) load(); });
const sentinel = useLoadMore({ loading: busy, hasMore: next, error, load: () => load(next.value) });
const downloadLink = computed(() => '/api/method/relay_core.campaign_flow_report.download?' + new URLSearchParams(
  Object.entries({ name: props.campaign.name, ...filters.value }).filter(([, value]) => value !== undefined)));
const theme = (value) => resultTheme(value, flow.value.colors);
const chat = (row) => '#/messages?contact=' + encodeURIComponent(row.contact);
const file = (row) => '/api/method/relay_core.campaign_flow_report.document?' + new URLSearchParams({ name: props.campaign.name, row: row.sheet_row });
const problem = (row) => [row.reason, row.reminders_refused ? `${row.reminders_refused} ${row.reminders_refused === 1 ? 'reminder' : 'reminders'} not sent` : ''].filter(Boolean).join(' · ');
const given = (row) => questions.value.map((question) => ({ ...question, ...row.answers[question.variable] })).filter((question) => question.text);
</script>

<template>
  <section class="flow-report" aria-label="Answers">
    <div class="flow-report-outcomes" role="group" aria-label="Results">
      <button v-for="row in flow.outcomes" :key="row.outcome" type="button" :aria-pressed="outcome === row.outcome" @click="outcome = outcome === row.outcome ? '' : row.outcome">
        <Badge :label="row.outcome" :theme="theme(row.outcome)" /><strong>{{ row.count.toLocaleString() }}</strong><small>{{ percent(row.count, people) }}%</small></button>
      <button v-if="flow.late || late" type="button" class="flow-report-late" :aria-pressed="late" title="Answered after the end, and not the same as the result" @click="late = !late">
        <span>Answered late</span><strong>{{ flow.late.toLocaleString() }}</strong><small>{{ (flow.late_answers || []).map((row) => `${row.count} × ${row.answer}`).join(', ') || 'differs from the result' }}</small></button>
    </div>
    <div v-for="question in flow.questions.filter(item => item.answers.length)" :key="question.variable" class="flow-report-question">
      <h4>{{ question.label }}</h4>
      <div v-for="row in question.answers" :key="row.answer" class="flow-report-bar"><span>{{ row.answer }}</span><span class="flow-report-track"><i :style="{ width: percent(row.count, question.answers.reduce((total, item) => total + item.count, 0)) + '%' }" /></span><strong>{{ row.count.toLocaleString() }}</strong></div>
    </div>
    <p class="flow-report-hint" role="status">Reminders sent: {{ flow.reminders.toLocaleString() }}<template v-if="flow.reminders_refused"> · not sent: {{ flow.reminders_refused.toLocaleString() }}</template></p>
    <div class="flow-report-filters">
      <FormControl v-model="outcome" type="select" label="Result" :options="[{ value: '', label: 'All results' }, ...flow.outcomes.map(row => row.outcome)]" />
      <FormControl v-model="pick" type="select" label="Answer" :options="[{ value: '', label: 'All answers' }, ...answers]" />
      <FormControl v-model="query" label="Name or number" placeholder="Search" />
      <FormControl v-model="late" type="checkbox" label="Answered late" />
      <a class="relay-button relay-button--outline" :href="downloadLink" download>Download Excel</a>
    </div>
    <ErrorMessage v-if="error" :message="error" />
    <ul class="flow-report-people" aria-label="People">
      <li v-for="row in items" :key="row.sheet_row">
        <div class="flow-report-person"><strong>{{ row.person || '+' + row.destination }}</strong><small v-if="row.person">+{{ row.destination }}</small></div>
        <Badge :label="row.outcome" :theme="theme(row.outcome)" />
        <p v-if="given(row).length" class="flow-report-given"><span v-for="item in given(row)" :key="item.variable">{{ item.text }} <small>{{ dateTime(item.at) }}</small></span></p>
        <p v-if="row.late_answer" class="flow-report-given flow-report-objection"><span>Answered late: {{ row.late_answer }} <small>{{ dateTime(row.late_at) }}</small></span></p>
        <p v-if="row.reminders_refused || row.reason" class="flow-report-hint flow-report-problem">{{ problem(row) }}</p>
        <p v-if="row.contact || row.document" class="flow-report-links"><a v-if="row.contact" :href="chat(row)" target="_blank" rel="noopener">Open chat</a><a v-if="row.document" :href="file(row)" target="_blank" rel="noopener">{{ row.document }}</a></p>
        <p v-if="row.reminders || row.ended_at" class="flow-report-hint"><template v-if="row.reminders">{{ row.reminders }} {{ row.reminders === 1 ? 'reminder' : 'reminders' }}</template><template v-if="row.reminders && row.ended_at"> · </template><template v-if="row.ended_at">ended {{ dateTime(row.ended_at) }}</template></p>
      </li>
    </ul>
    <p v-if="!items.length && !busy && !error" class="flow-report-hint" role="status">Nobody matches this filter.</p>
    <div v-if="next" ref="sentinel" class="h-px" aria-hidden="true" />
  </section>
</template>

<style scoped>
.flow-report { display: grid; gap: 16px; min-width: 0; font-size: 13px; color: var(--ink-gray-8); }
.flow-report-outcomes { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 10px; }
.flow-report-outcomes button { display: grid; gap: 2px; padding: 10px; text-align: left; border: 1px solid var(--outline-gray-2); border-radius: 8px; background: var(--surface-white); }
.flow-report-outcomes button[aria-pressed=true] { border-color: var(--ink-gray-7); background: var(--surface-gray-2); }
.flow-report-outcomes span, .flow-report-outcomes small { font-size: 12px; color: var(--ink-gray-6); overflow-wrap: anywhere; }
.flow-report-outcomes strong { font-size: 18px; color: var(--ink-gray-9); }
.flow-report-outcomes .relay-badge { justify-self: start; white-space: normal; text-align: left; }
.flow-report-outcomes .flow-report-late { border-color: var(--relay-warning-ink); }
.flow-report-outcomes .flow-report-late > span, .flow-report-objection { color: var(--relay-warning-ink); font-weight: 600; }
.flow-report-objection small { font-weight: 400; }
.flow-report-hint.flow-report-problem { color: var(--relay-warning-ink); }
.flow-report-links { display: flex; flex-wrap: wrap; gap: 4px 16px; }
.flow-report-links a { display: inline-flex; align-items: center; min-height: 28px; color: var(--ink-blue-3); text-decoration: underline; overflow-wrap: anywhere; }
.flow-report-question { display: grid; gap: 6px; }
.flow-report-question h4 { font-size: 13px; font-weight: 600; overflow-wrap: anywhere; }
.flow-report-bar { display: grid; grid-template-columns: minmax(90px, 1fr) minmax(0, 2fr) 48px; gap: 10px; align-items: center; }
.flow-report-bar > span:first-child { overflow-wrap: anywhere; }
.flow-report-bar strong { text-align: right; }
.flow-report-track { height: 8px; border-radius: 4px; background: var(--surface-gray-2); overflow: hidden; }
.flow-report-track i { display: block; height: 100%; border-radius: 4px; background: #4377b9; }
.flow-report-hint { color: var(--ink-gray-6); font-size: 12px; }
.flow-report-filters { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 140px), 1fr)); gap: 10px; align-items: end; }
.flow-report-filters .relay-checkbox-field { min-height: 32px; align-self: end; }
.flow-report-filters .relay-button { text-decoration: none; justify-content: center; }
.flow-report-people { display: grid; margin: 0; padding: 0; list-style: none; }
.flow-report-people li { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 4px 12px; align-items: center; padding: 10px 0; border-bottom: 1px solid var(--outline-gray-1); }
.flow-report-people p { grid-column: 1 / -1; }
.flow-report-person { display: flex; flex-wrap: wrap; gap: 2px 8px; align-items: baseline; min-width: 0; overflow-wrap: anywhere; }
.flow-report-people small { color: var(--ink-gray-6); font-size: 12px; }
.flow-report-given { display: flex; flex-wrap: wrap; gap: 4px 16px; }
@media (max-width: 768px) { .flow-report-filters :deep(.relay-select) { height: 44px; } .flow-report-filters :deep(.relay-select-label) { display: block; line-height: 42px; padding-block: 0; } }
</style>
