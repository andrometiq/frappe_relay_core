<script setup>
import { FeatherIcon } from '@relay/ui'
// A message as the customer gets it: the file, the text with its values and the buttons. `message` is preview() of campaignPage.js.
defineProps({ message: { type: Object, required: true }, title: { type: String, default: 'What the customer gets' } })
</script>

<template>
  <section class="work-box" :aria-label="title">
    <h3>{{ title }}</h3>
    <div class="message-bubble"><div v-if="message.file" class="message-bubble__file"><FeatherIcon :name="message.file.icon" :size="18" /><b>{{ message.file.label }}</b></div>
      <p v-if="message.parts.length"><template v-for="(part, index) in message.parts" :key="index"><span v-if="part.value" class="message-bubble__value" title="Comes from your sheet">{{ part.text }}</span><template v-else>{{ part.text }}</template></template></p></div>
    <div v-if="message.buttons.length" class="work-answers"><span v-for="label in message.buttons" :key="label" class="work-answer">{{ label }}</span></div>
  </section>
</template>

<style scoped>
.message-bubble { width:fit-content; max-width:440px; margin:10px 0 0; padding:12px 14px; border-radius:4px 14px 14px 14px; background:var(--relay-layer); box-shadow:0 1px 2px rgba(0,0,0,.06); font-size:15px; line-height:22px; }
.message-bubble__file { display:flex; align-items:center; gap:8px; padding:9px 10px; border-radius:8px; background:var(--relay-layer-strong); }
.message-bubble__file b { font-weight:600; overflow-wrap:anywhere; }
.message-bubble__file + p { margin-top:8px; }
p { white-space:pre-wrap; overflow-wrap:anywhere; }
.message-bubble__value { padding:0 5px; border-radius:5px; background:var(--relay-accent-soft); color:var(--relay-accent-text); }
.work-answers { margin-top:10px; }
</style>
