<script setup>
import { computed, ref, watch } from 'vue'
import { Button, Dialog, ErrorMessage, FeatherIcon, FormControl, toast } from '@relay/ui'
import RelaySelect from '../RelaySelect.vue'
import TemplateFields from '../messages/TemplateFields.vue'
import { coreApi } from '../../services/coreApi'
import { randomUUID } from '../../services/crypto'
import { useApprovedTemplates } from '../../composables/useApprovedTemplates'
import { templateParameterDescriptors } from '../../services/templateParameters'
import { ticketChannel } from '../../services/ticketPanel'
import { isDone, responseBlocked, responseData, responseKinds, responseNotice, windowNote } from '../../services/ticketResponse'

// Replies to the ticket's customer on the ticket's own chat and channel; the sent message is linked to the ticket.
const open = defineModel({ type: Boolean, default: false })
const props = defineProps({ ticket: { type: Object, required: true } })
const emit = defineEmits(['sent'])
const chat = ref(null), kind = ref('text'), text = ref(''), templateId = ref(''), parameters = ref({})
const busy = ref(false), error = ref(''), notice = ref(''), pending = ref(null)
const kinds = computed(() => responseKinds(chat.value))
const channelMeta = computed(() => ticketChannel(props.ticket, chat.value))
const dialogTitle = computed(() => channelMeta.value.provider ? channelMeta.value.label : 'Reply to customer')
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
    kind.value = chat.value.kinds[0] || ''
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
  <Dialog v-model="open" :options="{ title: dialogTitle }" :disable-outside-click-to-close="busy">
    <div class="ticket-response">
      <p v-if="!chat && !error" role="status" class="text-sm text-ink-gray-6">Loading the ticket chat…</p>
      <template v-if="chat">
        <div class="ticket-response__target">
          <span class="ticket-response__channel" :class="'is-' + channelMeta.tone">
            <FeatherIcon :name="channelMeta.icon" :size="13" />
            <span>{{ channelMeta.badge || chat.provider }}</span>
          </span>
          <span class="ticket-response__who">To <strong>{{ ticket.contact_title || 'the customer' }}</strong> · {{ chat.label }}</span>
        </div>
        <blockquote v-if="chat.customer_message" class="ticket-response__quote" aria-label="Customer's last message">{{ chat.customer_message }}</blockquote>
        <p class="ticket-response__window">{{ windowNote(chat) }}</p>
        <RelaySelect v-if="kinds.length > 1" v-model="kind" label="Response type" :options="kinds" :disabled="locked" />
        <FormControl v-if="kind === 'text'" v-model="text" type="textarea" label="Response" :rows="4" maxlength="4096" :disabled="locked"
          :placeholder="`Write a ${channelMeta.badge || 'direct'} reply…`" />
        <TemplateFields v-else-if="kind === 'template'" v-model:template-id="templateId" :templates="templates" :busy="templatesBusy" :error="templatesError"
          :template-label="templateLabel" :parameters="parameters" :channel="chat.channel" :disabled="locked" @retry="loadTemplates()" />
      </template>
      <ErrorMessage :message="error" />
      <Button v-if="error && !chat" label="Retry" :disabled="busy" @click="load" />
      <p v-if="notice" role="status" class="ticket-response__notice">{{ notice }}</p>
    </div>
    <template #actions="{ close }">
      <Button label="Cancel" variant="ghost" :disabled="busy" @click="close" />
      <Button :label="pending ? 'Check delivery' : (channelMeta.provider ? channelMeta.label : 'Send response')"
        :class="['ticket-response__send', 'is-' + channelMeta.tone]"
        variant="solid" :icon-left="channelMeta.icon" :loading="busy" :disabled="!!blocked"
        :title="blocked || undefined" @click="send" />
    </template>
  </Dialog>
</template>

<style scoped>
.ticket-response { display:flex; flex-direction:column; gap:14px; }
.ticket-response__target { display:flex; flex-wrap:wrap; align-items:center; gap:8px; font-size:13px; color:var(--relay-ink-2); }
.ticket-response__who { min-width:0; }
.ticket-response__who strong { color:var(--relay-ink); font-weight:600; }
.ticket-response__channel { display:inline-flex; align-items:center; gap:5px; height:22px; padding:0 8px; border-radius:999px; font-size:11.5px; font-weight:600; white-space:nowrap; }
.ticket-response__channel.is-wa { background:var(--surface-green-1); color:var(--relay-whatsapp); }
.ticket-response__channel.is-email { background:var(--surface-blue-1); color:var(--relay-accent-text); }
.ticket-response__channel.is-tg { background:color-mix(in srgb, var(--relay-telegram) 14%, transparent); color:var(--relay-telegram); }
.ticket-response__channel.is-default { background:var(--surface-gray-2); color:var(--relay-ink-2); }
.ticket-response__quote { margin:0; padding:9px 12px; border-left:3px solid var(--outline-gray-3); background:var(--surface-gray-1); border-radius:6px; font-size:13px; color:var(--ink-gray-7); white-space:pre-wrap; max-height:120px; overflow:auto; }
.ticket-response__window { font-size:12.5px; color:var(--relay-ink-3); }
.ticket-response__notice { font-size:12.5px; padding:8px 10px; border-radius:6px; background:var(--surface-gray-1); border:1px solid var(--relay-stroke); color:var(--relay-ink-2); }
.ticket-response__send.is-wa { background:#16a34a; border-color:#16a34a; color:#fff; }
.ticket-response__send.is-wa:hover:not(:disabled) { background:#15803d; border-color:#15803d; }
.ticket-response__send.is-email { background:#2563eb; border-color:#2563eb; color:#fff; }
.ticket-response__send.is-email:hover:not(:disabled) { background:#1d4ed8; border-color:#1d4ed8; }
.ticket-response__send.is-tg { background:#0284c7; border-color:#0284c7; color:#fff; }
.ticket-response__send.is-tg:hover:not(:disabled) { background:#0369a1; border-color:#0369a1; }
</style>
