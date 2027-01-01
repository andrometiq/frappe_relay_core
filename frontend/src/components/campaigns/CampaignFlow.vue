<script setup>
// The message flow of a campaign: which flow goes on, and what each button of the template does.
import { computed, ref, watch } from 'vue';
import { Badge, Button, Dialog, ErrorMessage } from '@relay/ui';
import RelaySelect from '../RelaySelect.vue';
import { coreApi } from '../../services/coreApi';
import { campaignError } from '../../services/campaignErrors.js';

const props = defineProps({ campaign: Object, busy: Boolean });
const emit = defineEmits(['save', 'control']);
const STOP = 'STOP';
const setup = computed(() => props.campaign.flow);
const editable = computed(() => props.campaign.status === 'Draft');
const choices = ref(null), flow = ref(''), mapping = ref({}), error = ref(''), closing = ref(false);
watch(() => [props.campaign.name, editable.value], async () => {
  choices.value = null; error.value = '';
  if (!editable.value) return;
  const name = props.campaign.name;
  try {
    const rows = await coreApi('campaign_flows.choices', { name });
    if (props.campaign.name === name) choices.value = rows;
  } catch (e) { error.value = campaignError(e); }
}, { immediate: true });
watch(() => [props.campaign.name, setup.value.flow, JSON.stringify(setup.value.mapping)], () => {
  flow.value = setup.value.flow || ''; mapping.value = { ...setup.value.mapping };
}, { immediate: true });
const chosen = computed(() => choices.value?.find((row) => row.value === flow.value));
const steps = computed(() => [...(chosen.value?.steps || []), { value: STOP, label: 'Stop: opt the number out of campaigns' }]);
const open = computed(() => setup.value.buttons.filter((label) => !mapping.value[label]));
const saved = computed(() => flow.value === (setup.value.flow || '') && setup.value.buttons.every((label) => mapping.value[label] === setup.value.mapping[label]));
function choose(value) { flow.value = value; mapping.value = { ...choices.value.find((row) => row.value === value)?.buttons }; }
const states = { Open: ['Running', 'blue'], Paused: ['Paused', 'orange'], Finished: ['Finished', 'green'], Closed: ['Closed', 'gray'] };
const state = computed(() => props.campaign.started_at ? states[setup.value.state] : null);
function close() { closing.value = false; emit('control', 'close'); }
</script>

<template>
  <section class="campaign-flow" aria-label="Message flow">
    <ErrorMessage v-if="error" :message="error" />
    <template v-if="editable">
      <p v-if="choices && !choices.length" class="campaign-flow-hint" role="status">No flow is ready yet. In <a href="#/flows">Flows</a>, create one that starts from a campaign, publish it and enable it.</p>
      <RelaySelect v-else :model-value="flow" label="Flow" :options="choices || []" :disabled="busy || !choices" @update:model-value="choose" />
      <div v-if="flow && choices" class="campaign-flow-buttons">
        <div v-for="label in setup.buttons" :key="label"><span class="campaign-flow-button">{{ label }}</span><RelaySelect v-model="mapping[label]" :label="`When a person taps ${label}`" :options="steps" :disabled="busy" /></div>
      </div>
      <div v-if="flow" class="campaign-flow-save"><Button label="Save flow" variant="solid" :loading="busy" :disabled="open.length > 0 || saved" @click="emit('save', flow, mapping)" />
        <p v-if="open.length" class="campaign-flow-hint" role="status">Choose what {{ open.join(' and ') }} {{ open.length === 1 ? 'does' : 'do' }}.</p>
        <p v-else class="campaign-flow-hint" role="status">{{ saved ? 'Saved. This campaign keeps the flow as it is published now.' : 'Save the flow before you start sending.' }}</p></div>
    </template>
    <template v-else>
      <div class="campaign-flow-state"><strong>{{ setup.title || setup.flow }}</strong><Badge v-if="state" :label="state[0]" :theme="state[1]" />
        <template v-if="state"><Button v-if="setup.state === 'Open'" label="Pause reminders" size="sm" :disabled="busy" @click="emit('control', 'pause')" />
          <Button v-if="setup.state === 'Paused'" label="Resume" variant="solid" size="sm" :disabled="busy" @click="emit('control', 'resume')" />
          <Button v-if="['Open', 'Paused'].includes(setup.state)" label="End the flow" size="sm" :disabled="busy" @click="closing = true" /></template></div>
      <p class="campaign-flow-hint"><template v-for="(step, label, index) in setup.mapping" :key="label">{{ index ? ' · ' : '' }}{{ label }} → {{ setup.steps[step] }}</template></p>
      <p v-if="setup.state === 'Paused'" class="campaign-flow-hint" role="status">No reminder goes out and no time limit ends. Answers still count.</p>
      <p v-if="!setup.enabled" class="campaign-flow-warning" role="alert">This flow is switched off in Flows, so open chats of this campaign will stop.</p>
    </template>
    <Dialog v-model="closing" :options="{ title: 'End the flow for everyone?', size: 'sm' }">
      <p class="campaign-flow-hint">People who have not answered get no more messages and count as Stopped. This cannot be undone.</p>
      <template #actions><Button variant="outline" label="Keep it running" autofocus @click="closing = false" /><Button variant="solid" theme="red" label="End the flow" @click="close" /></template>
    </Dialog>
  </section>
</template>

<style scoped>
.campaign-flow { display: grid; gap: 12px; min-width: 0; font-size: 13px; color: var(--ink-gray-8); }
.campaign-flow-hint { color: var(--ink-gray-6); overflow-wrap: anywhere; }
.campaign-flow-hint a { text-decoration: underline; color: var(--ink-blue-3); }
.campaign-flow-warning { color: var(--relay-warning-ink); background: var(--relay-warning-bg); border-radius: 8px; padding: 8px 12px; }
.campaign-flow-buttons { display: grid; gap: 10px; }
.campaign-flow-buttons > div { display: grid; grid-template-columns: minmax(80px, 160px) minmax(0, 1fr); gap: 12px; align-items: end; }
.campaign-flow-button { justify-self: start; padding: 6px 14px; border: 1px solid var(--outline-gray-3); border-radius: 16px; font-weight: 500; overflow-wrap: anywhere; }
.campaign-flow-save { display: grid; gap: 8px; justify-items: start; }
.campaign-flow-state { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
@media (max-width: 480px) { .campaign-flow-buttons > div { grid-template-columns: minmax(0, 1fr); gap: 6px; } }
</style>
