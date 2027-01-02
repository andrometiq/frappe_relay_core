<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { Button } from '@relay/ui'
import ChoiceField from '../fields/ChoiceField.vue'
import { coreApi } from '../../services/coreApi'
import { linkedTitle } from '../../services/linkedTitle'
import { distinctPeople } from '../../services/ticketForm'
import { groupLevels, listValues } from '../../services/ticketList'
import { useMobileLayout } from '../../composables/useMobileLayout'

// The filters behind the one Filter button: a popover under it, a bottom sheet on a phone. `own` hides the owner.
const props = defineProps({ anchor: Object, filters: { type: Object, required: true }, own: Boolean, settings: { type: Object, required: true }, businessTypes: { type: Array, default: () => [] } })
const emit = defineEmits(['pick'])
const open = defineModel('open', { type: Boolean, default: false })
const isMobile = useMobileLayout()
const panel = ref(null), position = ref({})
const types = computed(() => listValues(props.filters.ticket_type)), tags = computed(() => listValues(props.filters.tags))
const option = row => ({ value: row.name, label: row.label })
const typeField = computed(() => ({ label: 'Type', placeholder: 'Any type', options: props.settings.types.map(option) }))
const tagField = computed(() => ({ label: 'Tags', placeholder: 'Any tag', options: props.settings.tags.map(row => ({ value: row.label, label: row.label })) }))
const ownerField = computed(() => ({ label: 'Owner', placeholder: 'Anyone', initialOptions: props.filters.assigned_to ? [{ value: props.filters.assigned_to, label: linkedTitle('User', props.filters.assigned_to) }] : [],
  search: async (query, signal) => distinctPeople(await coreApi('tickets.colleagues', { query }, false, { signal })) }))
const ownerShown = computed(() => props.filters.assigned_to ? [props.filters.assigned_to] : [])

// The groups of the chosen business type, one field for each level; a level shows once the one above it is chosen.
const business = computed(() => props.filters.business_type || (props.businessTypes.length === 1 ? props.businessTypes[0].value : ''))
const levels = computed(() => groupLevels(props.filters.group_path)), groups = ref([])
let request = 0
const groupRows = async (path, query, signal) => {
  const page = await coreApi('business_groups.directory', { doctype: business.value, path: JSON.stringify(path), query }, false, { signal })
  return { field: page.field, items: page.items.filter(row => row.value).map(row => ({ value: row.value, label: row.label || row.value })) }
}
watch(() => open.value && business.value && JSON.stringify([business.value, levels.value]), async key => {
  const current = ++request, shown = []
  if (!key) { groups.value = []; return }
  for (let depth = 0; depth <= levels.value.length; depth++) {
    const path = levels.value.slice(0, depth).map(row => row.value), chosen = levels.value[depth]?.value
    const { field, items } = await groupRows(path, '').catch(() => ({}))
    if (current !== request) return
    if (!field || !items.length) break
    const label = field.replaceAll('_', ' ')
    shown.push({ name: field, chosen, field: { label: label[0].toUpperCase() + label.slice(1), placeholder: 'Any', initialOptions: chosen ? [{ value: chosen, label: items.find(row => row.value === chosen)?.label || chosen }] : items,
      search: async (query, signal) => (await groupRows(path, query, signal)).items } })
  }
  groups.value = shown
})
function pickGroup(depth, value) {
  const path = [...levels.value.slice(0, depth), ...(value ? [{ field: groups.value[depth].name, value }] : [])]
  emit('pick', { business_type: business.value, group_path: path.length ? JSON.stringify(path) : undefined })
}

// The popover is fixed to the button, so the scrolling list never clips it.
function place() {
  const box = props.anchor?.getBoundingClientRect()
  if (!box || isMobile.value) return
  const width = Math.min(320, innerWidth - 16)
  position.value = { left: Math.max(8, Math.min(box.right - width, innerWidth - width - 8)) + 'px', top: box.bottom + 6 + 'px', width: width + 'px' }
}
// The results of a field float in the page body, outside the panel.
function outside(event) {
  if (panel.value?.contains(event.target) || props.anchor?.contains(event.target) || event.target.closest?.('.choice-results')) return
  open.value = false
}
function leave() { open.value = false; nextTick(() => props.anchor?.focus()) }
function stopListening() { document.removeEventListener('pointerdown', outside); removeEventListener('resize', place) }
watch(open, async value => {
  stopListening()
  if (!value) return
  place()
  document.addEventListener('pointerdown', outside)
  addEventListener('resize', place)
  await nextTick()
  panel.value?.focus()
})
onBeforeUnmount(stopListening)
</script>

<template>
  <Teleport to=".v1-shell" defer>
    <Transition name="relay-fade"><button v-if="open && isMobile" type="button" class="mobile-sheet-backdrop" aria-label="Close filters" @click="open = false" /></Transition>
    <Transition :name="isMobile ? 'relay-sheet' : ''">
      <div v-if="open" ref="panel" tabindex="-1" :class="['ticket-filters', isMobile ? 'mobile-sheet' : 'number-pop']" :style="isMobile ? undefined : position" role="dialog" aria-label="Filter tickets" :aria-modal="isMobile || undefined" @keydown.esc="event => !event.defaultPrevented && leave()">
        <span v-if="isMobile" class="mobile-sheet-handle" aria-hidden="true" />
        <ChoiceField :field="typeField" :model-value="types" multiple @update:model-value="value => emit('pick', { types: value })" />
        <ChoiceField v-if="settings.tags.length" :field="tagField" :model-value="tags" multiple @update:model-value="value => emit('pick', { tags: value })" />
        <ChoiceField v-if="!own" :field="ownerField" :model-value="ownerShown" multiple @update:model-value="value => emit('pick', { assigned_to: value.at(-1) })" />
        <label v-if="businessTypes.length > 1" class="ticket-filters__business">Business type
          <select class="page-select" :value="filters.business_type || ''" @change="emit('pick', { business_type: $event.target.value || undefined })"><option value="">Any</option><option v-for="row in businessTypes" :key="row.value" :value="row.value">{{ row.label }}</option></select>
        </label>
        <ChoiceField v-for="(row, depth) in groups" :key="business + row.name" :field="row.field" :model-value="row.chosen ? [row.chosen] : []" multiple @update:model-value="value => pickGroup(depth, value.at(-1))" />
        <Button variant="solid" label="Show tickets" @click="leave" />
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.ticket-filters { display:flex; flex-direction:column; gap:14px; padding:16px; }
.ticket-filters.number-pop { max-height:80vh; }
.ticket-filters:focus { outline:0; }
.ticket-filters__business { display:flex; flex-direction:column; gap:6px; color:var(--relay-ink-3); font-size:12px; }
.ticket-filters__business select { max-width:none; height:32px; }
@media (max-width:820px) { .ticket-filters :deep(input), .ticket-filters__business select { height:44px; font-size:16px; } .ticket-filters > .relay-button { min-height:44px; } }
</style>
