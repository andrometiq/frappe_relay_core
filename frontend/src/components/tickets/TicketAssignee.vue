<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { Button, FeatherIcon } from '@relay/ui'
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
const takes = computed(() => Boolean(props.ticket.can_take && !props.ticket.assigned_to))
const name = computed(() => props.ticket.assigned_to === me && me ? 'You' : linkedTitle('User', props.ticket.assigned_to, 'No owner'))
const field = computed(() => ({ label: '', placeholder: 'Search colleagues…', search: async (query, signal) =>
  ownerChoices(distinctPeople(await coreApi(...colleagueRequest(props.ticket.contact, query), false, { signal })), { me, owner: props.ticket.assigned_to, query }) }))

async function open() {
  picking.value = true
  await nextTick()
  const input = root.value?.querySelector('input')
  input?.setAttribute('aria-label', 'Give this ticket to')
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
    <template v-else-if="takes">
      <Button class="hit-zone" label="Take it" variant="outline" :disabled="busy" @click="emit('take')" />
      <Button v-if="editable" icon="chevron-down" variant="ghost" class="hit-zone" aria-label="Give this ticket to somebody" title="Give this ticket to somebody" :disabled="busy" @click="open()" />
    </template>
    <component :is="editable ? 'button' : 'span'" v-else-if="ticket.messages" :type="editable ? 'button' : undefined" class="ticket-assignee__name" :class="{ 'hit-zone': editable }" :aria-label="editable ? 'Owner: ' + name : undefined"
      :title="editable ? 'Give this ticket to somebody else' : undefined" :disabled="editable ? busy : undefined" @click="editable && open()">
      <UserAvatar v-if="ticket.assigned_to" :user="ticket.assigned_to" :label="linkedTitle('User', ticket.assigned_to, '')" size="sm" /><FeatherIcon v-else name="user" :size="16" />
      <span>{{ name }}</span><FeatherIcon v-if="editable" name="chevron-down" :size="16" />
    </component>
  </span>
</template>

<style scoped>
.ticket-assignee { display:inline-flex; align-items:center; min-width:0; }
.ticket-assignee__picker { display:block; width:230px; max-width:100%; }
.ticket-assignee__name { display:inline-flex; align-items:center; gap:6px; max-width:220px; border-radius:6px; color:var(--relay-ink-3); font-size:15px; line-height:24px; }
.ticket-assignee__name > span:not(.relay-avatar) { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.ticket-assignee__name > :deep(svg) { flex:none; }
button.ticket-assignee__name:hover:not(:disabled) { color:var(--relay-ink); }
.ticket-assignee__name:focus-visible { outline:2px solid var(--relay-accent); outline-offset:3px; }
.ticket-assignee__name :deep(.relay-avatar) { width:22px; height:22px; font-size:9px; }
.ticket-assignee__name :deep(.relay-avatar[data-status]::after) { display:none; }
</style>
