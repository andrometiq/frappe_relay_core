<script setup>
import { computed, ref, watch } from 'vue'
import { Button, Dialog, ErrorMessage, FormControl, toast } from '@relay/ui'
import RelaySelect from '../RelaySelect.vue'
import TemplateFields from '../messages/TemplateFields.vue'
import { coreApi } from '../../services/coreApi'
import { randomUUID } from '../../services/crypto'
import { useApprovedTemplates } from '../../composables/useApprovedTemplates'
import { templateParameterDescriptors } from '../../services/templateParameters'
import { isDone, responseBlocked, responseData, responseKinds, responseNotice, windowNote } from '../../services/ticketResponse'
// Replies to the ticket's customer on the ticket's own chat and channel; the sent message is linked to the ticket.
const open = defineModel({ type: Boolean, default: false })
const props = defineProps({ ticket: { type: Object, required: true } })
const emit = defineEmits(['sent'])
const chat = ref(null), kind = ref('text'), text = ref(''), templateId = ref(''), parameters = ref({})
const busy = ref(false), error = ref(''), notice = ref(''), pending = ref(null)
const kinds = computed(() => responseKinds(chat.value))
const { templates, busy: templatesBusy, error: templatesError, load: loadTemplates } = useApprovedTemplates(
  () => open.value && kind.value === 'template' && chat.value?.provider === 'WhatsApp' ? chat.value.channel : '', templateId)
const template = computed(() => templates.value.find(row => row.id === templateId.value))
const descriptors = computed(() => templateParameterDescriptors(template.value))
const templateLabel = computed(() => template.value ? template.value.name + ' · ' + template.value.language : '')
const blocked = computed(() => pending.value ? '' : responseBlocked({ chat: chat.value, kind: kind.value, text: text.value, template: template.value }))
const locked = computed(() => busy.value || !!pending.value)
watch(templateId, () => { parameters.value = {} }, { flush: 'sync' })

async function load() {
  chat.value = null; error.value = ''; notice.value = ''; pending.value = null
  try {
    chat.value = await coreApi('ticket_responses.options', { name: props.ticket.name })
    kind.value = chat.value.kinds[0]
  } catch (e) { error.value = e.message }
}
watch(open, value => { if (value) load() }, { immediate: true })

async function send() {
  busy.value = true; error.value = ''
  try {
    const values = pending.value?.values || { name: props.ticket.name, kind: kind.value, request_key: randomUUID(),
      data: responseData({ kind: kind.value, text: text.value, template: template.value, descriptors: descriptors.value, parameters: parameters.value }) }
    const result = await coreApi('ticket_responses.send', values, true)
    if (isDone(result)) {
      toast(result.status === 'Queued' ? 'Response queued for sending' : 'Response sent')
      text.value = ''; templateId.value = ''; pending.value = null
      emit('sent', result); open.value = false
      return
    }
    pending.value = result.status === 'Rejected' ? null : { ...result, values }
    notice.value = responseNotice(result)
  } catch (e) { error.value = e.message }
  finally { busy.value = false }
}
</script>

<template>
  <Dialog v-model="open" :options="{ title: 'Give response' }" :disable-outside-click-to-close="busy">
    <div class="ticket-response">
      <p v-if="!chat && !error" role="status" class="text-sm">Loading the ticket chat…</p>
      <template v-if="chat">
        <p class="text-sm">To <strong>{{ ticket.contact_title || 'the customer' }}</strong> · {{ chat.label }}</p>
        <blockquote v-if="chat.customer_message" class="ticket-response__quote" aria-label="Customer's last message">{{ chat.customer_message }}</blockquote>
        <p class="text-sm text-ink-gray-6">{{ windowNote(chat) }}</p>
        <RelaySelect v-if="kinds.length > 1" v-model="kind" label="Response type" :options="kinds" :disabled="locked" />
        <FormControl v-if="kind === 'text'" v-model="text" type="textarea" label="Response" :rows="4" maxlength="4096" :disabled="locked" />
        <TemplateFields v-else v-model:template-id="templateId" :templates="templates" :busy="templatesBusy" :error="templatesError"
          :template-label="templateLabel" :parameters="parameters" :channel="chat.channel" :disabled="locked" @retry="loadTemplates()" />
      </template>
      <ErrorMessage :message="error" />
      <Button v-if="error && !chat" label="Retry" :disabled="busy" @click="load" />
      <p v-if="notice" role="status" class="text-sm">{{ notice }}</p>
    </div>
    <template #actions="{ close }">
      <Button label="Cancel" variant="ghost" :disabled="busy" @click="close" />
      <Button :label="pending ? 'Check delivery' : 'Send response'" variant="solid" :loading="busy" :disabled="!!blocked"
        :title="blocked || undefined" @click="send" />
    </template>
  </Dialog>
</template>

<style scoped>
.ticket-response { display:flex; flex-direction:column; gap:16px; }
.ticket-response__quote { margin:0; padding:8px 12px; border-left:3px solid var(--outline-gray-3); background:var(--surface-gray-1); border-radius:4px; font-size:13px; color:var(--ink-gray-7); white-space:pre-wrap; max-height:120px; overflow:auto; }
</style>
