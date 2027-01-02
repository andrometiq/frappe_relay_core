<script setup>
import { ref } from 'vue'
import { Button, ErrorMessage, FeatherIcon, TextInput } from '@relay/ui'
import LoadingRows from '../LoadingRows.vue'

// A full-width list of campaigns or flows, as calm as the ticket list. `columns` are the two texts on the right.
defineProps({ title: { type: String, required: true }, create: String, columns: { type: Array, required: true }, items: { type: Array, required: true }, busy: Boolean, error: String, empty: String, hint: String })
const query = defineModel('query', { type: String, default: '' })
defineEmits(['create', 'open', 'retry'])
const root = ref(null)
function walk(event, step) { const rows = [...event.currentTarget.querySelectorAll('button')]; rows[rows.indexOf(document.activeElement) + step]?.focus() }
defineExpose({ focusRow: name => [...root.value?.querySelectorAll('[data-name]') || []].find(row => row.dataset.name === name)?.focus({ preventScroll: true }) })
</script>

<template>
  <section ref="root" class="work-list" :aria-label="title">
    <header><h1>{{ title }}</h1>
      <TextInput v-model="query" class="work-list__search" type="search" placeholder="Search" :aria-label="'Search ' + title.toLowerCase()" maxlength="80"><template #prefix><FeatherIcon name="search" /></template></TextInput>
      <Button v-if="create" :label="create" icon-left="plus" variant="solid" class="work-action work-list__new" @click="$emit('create')" /><slot name="menu" /></header>
    <slot name="note" />
    <div v-if="error" class="work-list__error"><ErrorMessage :message="error" /><Button label="Try again" variant="outline" :disabled="busy" @click="$emit('retry')" /></div>
    <LoadingRows v-if="busy && !items.length" :label="'Loading ' + title.toLowerCase()" :count="6" />
    <template v-if="items.length">
      <div class="work-list__columns" aria-hidden="true"><span>{{ columns[0] }}</span><span>{{ columns[1] }}</span><span>{{ columns[2] }}</span></div>
      <ul :aria-busy="busy" @keydown.down.prevent="walk($event, 1)" @keydown.up.prevent="walk($event, -1)">
        <li v-for="row in items" :key="row.name"><button type="button" :data-name="row.name" @click="$emit('open', row)">
          <span class="work-list__name"><strong>{{ row.title }}</strong><small>{{ row.detail }}</small></span><span class="work-list__time" :class="{ 'is-quiet': row.time.quiet }">{{ row.time.text }}</span><span class="work-list__now" :class="{ 'is-urgent': row.now.urgent }">{{ row.now.text }}</span></button></li>
      </ul>
    </template>
    <div v-else-if="!busy && !error" class="page-empty"><strong>{{ query ? 'Nothing found' : empty }}</strong><span v-if="!query && hint">{{ hint }}</span></div>
    <slot />
  </section>
</template>

<style scoped>
.work-list { display:flex; flex:1; flex-direction:column; min-width:0; min-height:0; padding:28px 56px; overflow-y:auto; background:var(--relay-layer); color:var(--relay-ink); scrollbar-width:thin; scrollbar-color:var(--relay-stroke-strong) transparent; }
.work-list > * { flex:none; }
header { display:flex; align-items:center; gap:12px; margin-bottom:22px; }
h1 { flex:1; min-width:0; font-size:24px; font-weight:600; line-height:32px; }
.work-list__search { width:240px; }
.work-list__search.relay-input-shell, .work-list__search :deep(.relay-input-shell) { min-height:36px; border-radius:8px; }
.work-list__error { display:flex; align-items:center; gap:12px; padding-bottom:16px; }
.work-list__columns, li button { display:grid; grid-template-columns:minmax(0,1fr) 190px 170px; gap:0 20px; align-items:center; border-bottom:1px solid var(--relay-stroke); }
.work-list__columns { min-height:36px; color:var(--relay-ink-3); font-size:12px; font-weight:500; }
.work-list__columns > :last-child { text-align:right; }
li button { width:100%; min-height:82px; font-size:14px; line-height:20px; text-align:left; }
li button:hover { background:color-mix(in srgb,var(--relay-ink) 3%,transparent); box-shadow:-12px 0 0 color-mix(in srgb,var(--relay-ink) 3%,transparent),12px 0 0 color-mix(in srgb,var(--relay-ink) 3%,transparent); }
li button:focus-visible { outline:2px solid var(--relay-accent); outline-offset:-2px; border-radius:6px; }
.work-list__name { min-width:0; }
.work-list__name > * { display:block; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.work-list__name strong { font-size:15px; font-weight:600; line-height:22px; }
.work-list__name small { color:var(--relay-ink-3); font-size:13px; }
.work-list__time.is-quiet, .work-list__now { color:var(--relay-ink-3); }
.work-list__now { text-align:right; }
.work-list__now.is-urgent { color:var(--relay-warning-ink); font-weight:600; }
@media (max-width:1100px) { .work-list { padding-inline:28px; } .work-list__columns, li button { grid-template-columns:minmax(0,1fr) 150px 140px; } }
@media (max-width:820px) {
  .work-list { padding:8px 16px 24px; }
  header { gap:4px; margin-bottom:8px; }
  h1 { position:absolute; width:1px; height:1px; overflow:hidden; clip-path:inset(50%); }
  .work-list__columns { display:none; }
  .work-list__search { flex:1; width:auto; }
  .work-list__new { width:44px; padding:0; }
  .work-list__new :deep(.relay-button__label) { position:absolute; width:1px; height:1px; overflow:hidden; clip-path:inset(50%); }
  li button { grid-template-columns:minmax(0,1fr) auto; gap:2px 12px; padding:13px 0; }
  .work-list__name { grid-column:1 / -1; }
  .work-list__name strong { white-space:normal; }
  .work-list__time, .work-list__now { font-size:13px; }
}
</style>
