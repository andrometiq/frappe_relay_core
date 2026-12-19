<script setup>
import { computed } from 'vue'
import { FeatherIcon } from '@relay/ui'
import { hasManyPeople, ourChannel, providerIcon, threadAddress } from '../../services/conversationThreads'
import { browseRoute } from '../../services/businessBrowse'

// Record side panel: channels, clickable multi-level groups breadcrumbs, 2-col profile grid + Open in Desk,
// and app extension cards/KPIs/actions from businessContext.panel (relay_record_panel hook).
const props = defineProps({ threads: { type: Array, default: () => [] }, active: String, busy: Boolean, record: Object })
const emit = defineEmits(['select'])
const manyPeople = computed(() => hasManyPeople(props.threads))

const recordDoctype = computed(() => props.record?.raw_doctype || props.record?.doctype || '')
const deskUrl = computed(() => {
  if (!recordDoctype.value || !props.record?.name) return ''
  return '/app/' + recordDoctype.value.toLowerCase().replaceAll(' ', '-') + '/' + encodeURIComponent(props.record.name)
})

const profileFields = computed(() => {
  const list = props.record?.profile_fields || props.record?.profile || []
  return Array.isArray(list) ? list : []
})

const groupCrumbs = computed(() => {
  const groups = Array.isArray(props.record?.groups) ? props.record.groups : []
  if (!groups.length || !recordDoctype.value) return []
  const crumbs = []
  const path = []
  const pathFields = []
  for (const item of groups) {
    const val = item?.value || ''
    const field = item?.fieldname || ''
    if (!field) continue
    path.push(val)
    pathFields.push(field)
    crumbs.push({
      label: val || 'Not set',
      fieldname: field,
      href: browseRoute('#/messages', { doctype: recordDoctype.value, path: [...path], pathFields: [...pathFields], record: '', recordLabel: '', unlinked: false, query: '' }),
    })
  }
  return crumbs
})

const panelExt = computed(() => {
  const p = props.record?.panel
  if (!p || typeof p !== 'object') return null
  const kpis = Array.isArray(p.kpis) ? p.kpis : []
  const cards = Array.isArray(p.cards) ? p.cards : []
  const actions = Array.isArray(p.actions) ? p.actions : []
  return kpis.length || cards.length || actions.length ? { title: p.title || '', kpis, cards, actions } : null
})
</script>

<template>
  <section v-if="threads.length" class="thread-details" aria-label="Channels">
    <h3>Channels</h3>
    <button v-for="thread in threads" :key="thread.key" type="button" class="thread-detail" :data-provider="thread.provider"
      :aria-current="thread.key === active ? 'true' : undefined" :disabled="busy" @click="emit('select', thread)">
      <FeatherIcon class="thread-detail-icon" :name="providerIcon(thread.provider)" :size="15" aria-hidden="true" />
      <span class="thread-detail-copy">
        <strong><bdi>{{ threadAddress(thread) || thread.provider }}</bdi></strong>
        <small>{{ thread.provider }}<template v-if="manyPeople"> · {{ thread.contact_label }}</template><template v-if="ourChannel(thread)"> · to {{ ourChannel(thread) }}</template></small>
      </span>
      <span v-if="thread.unread" class="thread-detail-unread" :aria-label="`${thread.unread} unread`">{{ thread.unread }}</span>
    </button>
  </section>

  <section v-if="record" class="thread-details" aria-label="Record">
    <div class="thread-section-head">
      <h3>Record</h3>
      <a v-if="deskUrl" :href="deskUrl" class="desk-open-link hit-zone" target="_blank" rel="noopener noreferrer">
        <span>Open in Desk</span>
        <FeatherIcon name="external-link" :size="12" aria-hidden="true" />
      </a>
    </div>
    <p class="thread-record">
      <FeatherIcon name="file-text" :size="15" aria-hidden="true" />
      <span><strong>{{ record.title }}</strong><small>{{ record.doctype }}<template v-if="record.title !== record.name"> · {{ record.name }}</template></small></span>
    </p>

    <nav v-if="groupCrumbs.length" class="record-group-crumbs" aria-label="Record group hierarchy">
      <a v-for="(crumb, index) in groupCrumbs" :key="crumb.fieldname + index" :href="crumb.href" class="record-group-crumb hit-zone">
        <FeatherIcon v-if="index" name="chevron-right" :size="11" aria-hidden="true" />
        <span>{{ crumb.label }}</span>
      </a>
    </nav>

    <dl v-if="profileFields.length" class="thread-profile-grid" aria-label="Record profile">
      <div v-for="field in profileFields" :key="field.label" class="profile-cell">
        <dt>{{ field.label }}</dt>
        <dd>{{ field.value || '—' }}</dd>
      </div>
    </dl>
  </section>

  <section v-if="panelExt" class="thread-details" aria-label="Record extensions">
    <h3 v-if="panelExt.title">{{ panelExt.title }}</h3>
    <div v-if="panelExt.kpis.length" class="ext-kpi-grid">
      <div v-for="(kpi, idx) in panelExt.kpis" :key="kpi.label || idx" class="ext-kpi" :data-tone="kpi.tone || undefined">
        <span class="ext-kpi-label">{{ kpi.label }}</span>
        <strong class="ext-kpi-value">{{ kpi.value }}</strong>
        <small v-if="kpi.hint">{{ kpi.hint }}</small>
      </div>
    </div>
    <article v-for="(card, idx) in panelExt.cards" :key="card.title || idx" class="ext-card">
      <header v-if="card.title || card.badge" class="ext-card-head">
        <strong v-if="card.title">{{ card.title }}</strong>
        <span v-if="card.badge" class="relay-badge" :class="card.tone ? 'relay-badge--' + card.tone : ''">{{ card.badge }}</span>
      </header>
      <p v-if="card.subtitle" class="ext-card-sub">{{ card.subtitle }}</p>
      <dl v-if="card.items?.length" class="ext-card-kv">
        <div v-for="(item, i) in card.items" :key="item.label || i"><dt>{{ item.label }}</dt><dd>{{ item.value || '—' }}</dd></div>
      </dl>
      <div v-if="card.actions?.length" class="ext-actions">
        <a v-for="(act, aIdx) in card.actions" :key="act.label || aIdx" :href="act.href || act.url || '#'" :target="(act.href || act.url || '').startsWith('#') ? undefined : '_blank'" rel="noopener noreferrer" class="ext-action-link hit-zone">
          <FeatherIcon v-if="act.icon" :name="act.icon" :size="12" aria-hidden="true" />
          <span>{{ act.label }}</span>
        </a>
      </div>
    </article>
    <div v-if="panelExt.actions.length" class="ext-actions">
      <a v-for="(act, idx) in panelExt.actions" :key="act.label || idx" :href="act.href || act.url || '#'" :target="(act.href || act.url || '').startsWith('#') ? undefined : '_blank'" rel="noopener noreferrer" class="ext-action-link hit-zone">
        <FeatherIcon v-if="act.icon" :name="act.icon" :size="12" aria-hidden="true" />
        <span>{{ act.label }}</span>
      </a>
    </div>
  </section>
</template>

<style scoped>
.thread-details { display:flex; flex-direction:column; gap:6px; padding:12px 14px; border-bottom:1px solid var(--relay-stroke); }
.thread-section-head { display:flex; align-items:center; justify-content:space-between; gap:8px; }
.thread-details h3 { margin:0; color:var(--relay-ink-soft); font-size:11px; font-weight:600; }
.desk-open-link { display:inline-flex; align-items:center; gap:4px; height:22px; color:var(--relay-accent-text); font-size:11.5px; font-weight:500; text-decoration:none; }
.desk-open-link:hover { text-decoration:underline; }
.thread-detail { display:flex; align-items:center; gap:10px; min-height:40px; padding:4px 8px; margin:0 -6px; border:0; border-radius:6px; background:none; color:inherit; text-align:left; cursor:pointer; }
.thread-detail:hover { background:var(--relay-hover); }
.thread-detail[aria-current="true"] { background:var(--relay-accent-soft); }
.thread-detail-icon { flex:none; }
.thread-detail[data-provider="WhatsApp"] .thread-detail-icon { color:var(--relay-whatsapp); }
.thread-detail[data-provider="Telegram"] .thread-detail-icon { color:var(--relay-telegram); }
.thread-detail[data-provider="Email"] .thread-detail-icon { color:var(--relay-email); }
.thread-detail-copy, .thread-record span { display:flex; flex:1; flex-direction:column; min-width:0; }
.thread-detail-copy strong, .thread-record strong { overflow:hidden; font-size:13px; font-weight:600; text-overflow:ellipsis; white-space:nowrap; }
.thread-detail-copy small, .thread-record small { overflow:hidden; color:var(--relay-ink-soft); font-size:11.5px; text-overflow:ellipsis; white-space:nowrap; }
.thread-detail-unread { min-width:18px; height:18px; padding:0 5px; border-radius:9px; background:var(--relay-accent); color:var(--relay-accent-ink); font-size:11px; font-weight:600; line-height:18px; text-align:center; }
.thread-record { display:flex; align-items:center; gap:9px; margin:2px 0 0; color:inherit; }
.record-group-crumbs { display:flex; flex-wrap:wrap; align-items:center; gap:2px 3px; min-height:30px; padding:5px 8px; border-radius:6px; background:var(--relay-panel); border:1px solid var(--relay-stroke); }
.record-group-crumb { display:inline-flex; align-items:center; gap:3px; height:22px; font-size:11.5px; font-weight:500; color:var(--relay-accent-text); text-decoration:none; }
.record-group-crumb:hover { text-decoration:underline; }
.thread-profile-grid { display:grid; grid-template-columns:repeat(2, minmax(0, 1fr)); gap:8px; margin:4px 0 0; }
.profile-cell { padding:7px 9px; border:1px solid var(--relay-stroke); border-radius:6px; background:var(--relay-panel); min-width:0; }
.profile-cell dt { color:var(--relay-ink-soft); font-size:10.5px; font-weight:500; }
.profile-cell dd { margin:2px 0 0; color:var(--relay-ink); font-size:12px; font-weight:600; overflow-wrap:anywhere; }
.ext-kpi-grid { display:grid; grid-template-columns:repeat(2, minmax(0, 1fr)); gap:8px; }
.ext-kpi { display:flex; flex-direction:column; gap:1px; padding:8px 10px; border:1px solid var(--relay-stroke); border-radius:8px; background:var(--relay-panel); min-width:0; }
.ext-kpi-label { font-size:11px; color:var(--relay-ink-soft); }
.ext-kpi-value { font-size:14px; font-weight:600; color:var(--relay-ink); overflow-wrap:anywhere; }
.ext-kpi[data-tone="green"] .ext-kpi-value { color:var(--relay-green); }
.ext-kpi[data-tone="amber"] .ext-kpi-value { color:var(--relay-amber-ink); }
.ext-kpi[data-tone="red"] .ext-kpi-value { color:var(--ink-red-3); }
.ext-kpi small { font-size:10.5px; color:var(--relay-ink-soft); }
.ext-card { padding:10px 11px; border:1px solid var(--relay-stroke); border-radius:8px; background:var(--relay-panel); display:flex; flex-direction:column; gap:6px; }
.ext-card-head { display:flex; align-items:center; justify-content:space-between; gap:6px; font-size:12.5px; }
.ext-card-sub { margin:0; font-size:11.5px; color:var(--relay-ink-soft); }
.ext-card-kv { display:flex; flex-direction:column; gap:4px; margin:0; }
.ext-card-kv div { display:flex; justify-content:space-between; gap:8px; font-size:12px; }
.ext-card-kv dt { color:var(--relay-ink-soft); }
.ext-card-kv dd { margin:0; color:var(--relay-ink); font-weight:500; text-align:right; overflow-wrap:anywhere; }
.ext-actions { display:flex; flex-wrap:wrap; gap:6px; margin-top:2px; }
.ext-action-link { display:inline-flex; align-items:center; gap:5px; height:26px; padding:0 9px; border:1px solid var(--relay-stroke-strong); border-radius:6px; background:var(--relay-layer); color:var(--relay-ink); font-size:11.5px; font-weight:500; text-decoration:none; }
.ext-action-link:hover { background:var(--relay-hover); }
</style>
