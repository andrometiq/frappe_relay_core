<script setup>
import { computed } from 'vue'
import { Dropdown, FeatherIcon } from '@relay/ui'
import { statusLook } from '../../services/ticketSettings'

// The ticket's status as one button that opens the other statuses; a reader sees the name only.
const props = defineProps({ ticket: { type: Object, required: true }, settings: { type: Object, required: true }, busy: Boolean })
const emit = defineEmits(['pick'])
const look = computed(() => statusLook(props.settings, props.ticket))
const options = computed(() => props.settings.statuses.map(row => ({ value: row.name, label: row.label,
  icon: row.name === props.ticket.ticket_status ? 'check' : undefined, disabled: row.name === props.ticket.ticket_status, onClick: () => emit('pick', row.name) })))
</script>

<template>
  <Dropdown v-if="ticket.can_edit" class="ticket-status" :options="options" touch-targets>
    <button type="button" class="ticket-control hit-zone" :aria-label="'Status: ' + look.label" title="Change status" :disabled="busy"><span class="ticket-dot" :data-theme-colour="look.theme" /><span>{{ look.label }}</span><FeatherIcon name="chevron-down" :size="14" /></button>
  </Dropdown>
  <span v-else class="ticket-control is-static"><span class="ticket-dot" :data-theme-colour="look.theme" /><span>{{ look.label }}</span></span>
</template>
