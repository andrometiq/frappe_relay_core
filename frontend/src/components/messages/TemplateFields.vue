<script setup>
import { computed } from "vue";
import { Button, ErrorMessage, FormControl } from "@relay/ui";
import ChoiceField from "../fields/ChoiceField.vue";
import TemplateMediaField from "./TemplateMediaField.vue";
import { templateParameterDescriptors, templateRendering } from "../../services/templateParameters";
// The approved template picker, its values and a preview with the filled values.
// `parameters` is the parent's values object; the fields fill it in place. `channel` uploads header files.
const props = defineProps({ templates: Array, busy: Boolean, error: String, templateLabel: String,
  parameters: Object, channel: String, disabled: Boolean });
const templateId = defineModel("templateId", { type: String, default: "" });
const emit = defineEmits(["retry"]);
const template = computed(() => props.templates.find(row => row.id === templateId.value));
const descriptors = computed(() => templateParameterDescriptors(template.value));
const rendering = computed(() => template.value ? templateRendering(template.value, descriptors.value, props.parameters) : null);
</script>
<template>
  <p v-if="busy" role="status">Loading approved templates…</p>
  <ErrorMessage :message="error" />
  <Button v-if="error" label="Retry templates" @click="emit('retry')" />
  <p v-else-if="!busy && !templates.length" class="text-sm text-ink-gray-5">No approved templates yet. Ask a manager to add one in Templates.</p>
  <ChoiceField v-if="templates.length || templateId" v-model="templateId" :field="{ label: 'Template', placeholder: 'Search templates…', options: templates.map(row => ({ value: row.id, label: row.name + ' · ' + row.language })), initialOptions: templateId && templateLabel ? [{ value: templateId, label: templateLabel }] : [], readOnly: disabled, loading: busy, error }"
    /><template v-for="field in descriptors" :key="field.key">
    <TemplateMediaField v-if="field.kind === 'media'" v-model="parameters[field.key]" :field="field"
      :channel="channel" :disabled="disabled" />
    <FormControl v-else :label="field.label" v-model="parameters[field.key]" :disabled="disabled" />
  </template>
  <div v-if="rendering" class="flex flex-col gap-1 whitespace-pre-wrap rounded-lg bg-surface-gray-2 p-3 text-sm" aria-label="Template preview">
    <strong v-if="rendering.header">{{ rendering.header }}</strong>
    <img v-if="rendering.media === 'image' && rendering.mediaUrl" :key="rendering.mediaUrl" :src="rendering.mediaUrl" alt="Image header" class="max-h-40 w-full rounded object-cover" referrerpolicy="no-referrer" @error="$event.target.remove()" />
    <em v-else-if="rendering.media" class="capitalize">{{ rendering.media }} header</em>
    <p>{{ rendering.body }}</p>
    <small v-if="rendering.footer" class="text-ink-gray-5">{{ rendering.footer }}</small>
    <span v-for="(button, index) in rendering.buttons" :key="index" class="rounded border border-outline-gray-2 px-2 py-1 text-center">{{ button.text }}</span>
  </div>
</template>
