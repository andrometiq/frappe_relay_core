<script setup>
// Which message goes out: an approved one, a poll, a text or a file. Shows at once what the customer gets.
import { computed, inject, ref, watch } from 'vue'
import { Button, FormControl } from '@relay/ui'
import ChoiceField from '../fields/ChoiceField.vue'
import MessageBubble from '../work/MessageBubble.vue'
import { campaignError } from '../../services/campaignErrors.js'
import { preview, shownTemplate, suggestedTitle, templateOptions } from '../../services/campaignPage.js'
import { approvedTemplates, campaignMessage, messageTypes } from '../../services/campaignProgress.js'
import { coreApi } from '../../services/coreApi.js'
import { channelFeature } from '../../services/enabledChannels'
import { hasManyNumbers, whatsappNumbers } from '../../services/whatsappNumbers'

// `campaign`: the draft whose message changes; without it a new campaign starts. `first`: a template chosen on the flow page.
const props = defineProps({ campaign: Object, first: String, busy: Boolean })
const emit = defineEmits(['save', 'cancel'])
const capabilities = inject('relayCapabilities')
const many = computed(() => !props.campaign && hasManyNumbers(capabilities.value))
const numbers = computed(() => whatsappNumbers(capabilities.value).map(row => ({ value: row.name, label: [row.label, row.address].filter(Boolean).join(' · ') })))
const now = props.campaign
const kind = ref(!now ? 'template' : now.poll ? 'poll' : now.template_name ? 'template' : now.message?.kind === 'image' ? 'photo' : now.message?.kind || 'text')
const channel = ref(now?.channel || ''), text = ref(now?.message?.body || now?.message?.caption || ''), title = ref(''), named = ref(false)
const picked = ref(now?.template_name ? `${now.template_name}|${now.language}` : props.first || ''), rows = ref([]), loading = ref(false), error = ref('')
const templated = computed(() => ['template', 'poll'].includes(kind.value))
// A poll stays a poll and another campaign does not become one: the question belongs to the campaign from its start.
const kinds = computed(() => messageTypes(['photo', 'video', 'document'].filter(name => channelFeature(capabilities.value, 'WhatsApp', 'media.' + name)))
  .filter(row => !now || (now.poll ? row.value === 'poll' : row.value !== 'poll')).map(row => ({ ...row, label: { template: 'An approved message', poll: 'A poll', text: 'A text' }[row.value] || `A ${row.label.toLowerCase()}` })))
const usable = computed(() => rows.value.filter(row => kind.value !== 'poll' || shownTemplate(row).buttons.length))
const field = computed(() => ({ label: 'The message', options: templateOptions(usable.value), loading: loading.value, placeholder: 'Type to search…', readOnly: many.value && !channel.value, initialOptions: picked.value && !rows.value.length ? [{ value: picked.value, label: templateOptions([{ name: picked.value.split('|')[0], language: picked.value.split('|')[1] }])[0].label }] : [] }))
const template = computed(() => rows.value.find(row => `${row.name}|${row.language}` === picked.value))
const message = computed(() => templated.value ? template.value && preview({ template: shownTemplate(template.value) }) : text.value.trim() || kind.value !== 'text' ? preview({ message: { kind: kind.value, body: text.value } }) : null)
watch(() => [many.value, channel.value], async ([several, number]) => {
  rows.value = []
  if (several && !number) return
  loading.value = true; error.value = ''
  try {
    const found = await approvedTemplates(after => coreApi('whatsapp.execute', { operation: 'templates.list', arguments: after ? { after } : {}, ...(number ? { channel: number } : {}) }, true))
    if (channel.value === number) rows.value = found
  } catch (e) { error.value = campaignError(e) } finally { loading.value = false }
}, { immediate: true })
watch(kind, () => { if (templated.value && template.value && !usable.value.includes(template.value)) picked.value = '' })
watch(() => templated.value ? picked.value.split('|')[0] : kinds.value.find(row => row.value === kind.value)?.label.replace('A ', ''), name => { if (!now && !named.value) title.value = name ? suggestedTitle(name) : '' }, { immediate: true })
const open = computed(() => many.value && !channel.value ? 'Choose the number first.' : templated.value && !template.value ? 'Choose a message.' : kind.value === 'text' && !text.value.trim() ? 'Write the text.' : !now && title.value.trim().length < 3 ? 'Give the campaign a name.' : '')
function save() {
  const [template_name, language] = picked.value.split('|')
  emit('save', { ...(now ? {} : { title: title.value.trim(), ...(channel.value ? { channel: channel.value } : {}), ...(kind.value === 'poll' ? { poll: 1 } : kind.value === 'template' ? { usual: 1 } : {}) }), ...(templated.value ? { template_name, language } : { message: campaignMessage(kind.value, text.value) }) })
}
</script>

<template>
  <div class="work-fields">
    <FormControl v-if="many" v-model="channel" type="select" class="work-field" label="WhatsApp number" placeholder="Choose the number" :options="numbers" :disabled="busy" />
    <FormControl v-if="kinds.length > 1" v-model="kind" type="select" class="work-field" label="What we send" :options="kinds" :disabled="busy" />
    <ChoiceField v-if="templated" v-model="picked" class="work-field" :field="field" />
    <p v-if="templated && !loading && !error && !usable.length && !(many && !channel)" class="work-quiet">{{ kind === 'poll' ? 'A poll needs an approved message with a button.' : 'There is no approved message yet.' }} <a class="work-link" href="#/whatsapp">Make one in Templates</a></p>
    <FormControl v-if="!templated" v-model="text" type="textarea" class="work-field" :label="kind === 'text' ? 'The text' : 'The text under it'" placeholder="Hello {{Name}}, your order is ready." maxlength="4096" :disabled="busy" />
    <p v-if="!templated" class="work-quiet">Write <code v-pre>{{Name}}</code> to take a value from that column of your sheet. Only people who wrote to you in the last 24 hours get it.</p>
    <p v-if="error" class="work-problem" role="alert">{{ error }}</p>
    <MessageBubble v-if="message" :message="message" />
    <FormControl v-if="!now" v-model="title" class="work-field" label="Name of this campaign" maxlength="100" :disabled="busy" @input="named = true" />
    <div class="message-foot"><Button :label="now ? 'Use this message' : 'Go on'" icon-left="check" variant="solid" class="work-action" :loading="busy" :disabled="Boolean(open)" @click="save" /><button v-if="now" type="button" class="work-link hit-zone" :disabled="busy" @click="emit('cancel')">Keep the old one</button><span v-if="open && !loading" class="work-quiet">{{ open }}</span></div>
  </div>
</template>

<style scoped>.message-foot { display:flex; flex-wrap:wrap; align-items:center; gap:10px 16px; }</style>
