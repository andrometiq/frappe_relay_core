<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { FeatherIcon } from '@relay/ui'
import UserAvatar from '../UserAvatar.vue'
import ChoiceField from '../fields/ChoiceField.vue'
import { coreApi } from '../../services/coreApi'
import { linkedTitle } from '../../services/linkedTitle'
import { colleagueRequest, distinctPeople } from '../../services/ticketForm'
import { NO_OWNER, ownerChoices } from '../../services/ticketPanel'

// The ticket's owner as one button that turns into a colleague search in place. Tickets with messages wait for their contact.
const props = defineProps({ ticket: { type: Object, required: true }, busy: Boolean })
const emit = defineEmits(['assign', 'take'])
const me = window.frappe?.session?.user || ''
const picking = ref(false), root = ref(null)
const editable = computed(() => props.ticket.can_assign && (props.ticket.contact || !props.ticket.messages?.length))
// Without the right to assign, a ticket without an owner can still be taken.
const takes = computed(() => Boolean(!editable.value && props.ticket.can_take))
const name = computed(() => linkedTitle('User', props.ticket.assigned_to, 'Unassigned'))
const field = computed(() => ({ label: '', placeholder: 'Search colleagues…', search: async (query, signal) =>
  ownerChoices(distinctPeople(await coreApi(...colleagueRequest(props.ticket.contact, query), false, { signal })), { me, owner: props.ticket.assigned_to, query }) }))

async function open() {
  picking.value = true
  await nextTick()
  const input = root.value?.querySelector('input')
  input?.setAttribute('aria-label', 'Assign to')
  input?.focus()
}
async function stop(focus) {
  picking.value = false
  await nextTick()
  if (focus) root.value?.querySelector('button')?.focus()
}
function pick(user) {
  stop(true)
  if (user === me && !props.ticket.assigned_to) emit('take')
  else emit('assign', user === NO_OWNER ? '' : user)
}
watch(() => props.ticket.name, () => { picking.value = false })
</script>

<template>
  <span ref="root" class="ticket-assignee">
    <span v-if="picking" class="ticket-assignee__picker" @keydown.esc.stop.prevent="stop(true)" @focusout="event => !event.currentTarget.contains(event.relatedTarget) && stop(false)"><ChoiceField :model-value="''" :field="field" @update:model-value="pick" /></span>
    <button v-else-if="takes" type="button" class="ticket-control hit-zone" title="Nobody has this ticket yet" :disabled="busy" @click="emit('take')"><FeatherIcon name="user-check" :size="14" /><span>Assign to me</span></button>
    <component :is="editable ? 'button' : 'span'" v-else :type="editable ? 'button' : undefined" class="ticket-control" :class="editable ? 'hit-zone' : 'is-static'" :aria-label="editable ? 'Assigned to: ' + name : undefined"
      :title="editable ? 'Change who owns this ticket' : undefined" :disabled="editable ? busy : undefined" @click="editable && open()">
      <UserAvatar v-if="ticket.assigned_to" :user="ticket.assigned_to" :label="name" size="sm" /><FeatherIcon v-else name="user" :size="14" />
      <span>{{ name }}</span><FeatherIcon v-if="editable" name="chevron-down" :size="14" />
    </component>
  </span>
</template>

<style scoped>
.ticket-assignee { min-width:0; }
.ticket-assignee__picker { display:block; width:220px; max-width:100%; }
.ticket-assignee__picker :deep(input) { height:30px; font-size:13px; }
@media (max-width:768px) { .ticket-assignee__picker { width:170px; } }
</style>
