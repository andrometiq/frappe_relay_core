<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { Button, ErrorMessage, FeatherIcon, FormControl, TextInput } from "@relay/ui";
import TemplateMediaField from "./TemplateMediaField.vue";
import { coreApi } from "../../services/coreApi";
import { randomUUID, sha256Hex } from "../../services/crypto";
import { useApprovedTemplates } from "../../composables/useApprovedTemplates";
import {
  buildTemplateComponents,
  templateParameterDescriptors,
  templatePreview,
  templateRendering,
} from "../../services/templateParameters";

const props = defineProps({
  source: { type: Object, required: true },
  businessDoctype: { type: String, default: "" },
  businessName: { type: String, default: "" },
  disabled: Boolean,
});
const emit = defineEmits(["close", "sent", "fallback"]);

const query = ref("");
const category = ref("ALL");
const templateId = ref("");
const parameters = ref({});
const sending = ref(false);
const error = ref("");
const endpointLoading = ref(false);
const matchedEndpoint = ref(null);
let endpointGen = 0;

const channelName = computed(() => props.source?.channel || "");
const {
  templates,
  busy: templatesBusy,
  error: templatesError,
  load: loadTemplates,
} = useApprovedTemplates(() => channelName.value || "default", templateId);

const categories = computed(() => {
  const seen = new Set();
  for (const row of templates.value) {
    const cat = String(row.category || "").toUpperCase();
    if (cat) seen.add(cat);
  }
  const order = ["UTILITY", "MARKETING", "AUTHENTICATION"];
  const list = [...order.filter((c) => seen.has(c)), ...[...seen].filter((c) => !order.includes(c))];
  return [{ value: "ALL", label: "All" }, ...list.map((c) => ({ value: c, label: c[0] + c.slice(1).toLowerCase() }))];
});

const filteredTemplates = computed(() => {
  const needle = query.value.trim().toLowerCase();
  return templates.value.filter((row) => {
    if (category.value !== "ALL" && String(row.category || "").toUpperCase() !== category.value) return false;
    if (!needle) return true;
    const preview = templatePreview(row, templateParameterDescriptors(row), {}).toLowerCase();
    return (
      String(row.name || "").toLowerCase().includes(needle) ||
      String(row.language || "").toLowerCase().includes(needle) ||
      preview.includes(needle)
    );
  });
});

const selectedTemplate = computed(() => templates.value.find((row) => row.id === templateId.value) || null);
const descriptors = computed(() => (selectedTemplate.value ? templateParameterDescriptors(selectedTemplate.value) : []));
const rendering = computed(() =>
  selectedTemplate.value ? templateRendering(selectedTemplate.value, descriptors.value, parameters.value) : null,
);

watch(templateId, () => {
  parameters.value = {};
  error.value = "";
});

async function resolveEndpoint() {
  const contact = props.source?.relay_contact;
  if (!contact) return;
  const gen = ++endpointGen;
  endpointLoading.value = true;
  error.value = "";
  try {
    const rows = await coreApi("conversation_start.options", {
      contact,
      ...(props.businessDoctype ? { business_doctype: props.businessDoctype } : {}),
      ...(props.businessName ? { business_name: props.businessName } : {}),
    });
    if (gen !== endpointGen) return;
    const whatsappRows = (rows || []).filter((row) => row.provider === "WhatsApp");
    const exact = whatsappRows.find(
      (row) =>
        row.channel === channelName.value &&
        (!props.source?.sender_endpoint || String(row.label || "").includes(props.source.sender_endpoint)),
    );
    matchedEndpoint.value = exact || whatsappRows.find((row) => row.channel === channelName.value) || whatsappRows[0] || null;
  } catch (e) {
    if (gen === endpointGen) error.value = e.message;
  } finally {
    if (gen === endpointGen) endpointLoading.value = false;
  }
}

onMounted(resolveEndpoint);
watch(() => [props.source?.relay_contact, props.source?.channel, props.businessDoctype, props.businessName], resolveEndpoint);
onBeforeUnmount(() => { ++endpointGen; });

function snippet(row) {
  const text = templatePreview(row, templateParameterDescriptors(row), {});
  return text.length > 120 ? text.slice(0, 120) + "…" : text;
}

const canSendTemplate = computed(
  () => !props.disabled && !sending.value && !endpointLoading.value && !!selectedTemplate.value && !!matchedEndpoint.value,
);

async function sendTemplate() {
  if (!canSendTemplate.value) return;
  sending.value = true;
  error.value = "";
  try {
    const components = buildTemplateComponents(descriptors.value, parameters.value);
    const data = {
      name: selectedTemplate.value.name,
      language: selectedTemplate.value.language,
      components,
    };
    const payload = {
      contact: props.source.relay_contact,
      endpoint: matchedEndpoint.value.value,
      kind: "template",
      data,
      ...(props.businessDoctype ? { business_doctype: props.businessDoctype } : {}),
      ...(props.businessName ? { business_name: props.businessName } : {}),
      ...(channelName.value ? { channel: channelName.value } : {}),
    };
    const storageKey = "relay-inline-tpl-" + sha256Hex(JSON.stringify(payload));
    let key = sessionStorage.getItem(storageKey);
    if (!key) {
      key = randomUUID();
      sessionStorage.setItem(storageKey, key);
    }
    const result = await coreApi("conversation_start.send", { ...payload, request_key: key }, true);
    if (["Submitted", "Queued"].includes(result.status)) {
      sessionStorage.removeItem(storageKey);
      emit("sent", { contact: props.source.relay_contact, message: result.message, status: result.status });
      emit("close");
    } else {
      error.value = result.error || "Template send was not confirmed. Check Deliveries or try again.";
    }
  } catch (e) {
    error.value = e.message;
  } finally {
    sending.value = false;
  }
}
</script>

<template>
  <section class="inline-template-drawer" aria-label="Send approved template" @keydown.esc.stop="emit('close')">
    <header class="tpl-drawer-head">
      <div class="tpl-drawer-title">
        <FeatherIcon name="file-text" :size="15" />
        <strong>Approved templates</strong>
        <span v-if="templates.length" class="tpl-count">{{ filteredTemplates.length }}</span>
      </div>
      <div class="tpl-drawer-actions">
        <button type="button" class="tpl-link-btn hit-zone" @click="emit('fallback')">Full dialog</button>
        <Button class="hit-zone" icon="x" variant="ghost" size="xs" aria-label="Close templates" title="Close templates" @click="emit('close')" />
      </div>
    </header>

    <div class="tpl-drawer-controls">
      <TextInput v-model="query" type="search" placeholder="Search templates by name or text…" aria-label="Search templates" maxlength="80">
        <template #prefix><FeatherIcon name="search" :size="14" /></template>
      </TextInput>
      <div v-if="categories.length > 1" class="tpl-cats" role="tablist" aria-label="Template category">
        <button v-for="cat in categories" :key="cat.value" type="button" role="tab" class="tpl-cat hit-zone"
          :aria-selected="category === cat.value" @click="category = cat.value">
          {{ cat.label }}
        </button>
      </div>
    </div>

    <ErrorMessage v-if="error || templatesError" :message="error || templatesError" class="mx-3 mb-2" />
    <div v-if="templatesError" class="px-3 pb-2"><Button label="Retry templates" size="xs" @click="loadTemplates()" /></div>

    <p v-if="templatesBusy" class="tpl-status" role="status">Loading approved templates…</p>
    <p v-else-if="!templates.length && !templatesError" class="tpl-status">No approved templates yet. Add one in Templates.</p>

    <div v-else class="tpl-drawer-body">
      <div class="tpl-list" role="listbox" aria-label="Approved templates">
        <button v-for="row in filteredTemplates" :key="row.id" type="button" role="option" class="tpl-item"
          :aria-selected="templateId === row.id" @click="templateId = row.id">
          <div class="tpl-item-head">
            <strong>{{ row.name }}</strong>
            <span v-if="row.category" class="tpl-pill">{{ row.category.toLowerCase() }}</span>
            <span class="tpl-lang">{{ row.language }}</span>
          </div>
          <p class="tpl-snippet">{{ snippet(row) }}</p>
        </button>
        <p v-if="!filteredTemplates.length" class="tpl-status">No templates match "{{ query }}".</p>
      </div>

      <div v-if="selectedTemplate" class="tpl-detail">
        <div v-if="descriptors.length" class="tpl-vars">
          <template v-for="field in descriptors" :key="field.key">
            <TemplateMediaField v-if="field.kind === 'media'" v-model="parameters[field.key]" :field="field"
              :channel="channelName" :disabled="sending || disabled" />
            <FormControl v-else v-model="parameters[field.key]" :label="field.label" :placeholder="field.example || ''" :disabled="sending || disabled" />
          </template>
        </div>

        <div v-if="rendering" class="tpl-preview" aria-label="Template preview">
          <strong v-if="rendering.header">{{ rendering.header }}</strong>
          <p>{{ rendering.body }}</p>
          <small v-if="rendering.footer">{{ rendering.footer }}</small>
          <div v-if="rendering.buttons.length" class="tpl-preview-btns">
            <span v-for="(btn, idx) in rendering.buttons" :key="idx">{{ btn.text }}</span>
          </div>
        </div>

        <footer class="tpl-detail-foot">
          <span v-if="endpointLoading" class="tpl-endpoint-note">Checking recipient…</span>
          <span v-else-if="!matchedEndpoint" class="tpl-endpoint-note is-warn">No verified WhatsApp number on this contact. <button type="button" class="tpl-link-btn hit-zone" @click="emit('fallback')">Pick recipient</button></span>
          <span v-else class="tpl-endpoint-note">To {{ matchedEndpoint.label }}</span>
          <Button label="Send template" icon-left="send" variant="solid" :loading="sending" :disabled="!canSendTemplate" @click="sendTemplate" />
        </footer>
      </div>
    </div>
  </section>
</template>

<style scoped>
.inline-template-drawer { display:flex; flex-direction:column; border-bottom:1px solid var(--relay-stroke); background:var(--relay-panel); max-height:330px; overflow:hidden; }
.tpl-drawer-head { display:flex; align-items:center; justify-content:space-between; gap:8px; padding:8px 12px 6px; border-bottom:1px solid var(--relay-stroke); background:var(--relay-layer); }
.tpl-drawer-title { display:flex; align-items:center; gap:6px; font-size:12.5px; color:var(--relay-ink); }
.tpl-count { padding:0 6px; height:17px; line-height:17px; border-radius:999px; background:var(--relay-layer-strong); color:var(--relay-ink-soft); font-size:11px; font-weight:600; }
.tpl-drawer-actions { display:flex; align-items:center; gap:6px; }
.tpl-link-btn { color:var(--relay-accent-text); font-size:12px; font-weight:500; }
.tpl-link-btn:hover { text-decoration:underline; }
.tpl-drawer-controls { display:flex; flex-wrap:wrap; align-items:center; gap:8px; padding:8px 12px; border-bottom:1px solid var(--relay-stroke); }
.tpl-drawer-controls > :first-child { flex:1 1 180px; min-width:0; }
.tpl-cats { display:flex; align-items:center; gap:4px; overflow-x:auto; scrollbar-width:none; }
.tpl-cat { height:24px; padding:0 9px; border-radius:999px; border:1px solid var(--relay-stroke); background:var(--relay-layer); color:var(--relay-ink-3); font-size:11.5px; font-weight:500; white-space:nowrap; }
.tpl-cat[aria-selected=true] { border-color:var(--relay-accent); background:var(--relay-accent-soft); color:var(--relay-accent-text); font-weight:600; }
.tpl-status { padding:14px 12px; color:var(--relay-ink-soft); font-size:12.5px; }
.tpl-drawer-body { display:grid; grid-template-columns:minmax(0, 1fr) minmax(0, 1.15fr); min-height:0; flex:1; overflow:hidden; }
.tpl-list { overflow-y:auto; border-right:1px solid var(--relay-stroke); display:flex; flex-direction:column; }
.tpl-item { display:flex; flex-direction:column; gap:3px; width:100%; padding:8px 12px; border-bottom:1px solid var(--relay-stroke); text-align:left; background:transparent; transition:background-color 110ms ease; }
.tpl-item:hover { background:var(--relay-hover); }
.tpl-item[aria-selected=true] { background:var(--relay-accent-soft); box-shadow:inset 3px 0 0 var(--relay-accent); }
.tpl-item-head { display:flex; align-items:center; gap:6px; min-width:0; }
.tpl-item-head strong { flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-size:12.5px; color:var(--relay-ink); }
.tpl-pill { padding:1px 6px; border-radius:4px; background:var(--relay-layer-strong); color:var(--relay-ink-3); font-size:10.5px; text-transform:capitalize; }
.tpl-lang { color:var(--relay-ink-soft); font-size:10.5px; }
.tpl-snippet { margin:0; font-size:11.5px; color:var(--relay-ink-3); line-height:1.4; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; }
.tpl-detail { overflow-y:auto; padding:10px 12px; display:flex; flex-direction:column; gap:10px; background:var(--relay-layer); }
.tpl-vars { display:grid; grid-template-columns:repeat(auto-fit, minmax(150px, 1fr)); gap:8px; }
.tpl-preview { display:flex; flex-direction:column; gap:4px; padding:9px 11px; border:1px solid var(--relay-stroke); border-left:3px solid var(--relay-whatsapp); border-radius:8px; background:var(--relay-panel); font-size:12.5px; white-space:pre-wrap; overflow-wrap:anywhere; }
.tpl-preview small { color:var(--relay-ink-soft); font-size:11px; }
.tpl-preview-btns { display:flex; flex-wrap:wrap; gap:4px; margin-top:4px; }
.tpl-preview-btns span { padding:2px 8px; border:1px solid var(--relay-stroke); border-radius:999px; background:var(--relay-layer); color:var(--relay-accent-text); font-size:11px; }
.tpl-detail-foot { display:flex; align-items:center; justify-content:space-between; gap:8px; margin-top:auto; padding-top:4px; }
.tpl-endpoint-note { font-size:11.5px; color:var(--relay-ink-soft); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.tpl-endpoint-note.is-warn { color:var(--relay-warning-ink); white-space:normal; }
@media (max-width: 820px) {
  .inline-template-drawer { max-height:62dvh; }
  .tpl-drawer-body { grid-template-columns:1fr; overflow-y:auto; }
  .tpl-list { max-height:150px; border-right:0; border-bottom:1px solid var(--relay-stroke); }
}
</style>
