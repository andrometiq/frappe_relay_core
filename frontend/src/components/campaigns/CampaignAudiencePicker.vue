<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { Badge, Button, ErrorMessage, FeatherIcon, TextInput, toast } from "@relay/ui";
import RelaySelect from "../RelaySelect.vue";
import { campaignError } from "../../services/campaignErrors";
import {
  applyGroupPathToSegments,
  audienceSummary,
  cleanAudience,
  dropContact,
  emptyAudience,
  hasAudienceChoice,
  missingValues,
  pickContact,
  valueOptions,
} from "../../services/campaignAudience";

const props = defineProps({
  campaign: { type: Object, required: true },
  busy: Boolean,
  prefill: { type: Object, default: null },
  mediaAccept: { type: Function, default: () => "" },
  loadOptions: { type: Function, required: true },
  loadPreview: { type: Function, required: true },
  searchContacts: { type: Function, required: true },
  uploadMedia: { type: Function, required: true },
  importContacts: { type: Function, required: true },
});

const emit = defineEmits(["imported"]);

const options = ref(null);
const loadingOptions = ref(false);
const optionsError = ref("");

const audience = ref(emptyAudience());
const everyone = ref(false);
const showMore = ref(false);
const mapping = ref({ fields: {}, fixed: {} });
const mediaFiles = ref({});

const preview = ref(null);
const previewBusy = ref(false);
const previewError = ref("");

const contactQuery = ref("");
const contactHits = ref([]);
const searchBusy = ref(false);
const contactLabels = ref({});

let optionsGen = 0;
let previewGen = 0;
let searchGen = 0;
let previewTimer = null;
let searchTimer = null;

const types = computed(() => options.value?.types || []);
const activeType = computed(() => types.value.find((row) => row.doctype === audience.value.doctype) || null);
const segments = computed(() => activeType.value?.segments || []);
const tagOptions = computed(() => [
  { value: "", label: "Any tag" },
  ...(options.value?.tags || []).map((tag) => ({ value: tag, label: tag })),
]);
const typeSelectOptions = computed(() => [
  { value: "", label: "Select business type…" },
  ...types.value.map((row) => ({ value: row.doctype, label: row.doctype })),
]);

const fields = computed(() => props.campaign?.fields || []);
const missing = computed(() => (fields.value.length ? missingValues(fields.value, mapping.value) : []));
const hasChoice = computed(() => hasAudienceChoice(audience.value, everyone.value));
const optedInCount = computed(() => Math.max(0, (preview.value?.count || 0) - (preview.value?.opted_out || 0)));

const crumbTrail = ref(null);
const activeBreadcrumbParts = computed(() => {
  const parts = [];
  if (audience.value.doctype) {
    parts.push(audience.value.doctype);
    for (const seg of segments.value) {
      const val = audience.value.segments?.[seg.field];
      if (val) parts.push(val);
    }
  }
  if (audience.value.tag) parts.push(`Tag: ${audience.value.tag}`);
  if (audience.value.number) parts.push(`Number: ${audience.value.number}`);
  if (audience.value.include.length) parts.push(`+${audience.value.include.length} hand-picked`);
  return parts;
});
const activeBreadcrumbFallback = computed(() => (
  everyone.value ? "All verified WhatsApp contacts" : "Choose a Business Type or filter below"
));
watch(activeBreadcrumbParts, () => {
  nextTick(() => {
    if (crumbTrail.value) crumbTrail.value.scrollLeft = crumbTrail.value.scrollWidth;
  });
});

const canImport = computed(() => (
  !props.busy
  && !previewBusy.value
  && hasChoice.value
  && (preview.value?.count || 0) > 0
  && missing.value.length === 0
));

function segmentOptionsFor(seg) {
  const current = audience.value.segments?.[seg.field] || "";
  const list = [...(seg.options || [])];
  if (current && !list.includes(current)) list.unshift(current);
  return [{ value: "", label: `All ${seg.label.toLowerCase()}` }, ...list.map((value) => ({ value, label: value }))];
}

function selectDoctype(doctype) {
  everyone.value = false;
  audience.value = { ...audience.value, doctype, segments: {} };
}

function selectSegment(field, value) {
  everyone.value = false;
  const nextSegments = { ...audience.value.segments };
  if (value) nextSegments[field] = value;
  else delete nextSegments[field];
  audience.value = { ...audience.value, segments: nextSegments };
}

function setFieldSource(key, source) {
  const nextFields = { ...mapping.value.fields };
  if (source) nextFields[key] = source;
  else delete nextFields[key];
  mapping.value = { ...mapping.value, fields: nextFields };
}

async function chooseFieldMedia(key, event) {
  const file = event.target.files?.[0];
  if (!file) return;
  const fileUrl = await props.uploadMedia(file);
  if (fileUrl) {
    mapping.value = { ...mapping.value, fixed: { ...mapping.value.fixed, [key]: fileUrl } };
    mediaFiles.value = { ...mediaFiles.value, [key]: file.name };
  }
  event.target.value = "";
}

function addContact(row, list) {
  contactLabels.value = { ...contactLabels.value, [row.contact]: row.name || row.number || row.contact };
  audience.value = pickContact(audience.value, row.contact, list);
}

function removeContact(contact, list) {
  audience.value = dropContact(audience.value, contact, list);
}

function clearFilters() {
  everyone.value = false;
  audience.value = emptyAudience();
  preview.value = null;
  previewError.value = "";
}

function hydrateInitialAudience(opts) {
  const saved = props.campaign?.audience;
  if (saved && typeof saved === "object" && Object.keys(saved).length) {
    audience.value = {
      ...emptyAudience(),
      ...saved,
      segments: { ...(saved.segments || {}) },
      include: [...(saved.include || [])],
      exclude: [...(saved.exclude || [])],
    };
    everyone.value = false;
    return;
  }
  if (props.prefill?.doctype) {
    const matchedType = (opts?.types || []).find((row) => row.doctype === props.prefill.doctype);
    if (matchedType) {
      audience.value = {
        ...emptyAudience(),
        doctype: matchedType.doctype,
        segments: applyGroupPathToSegments(matchedType, props.prefill.groupPath, props.prefill.groupFields),
      };
      everyone.value = false;
      return;
    }
  }
  audience.value = emptyAudience();
  everyone.value = false;
}

async function fetchOptions() {
  const req = ++optionsGen;
  loadingOptions.value = true;
  optionsError.value = "";
  try {
    const res = await props.loadOptions(props.campaign.name);
    if (req !== optionsGen) return;
    options.value = res;
    const savedMap = props.campaign?.mapping;
    const suggested = res?.mapping || { fields: {}, fixed: {} };
    mapping.value = {
      fields: { ...(savedMap?.fields || suggested.fields || {}) },
      fixed: { ...(savedMap?.fixed || suggested.fixed || {}) },
    };
    hydrateInitialAudience(res);
    if (hasAudienceChoice(audience.value, everyone.value)) {
      schedulePreview(0);
    }
  } catch (e) {
    if (req === optionsGen) optionsError.value = campaignError(e);
  } finally {
    if (req === optionsGen) loadingOptions.value = false;
  }
}

function schedulePreview(delay = 220) {
  clearTimeout(previewTimer);
  if (!hasAudienceChoice(audience.value, everyone.value)) {
    preview.value = null;
    previewError.value = "";
    return;
  }
  previewTimer = setTimeout(runPreview, delay);
}

async function runPreview() {
  const req = ++previewGen;
  previewBusy.value = true;
  previewError.value = "";
  try {
    const res = await props.loadPreview(cleanAudience(audience.value), props.campaign.name);
    if (req === previewGen) preview.value = res;
  } catch (e) {
    if (req === previewGen) {
      preview.value = null;
      previewError.value = campaignError(e);
    }
  } finally {
    if (req === previewGen) previewBusy.value = false;
  }
}

async function runContactSearch(query) {
  const req = ++searchGen;
  const trimmed = String(query || "").trim();
  if (trimmed.length < 2) {
    contactHits.value = [];
    searchBusy.value = false;
    return;
  }
  searchBusy.value = true;
  try {
    const rows = await props.searchContacts(trimmed, props.campaign.name);
    if (req === searchGen) contactHits.value = rows || [];
  } catch {
    if (req === searchGen) contactHits.value = [];
  } finally {
    if (req === searchGen) searchBusy.value = false;
  }
}

async function importMatched() {
  if (!canImport.value) return;
  const result = await props.importContacts(cleanAudience(audience.value), mapping.value);
  if (result) {
    toast("Matched contacts imported for validation");
    emit("imported", result);
  }
}

watch(() => props.campaign?.name, () => {
  preview.value = null;
  previewError.value = "";
  contactQuery.value = "";
  contactHits.value = [];
  fetchOptions();
}, { immediate: true });

watch(() => [JSON.stringify(audience.value), everyone.value], () => {
  if (!options.value) return;
  schedulePreview();
});

watch(contactQuery, (value) => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => runContactSearch(value), 240);
});

onBeforeUnmount(() => {
  clearTimeout(previewTimer);
  clearTimeout(searchTimer);
});
</script>

<template>
  <div class="audience-picker">
    <ErrorMessage v-if="optionsError" :message="optionsError" />
    <div v-if="optionsError && !options" class="audience-actions">
      <Button label="Retry loading groups" variant="outline" @click="fetchOptions" />
    </div>
    <p v-else-if="loadingOptions && !options" class="audience-hint" role="status">Loading business types and group hierarchy…</p>

    <template v-else-if="options">
      <!-- Primary Business Type + Cascading Multi-Level Group Pickers -->
      <div class="audience-grid">
        <div class="audience-field">
          <label for="camp-aud-doctype">Business Type</label>
          <select id="camp-aud-doctype" class="audience-select" :value="audience.doctype" :disabled="busy"
            @change="selectDoctype($event.target.value)">
            <option v-for="opt in typeSelectOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
          </select>
        </div>

        <div v-for="seg in segments" :key="seg.field" class="audience-field">
          <label :for="'camp-aud-seg-' + seg.field">{{ seg.label }}</label>
          <select :id="'camp-aud-seg-' + seg.field" class="audience-select"
            :value="audience.segments[seg.field] || ''" :disabled="busy"
            @change="selectSegment(seg.field, $event.target.value)">
            <option v-for="opt in segmentOptionsFor(seg)" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
          </select>
        </div>
      </div>

      <div class="audience-toolbar">
        <label class="audience-check">
          <input v-model="everyone" type="checkbox" :disabled="busy" />
          <span>Match all verified WhatsApp contacts on this number</span>
        </label>
        <div class="audience-toolbar__right">
          <button type="button" class="audience-link-btn hit-zone" @click="showMore = !showMore">
            <FeatherIcon :name="showMore ? 'chevron-down' : 'filter'" :size="13" />
            <span>{{ showMore ? 'Hide advanced filters' : 'More filters & hand-pick' }}</span>
          </button>
          <button v-if="hasChoice" type="button" class="audience-link-btn is-muted hit-zone" @click="clearFilters">Clear</button>
        </div>
      </div>

      <!-- Optional Advanced Filters & Manual Include/Exclude -->
      <div v-if="showMore" class="audience-advanced">
        <div class="audience-grid">
          <div v-if="options.tags?.length" class="audience-field">
            <label for="camp-aud-tag">Contact Tag</label>
            <select id="camp-aud-tag" v-model="audience.tag" class="audience-select" :disabled="busy">
              <option v-for="opt in tagOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
            </select>
          </div>
          <div class="audience-field">
            <label for="camp-aud-num">Phone number contains</label>
            <TextInput id="camp-aud-num" v-model="audience.number" placeholder="Digits only, e.g. 9198" maxlength="20" :disabled="busy" />
          </div>
          <div class="audience-field">
            <label for="camp-aud-from">Last message from</label>
            <TextInput id="camp-aud-from" v-model="audience.last_message_from" type="date" :disabled="busy" />
          </div>
          <div class="audience-field">
            <label for="camp-aud-to">Last message to</label>
            <TextInput id="camp-aud-to" v-model="audience.last_message_to" type="date" :disabled="busy" />
          </div>
        </div>

        <div class="audience-handpick">
          <label for="camp-aud-search">Add or exclude individual contacts</label>
          <TextInput id="camp-aud-search" v-model="contactQuery" placeholder="Search by contact name or phone number…" :disabled="busy">
            <template #prefix><FeatherIcon name="search" :size="14" /></template>
          </TextInput>
          <p v-if="searchBusy" class="audience-hint">Searching contacts…</p>
          <ul v-else-if="contactHits.length" class="audience-search-hits">
            <li v-for="hit in contactHits" :key="hit.contact">
              <div class="audience-hit-copy">
                <strong>{{ hit.name || hit.contact }}</strong>
                <small>+{{ hit.number }}</small>
              </div>
              <div class="audience-hit-actions">
                <Button class="hit-zone" size="xs" variant="outline" label="Include" @click="addContact(hit, 'include')" />
                <Button class="hit-zone" size="xs" variant="ghost" label="Exclude" @click="addContact(hit, 'exclude')" />
              </div>
            </li>
          </ul>
          <div v-if="audience.include.length || audience.exclude.length" class="audience-chips">
            <span v-for="name in audience.include" :key="'in-' + name" class="audience-chip is-include">
              <span class="audience-chip__label">+ {{ contactLabels[name] || name }}</span>
              <button type="button" class="hit-zone" aria-label="Remove included contact" @click="removeContact(name, 'include')"><FeatherIcon name="x" :size="11" /></button>
            </span>
            <span v-for="name in audience.exclude" :key="'ex-' + name" class="audience-chip is-exclude">
              <span class="audience-chip__label">− {{ contactLabels[name] || name }}</span>
              <button type="button" class="hit-zone" aria-label="Remove excluded contact" @click="removeContact(name, 'exclude')"><FeatherIcon name="x" :size="11" /></button>
            </span>
          </div>
        </div>
      </div>

      <!-- Live Matched Audience Card -->
      <div class="matched-card" :class="{ 'is-empty': !hasChoice }">
        <div class="matched-card__head">
          <div class="matched-card__title">
            <FeatherIcon name="users" :size="14" class="matched-card__icon" />
            <span class="matched-card__heading">Live Matched Audience</span>
            <span v-if="!activeBreadcrumbParts.length" class="matched-card__fallback">· {{ activeBreadcrumbFallback }}</span>
          </div>
          <span v-if="previewBusy" class="matched-badge is-neutral">Counting…</span>
          <span v-else-if="preview" class="matched-badge is-accent">{{ preview.count.toLocaleString() }} matched</span>
        </div>
        <div v-if="activeBreadcrumbParts.length" ref="crumbTrail" class="matched-card__crumbs" aria-label="Selected audience path">
          <template v-for="(part, idx) in activeBreadcrumbParts" :key="`${idx}-${part}`">
            <span v-if="idx > 0" class="matched-card__sep" aria-hidden="true">›</span>
            <span class="matched-card__crumb" :class="{ 'is-active': idx === activeBreadcrumbParts.length - 1 }" :title="part">{{ part }}</span>
          </template>
        </div>

        <ErrorMessage v-if="previewError" :message="previewError" />

        <template v-else-if="preview">
          <div class="matched-card__pills">
            <span class="matched-badge is-wa">{{ optedInCount.toLocaleString() }} WhatsApp opted-in</span>
            <span class="matched-badge" :class="preview.opted_out ? 'is-warn' : 'is-neutral'">
              {{ preview.opted_out.toLocaleString() }} Opted-out (skipped)
            </span>
          </div>
          <p class="matched-card__summary" role="status">{{ audienceSummary(preview) }}</p>

          <div v-if="preview.sample?.length" class="matched-sample">
            <div class="matched-sample__head">Sample recipients ({{ preview.sample.length }} of {{ preview.count.toLocaleString() }})</div>
            <ul class="matched-sample__list">
              <li v-for="row in preview.sample" :key="row.contact + ':' + row.number">
                <span class="matched-sample__name">{{ row.name || row.contact }}</span>
                <span class="matched-sample__num">+{{ row.number }}</span>
                <Badge v-if="row.opted_out" label="Opted out" theme="gray" />
                <button v-else type="button" class="matched-sample__drop hit-zone" title="Exclude from this campaign"
                  @click="addContact(row, 'exclude')">Exclude</button>
              </li>
            </ul>
          </div>
        </template>

        <p v-else-if="!hasChoice" class="matched-card__empty">
          Pick a Business Type and any Group levels above (or check "Match all verified contacts") to see a live recipient count and sample preview.
        </p>
      </div>

      <!-- Template Parameter Mapping (for Contact / Business Record fields) -->
      <div v-if="fields.length && hasChoice" class="audience-mapping">
        <div class="audience-mapping__head">
          <h4>Template Variables</h4>
          <small>Auto-mapped from Contact and Business Record fields, or enter a fixed value.</small>
        </div>
        <div v-for="field in fields" :key="field.key" class="audience-map-row">
          <RelaySelect :model-value="mapping.fields[field.key] || ''" :label="field.label"
            :options="valueOptions(field, options.sources || [])" :disabled="busy"
            @update:model-value="setFieldSource(field.key, $event)" />
          <div v-if="!mapping.fields[field.key] && field.component === 'media'" class="audience-media">
            <input type="file" :accept="mediaAccept()" :aria-label="`${field.label} file`" :disabled="busy" @change="chooseFieldMedia(field.key, $event)" />
            <small>{{ mediaFiles[field.key] || 'Upload one file for every row, or paste an HTTPS link.' }}</small>
            <TextInput v-model="mapping.fixed[field.key]" placeholder="https://…" :aria-label="`${field.label} fixed value`" :disabled="busy" />
          </div>
          <TextInput v-else-if="!mapping.fields[field.key]" v-model="mapping.fixed[field.key]"
            :placeholder="field.media ? 'https://…' : 'Fixed value for every recipient'"
            :aria-label="`${field.label} fixed value`" :disabled="busy" />
        </div>
        <p v-if="missing.length" class="audience-issue">Still needed: {{ missing.join(", ") }}</p>
      </div>

      <div class="audience-actions">
        <Button :label="preview ? `Import ${optedInCount.toLocaleString()} matched contacts` : 'Import matched contacts'"
          variant="solid" theme="blue" icon-left="users" :loading="busy" :disabled="!canImport" @click="importMatched" />
        <small v-if="hasChoice && preview && preview.count === 0" class="audience-hint">No verified WhatsApp contacts match these filters yet.</small>
      </div>
    </template>
  </div>
</template>

<style scoped>
.audience-picker { display:flex; flex-direction:column; gap:14px; }
.audience-grid { display:grid; grid-template-columns:repeat(2, minmax(0, 1fr)); gap:10px 12px; }
.audience-field { display:flex; flex-direction:column; gap:5px; min-width:0; }
.audience-field > label { font-size:12px; font-weight:500; color:var(--relay-ink-3); }
.audience-select { width:100%; height:34px; padding:0 28px 0 10px; border:1px solid var(--relay-stroke); border-radius:7px; background-color:var(--relay-layer); color:var(--relay-ink); font-size:13px; cursor:pointer; appearance:none; -webkit-appearance:none; background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='13' height='13' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E"); background-repeat:no-repeat; background-position:right 9px center; background-size:13px 13px; }
.audience-select:focus-visible { outline:2px solid var(--relay-accent); outline-offset:1px; }

.audience-toolbar { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:8px 12px; }
.audience-check { display:inline-flex; align-items:center; gap:7px; font-size:12.5px; color:var(--relay-ink-2); cursor:pointer; min-width:0; }
.audience-toolbar__right { display:inline-flex; align-items:center; gap:12px; }
.audience-link-btn { display:inline-flex; align-items:center; gap:5px; height:28px; padding:0 2px; font-size:12.5px; font-weight:500; color:var(--relay-accent-text); white-space:nowrap; }
.audience-link-btn:hover { text-decoration:underline; }
.audience-link-btn.is-muted { color:var(--relay-ink-3); }

.audience-advanced { display:flex; flex-direction:column; gap:12px; padding:12px 14px; border:1px solid var(--relay-stroke); border-radius:9px; background:var(--relay-panel); }
.audience-handpick { display:flex; flex-direction:column; gap:8px; }
.audience-handpick > label { font-size:12px; font-weight:500; color:var(--relay-ink-3); }
.audience-search-hits { display:flex; flex-direction:column; gap:4px; margin:0; padding:0; list-style:none; border:1px solid var(--relay-stroke); border-radius:8px; background:var(--relay-layer); overflow:hidden; }
.audience-search-hits li { display:flex; align-items:center; justify-content:space-between; gap:8px; padding:7px 10px; border-bottom:1px solid var(--relay-stroke); }
.audience-search-hits li:last-child { border-bottom:0; }
.audience-hit-copy { display:flex; flex-direction:column; min-width:0; }
.audience-hit-copy strong { font-size:12.5px; color:var(--relay-ink); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.audience-hit-copy small { font-size:11.5px; color:var(--relay-ink-soft); font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; }
.audience-hit-actions { display:inline-flex; align-items:center; gap:4px; flex-shrink:0; }
.audience-chips { display:flex; flex-wrap:wrap; gap:6px; }
.audience-chip { display:inline-flex; align-items:center; gap:4px; max-width:100%; height:26px; padding:0 6px 0 9px; border-radius:999px; font-size:11.5px; font-weight:500; }
.audience-chip__label { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; min-width:0; }
.audience-chip.is-include { background:var(--surface-green-1); color:var(--relay-whatsapp); }
.audience-chip.is-exclude { background:var(--surface-red-1); color:var(--relay-red); }
.audience-chip button { display:inline-flex; align-items:center; justify-content:center; width:18px; height:18px; border-radius:50%; flex-shrink:0; }
.audience-chip button:hover { background:rgba(0,0,0,.08); }

.matched-card { display:flex; flex-direction:column; gap:8px; padding:14px; border:1px solid var(--outline-blue-1); border-radius:10px; background:var(--surface-blue-1); min-width:0; }
.matched-card.is-empty { border-color:var(--relay-stroke); background:var(--relay-panel); }
.matched-card__head { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:6px 8px; }
.matched-card__title { display:inline-flex; align-items:center; flex-wrap:wrap; gap:5px; font-size:12.5px; font-weight:600; color:var(--relay-accent-text); min-width:0; }
.matched-card__icon { flex-shrink:0; }
.matched-card__fallback { font-weight:500; color:var(--relay-ink-3); }
.matched-card.is-empty .matched-card__title { color:var(--relay-ink-2); }
.matched-card__crumbs { display:flex; align-items:center; gap:4px; overflow-x:auto; scrollbar-width:none; -webkit-overflow-scrolling:touch; max-width:100%; padding:1px 0; }
.matched-card__crumbs::-webkit-scrollbar { display:none; }
.matched-card__sep { color:var(--relay-ink-soft); font-size:12px; flex-shrink:0; }
.matched-card__crumb { display:inline-block; max-width:220px; padding:2px 8px; border-radius:999px; background:var(--relay-layer); border:1px solid var(--outline-blue-1); color:var(--relay-ink-2); font-size:11.5px; font-weight:500; line-height:1.3; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; flex-shrink:0; }
.matched-card__crumb.is-active { background:var(--relay-accent-soft); border-color:var(--relay-accent); color:var(--relay-accent-text); font-weight:600; }
.matched-card__pills { display:flex; flex-wrap:wrap; gap:6px; }
.matched-badge { display:inline-flex; align-items:center; height:22px; padding:0 8px; border-radius:999px; font-size:11.5px; font-weight:600; white-space:nowrap; flex-shrink:0; }
.matched-badge.is-accent { background:var(--relay-accent); color:var(--relay-accent-ink); }
.matched-badge.is-wa { background:var(--surface-green-1); color:var(--relay-whatsapp); }
.matched-badge.is-warn { background:var(--relay-warning-bg); color:var(--relay-warning-ink); }
.matched-badge.is-neutral { background:var(--surface-gray-2); color:var(--relay-ink-2); }
.matched-card__summary { font-size:12.5px; color:var(--relay-ink-2); }
.matched-card__empty { font-size:12.5px; color:var(--relay-ink-3); }

.matched-sample { border-top:1px solid var(--outline-blue-1); padding-top:10px; display:flex; flex-direction:column; gap:6px; }
.matched-sample__head { font-size:11.5px; font-weight:600; color:var(--relay-ink-3); }
.matched-sample__list { display:flex; flex-direction:column; gap:4px; margin:0; padding:0; list-style:none; }
.matched-sample__list li { display:flex; align-items:center; gap:8px; padding:6px 8px; border-radius:6px; background:var(--relay-layer); font-size:12.5px; min-width:0; }
.matched-sample__name { font-weight:500; color:var(--relay-ink); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; flex:1; min-width:0; }
.matched-sample__num { font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; font-size:11.5px; color:var(--relay-ink-3); white-space:nowrap; flex-shrink:0; }
.matched-sample__drop { display:inline-flex; align-items:center; height:24px; padding:0 6px; border-radius:5px; font-size:11.5px; font-weight:500; color:var(--relay-ink-soft); white-space:nowrap; flex-shrink:0; }
.matched-sample__drop:hover { color:var(--relay-red); text-decoration:underline; }

.audience-mapping { display:flex; flex-direction:column; gap:10px; padding-top:4px; }
.audience-mapping__head h4 { font-size:13px; font-weight:600; color:var(--relay-ink); }
.audience-mapping__head small { font-size:12px; color:var(--relay-ink-3); }
.audience-map-row { display:grid; grid-template-columns:minmax(0, 1fr) minmax(0, 1fr); gap:8px; align-items:end; }
.audience-media { display:grid; gap:6px; }
.audience-media small { font-size:12px; color:var(--relay-ink-3); }
.audience-issue { font-size:12.5px; color:var(--relay-red); }
.audience-hint { font-size:12.5px; color:var(--relay-ink-3); }
.audience-actions { display:flex; flex-wrap:wrap; align-items:center; gap:10px; }

@media (max-width: 820px) {
  .audience-grid, .audience-map-row { grid-template-columns:1fr; }
  .matched-card { padding:12px; }
  .matched-sample__list li { gap:6px; padding:6px 8px; }
  .matched-sample__num { font-size:11px; }
  .audience-hit-actions :deep(.relay-button) { height:28px; padding:0 8px; }
}
</style>
