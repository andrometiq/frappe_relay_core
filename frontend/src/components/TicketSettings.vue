<script setup>
import { computed, ref } from 'vue'
import { Button, ErrorMessage, FormControl, toast } from '@relay/ui'
import { coreApi } from '../services/coreApi'
import { useTicketSettings } from '../composables/useTicketSettings'
import { COLOURS, movedNames, removalHint, ticketColour } from '../services/ticketSettings'

const { settings, apply } = useTicketSettings()
const busy = ref(false), error = ref(''), drafts = ref({}), adding = ref({ status: '', type: '', tag: '' })
const sections = computed(() => [
  { kind: 'status', title: 'Statuses', hint: 'Each status is Open or Closed. New tickets start in the first Open status; Close moves a ticket to the first Closed status.', rows: settings.value.statuses },
  { kind: 'type', title: 'Types', hint: 'What a ticket is about. The AI reads the line under a type to choose the right one.', rows: settings.value.types },
  { kind: 'tag', title: 'Tags', hint: 'Short marks on a ticket, as many as it needs. A tag that is off stays on its tickets and is not offered any more.', rows: settings.value.tags },
])
const REOPEN = [['0', 'Never'], ['1', 'Within 1 day'], ...['3', '7', '14', '30'].map(days => [days, `Within ${days} days`])].map(([value, label]) => ({ value, label }))
const typeOptions = computed(() => settings.value.status_types.map(value => ({ value, label: value })))

async function run(call) {
  if (busy.value) return
  busy.value = true; error.value = ''
  try { apply(await call()); toast('Saved') } catch (e) { error.value = e.message }
  finally { busy.value = false }
}
const save = (kind, row, changes) => run(() => coreApi('ticket_settings.save', { kind, name: row.name, label: row.label, ...changes }, true))
function rename(kind, row) {
  const label = (drafts.value[kind + row.name] ?? row.label).trim()
  delete drafts.value[kind + row.name]
  if (label && label !== row.label) save(kind, row, { label })
}
function describe(row) {
  const key = 'about' + row.name, description = (drafts.value[key] ?? row.description ?? '').trim()
  delete drafts.value[key]
  if (description !== (row.description || '')) save('type', row, { description })
}
const add = kind => {
  const label = adding.value[kind].trim()
  if (!label) return
  adding.value[kind] = ''
  run(() => coreApi('ticket_settings.save', { kind, label, ...(kind === 'status' ? { state: 'Open', colour: 'blue' } : {}) }, true))
}
const remove = (kind, row) => run(() => coreApi('ticket_settings.remove', { kind, name: row.name }, true))
function move(kind, rows, index, step) {
  const names = movedNames(rows, index, step)
  if (names) run(() => coreApi('ticket_settings.reorder', { kind, names }, true))
}
</script>

<template>
  <div class="ticket-settings">
    <ErrorMessage :message="error" />
    <section class="workflow-card ticket-settings__list ticket-settings__rules" aria-label="Rules">
      <header><h2 class="font-semibold">Rules</h2></header>
      <label><span>Open a closed ticket again when the customer writes<small>{{ Number(settings.reopen_days) ? 'Counted from the day it was closed. Its owner is told.' : 'Off: a closed ticket stays closed, also when its customer writes.' }}</small></span>
        <select class="page-select" :value="String(settings.reopen_days)" :disabled="busy" @change="run(() => coreApi('ticket_settings.save_reopen_days', { days: $event.target.value }, true))"><option v-for="option in REOPEN" :key="option.value" :value="option.value">{{ option.label }}</option></select></label>
      <label><span>Who takes a ticket without an owner<small>Moving a ticket that has an owner is always for managers.</small></span>
        <select class="page-select" :value="settings.agents_take ? '1' : '0'" :disabled="busy" @change="run(() => coreApi('ticket_settings.save_agents_take', { allowed: $event.target.value }, true))"><option value="1">Everyone</option><option value="0">Managers only</option></select></label>
    </section>
    <section v-for="section in sections" :key="section.kind" class="workflow-card ticket-settings__list" :aria-label="section.title">
      <header><h2 class="font-semibold">{{ section.title }}</h2><p>{{ section.hint }}</p></header>
      <ul>
        <li v-for="(row, index) in section.rows" :key="row.name">
          <div class="ticket-settings__swatches" role="radiogroup" :aria-label="'Colour of ' + row.label">
            <button v-for="colour in COLOURS" :key="colour" type="button" role="radio" :class="['ticket-swatch', 'hit-zone', 'ticket-swatch--' + ticketColour({ ...row, colour })]" :aria-checked="row.colour === colour" :aria-label="colour === 'amber' ? 'Legacy colour (blue for Open, grey otherwise)' : colour" :title="colour === 'amber' ? 'Legacy colour (blue for Open, grey otherwise)' : colour" :disabled="busy" @click="row.colour !== colour && save(section.kind, row, { colour })" />
          </div>
          <FormControl class="ticket-settings__name" :model-value="drafts[section.kind + row.name] ?? row.label" :aria-label="'Name of ' + row.label" :maxlength="section.kind === 'tag' ? 40 : 60" :disabled="busy" @update:model-value="value => drafts[section.kind + row.name] = value" @blur="rename(section.kind, row)" @keydown.enter.prevent="rename(section.kind, row)" />
          <FormControl v-if="section.kind === 'status'" class="ticket-settings__state" type="select" :model-value="row.state" label="Type" :options="typeOptions" :disabled="busy" @update:model-value="state => save('status', row, { state })" />
          <label v-if="section.kind === 'tag'" class="ticket-settings__check"><input type="checkbox" :checked="Boolean(row.enabled)" :aria-label="'Offer the tag ' + row.label" :disabled="busy" @change="save('tag', row, { enabled: $event.target.checked ? 1 : 0 })">On</label>
          <span class="ticket-settings__order">
            <template v-if="section.kind !== 'tag'"><Button class="hit-zone" icon="arrow-up" variant="ghost" :aria-label="'Move ' + row.label + ' up'" title="Move up" :disabled="busy || index === 0" @click="move(section.kind, section.rows, index, -1)" />
            <Button class="hit-zone" icon="arrow-down" variant="ghost" :aria-label="'Move ' + row.label + ' down'" title="Move down" :disabled="busy || index === section.rows.length - 1" @click="move(section.kind, section.rows, index, 1)" /></template>
            <Button class="hit-zone" icon="trash" variant="ghost" :aria-label="'Delete ' + row.label" :title="removalHint(row) || 'Delete'" :disabled="busy || !!row.tickets" @click="remove(section.kind, row)" />
          </span>
          <div v-if="section.kind === 'type'" class="ticket-settings__about">
            <FormControl :model-value="drafts['about' + row.name] ?? row.description ?? ''" :aria-label="'What belongs to ' + row.label" placeholder="What belongs here, in one line" maxlength="300" :disabled="busy" @update:model-value="value => drafts['about' + row.name] = value" @blur="describe(row)" @keydown.enter.prevent="describe(row)" />
            <label class="ticket-settings__check"><input type="checkbox" :checked="Boolean(row.fallback)" :aria-label="row.label + ' is for everything else'" :disabled="busy" @change="save('type', row, { fallback: $event.target.checked ? 1 : 0 })">For everything else</label>
          </div>
        </li>
      </ul>
      <form class="ticket-settings__add" @submit.prevent="add(section.kind)">
        <FormControl v-model="adding[section.kind]" :aria-label="'New ' + section.kind + ' name'" :placeholder="'New ' + section.kind" :maxlength="section.kind === 'tag' ? 40 : 60" :disabled="busy" />
        <Button type="submit" variant="outline" icon-left="plus" :label="'Add ' + section.kind" :disabled="busy" />
      </form>
    </section>
  </div>
</template>

<style scoped>
.ticket-settings { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 420px), 1fr)); gap: 12px; align-items: start; overflow-y: auto; min-height: 0; }
.ticket-settings__list { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.ticket-settings__list header p { font-size: 12px; color: var(--ink-gray-6); }
.ticket-settings__list ul { display: flex; flex-direction: column; gap: 6px; }
.ticket-settings__rules { grid-column:1 / -1; }
.ticket-settings__rules label { display:flex; align-items:center; justify-content:space-between; gap:16px; padding:8px 0; border-top:1px solid var(--outline-gray-2); font-size:13px; }
.ticket-settings__rules label > span { min-width:0; }
.ticket-settings__rules small { display:block; color:var(--ink-gray-6); font-size:12px; }
.ticket-settings__rules select { flex:none; }
.ticket-settings__list li { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 6px 0; border-top: 1px solid var(--outline-gray-2); }
.ticket-settings__swatches { display: flex; flex-wrap:wrap; gap: 8px; }
.ticket-swatch { width: 22px !important; height: 22px !important; min-width: 0 !important; min-height: 0 !important; padding: 0 !important; border-radius: 999px; border: 2px solid transparent; outline: 1px solid var(--outline-gray-3); }
.ticket-swatch[aria-checked=true] { border-color: var(--surface-white); outline: 2px solid var(--ink-gray-8); }
.ticket-swatch--gray { background: var(--ink-gray-4); }
.ticket-swatch--blue { background: var(--ink-blue-3); }
.ticket-swatch--green { background: var(--ink-green-2); }
.ticket-swatch--red { background: var(--ink-red-3); }
.ticket-settings__name { flex: 1 1 140px; min-width: 120px; }
.ticket-settings__about { display:flex; flex-wrap:wrap; align-items:center; gap:8px 12px; flex-basis:100%; }
.ticket-settings__about > :first-child { flex:1 1 220px; }
.ticket-settings__check { display:inline-flex; align-items:center; gap:6px; color:var(--relay-ink-3); font-size:12.5px; cursor:pointer; }
.ticket-settings__check input { width:16px; height:16px; accent-color:var(--relay-accent); }
.ticket-settings__state { flex: 0 0 120px; }
.ticket-settings__state :deep(.relay-select-label) { display: flex; align-items: center; }
.ticket-settings :deep(.relay-field__label) { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
.ticket-settings__order { display: inline-flex; align-items: center; gap: 2px; margin-left: auto; }
.ticket-settings__add { display: flex; gap: 8px; align-items: center; }
.ticket-settings__add > :first-child { flex: 1; }
@media (max-width: 820px) {
  .ticket-settings__swatches { gap: 14px; padding: 4px 2px; }
  .ticket-swatch { width: 24px !important; height: 24px !important; }
  .ticket-settings__order :deep(.relay-button) { width: 32px; height: 32px; padding: 0; }
}
</style>
