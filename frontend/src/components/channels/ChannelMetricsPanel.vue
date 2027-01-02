<script setup>
import { computed, inject, onMounted, ref, watch } from 'vue'
import { Badge, ErrorMessage, FeatherIcon } from '@relay/ui'
import { coreApi } from '../../services/coreApi'
import {
  METRIC_RANGES,
  formatMetricCount,
  normalizeChannelMetrics,
} from '../../services/channelsHub'

const props = defineProps({
  initialDays: { type: Number, default: 30 },
  compact: { type: Boolean, default: false },
})
const emit = defineEmits(['select-channel'])

const capabilities = inject('relayCapabilities', ref({}))
const days = ref(METRIC_RANGES.some(item => item.value === props.initialDays) ? props.initialDays : 30)
const payload = ref(null)
const loading = ref(false)
const error = ref('')

const metrics = computed(() => normalizeChannelMetrics(payload.value, capabilities.value, days.value))

const kpis = computed(() => {
  const t = metrics.value.totals
  return [
    {
      key: 'received',
      label: 'Total Received',
      value: formatMetricCount(t.received),
      hint: `Last ${metrics.value.days} days`,
      amber: false,
    },
    {
      key: 'replied',
      label: 'Replied',
      value: formatMetricCount(t.replied),
      hint: t.received > 0 ? `${Math.round((t.replied / t.received) * 100)}% reply rate` : 'No inbound yet',
      amber: false,
    },
    {
      key: 'unreplied',
      label: 'Unreplied',
      value: formatMetricCount(t.unreplied),
      hint: t.unreplied > 0 ? 'Needs response' : 'All caught up',
      amber: t.unreplied > 0,
    },
    {
      key: 'open_chats',
      label: 'Open Chats',
      value: formatMetricCount(t.open_chats),
      hint: t.unread_chats > 0 ? `${formatMetricCount(t.unread_chats)} unread` : 'Active threads',
      amber: false,
    },
  ]
})

const windowLabel = computed(() => {
  if (metrics.value.from_date && metrics.value.to_date) {
    return `${metrics.value.from_date} to ${metrics.value.to_date}`
  }
  return `Last ${days.value} days`
})

let requestId = 0
async function load() {
  const currentId = ++requestId
  loading.value = true
  error.value = ''
  try {
    const result = await coreApi('channel_metrics.summary', { days: days.value })
    if (currentId === requestId) payload.value = result
  } catch (e) {
    if (currentId === requestId) error.value = e?.message || 'Could not load channel metrics.'
  } finally {
    if (currentId === requestId) loading.value = false
  }
}

function selectRange(value) {
  if (days.value === value) return
  days.value = value
}

watch(days, () => { load() })
onMounted(() => { load() })
</script>

<template>
  <section class="cm-panel" :class="{ 'is-compact': compact }" aria-label="Channel metrics">
    <header class="cm-head">
      <div class="cm-head__title">
        <span class="cm-head__icon" aria-hidden="true">
          <FeatherIcon name="chart-column" :size="16" />
        </span>
        <div class="cm-head__copy">
          <h3>Channel metrics</h3>
          <p>{{ windowLabel }}</p>
        </div>
      </div>

      <div class="cm-head__controls">
        <div class="cm-range" role="group" aria-label="Date range">
          <button
            v-for="opt in METRIC_RANGES"
            :key="opt.value"
            type="button"
            class="cm-range__pill hit-zone"
            :aria-pressed="days === opt.value"
            @click="selectRange(opt.value)"
          >
            {{ opt.label }}
          </button>
        </div>
        <button
          type="button"
          class="cm-refresh hit-zone"
          :disabled="loading"
          aria-label="Refresh channel metrics"
          title="Refresh channel metrics"
          @click="load"
        >
          <FeatherIcon name="refresh-cw" :size="14" :class="{ 'is-spinning': loading }" />
        </button>
      </div>
    </header>

    <div v-if="error" class="cm-error">
      <ErrorMessage :message="error" />
    </div>

    <div class="cm-kpis" aria-label="Overall channel totals">
      <div
        v-for="kpi in kpis"
        :key="kpi.key"
        class="cm-kpi"
        :class="{ 'is-amber': kpi.amber }"
      >
        <span class="cm-kpi__label">{{ kpi.label }}</span>
        <strong class="cm-kpi__value">{{ kpi.value }}</strong>
        <small class="cm-kpi__hint">{{ kpi.hint }}</small>
      </div>
    </div>

    <!-- Desktop table (> 820px) -->
    <div class="cm-table-wrap">
      <table class="cm-table" aria-label="Metrics by channel">
        <thead>
          <tr>
            <th>Channel</th>
            <th>Status</th>
            <th class="is-num">Received</th>
            <th class="is-num">Replied</th>
            <th class="is-num">Unreplied</th>
            <th class="is-num">Reply %</th>
            <th class="is-num">Open chats</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in metrics.channels"
            :key="row.channel"
            class="cm-row"
            tabindex="0"
            @click="emit('select-channel', row.key)"
            @keydown.enter.prevent="emit('select-channel', row.key)"
          >
            <td class="cm-cell-channel">
              <span class="cm-ch-icon" :class="'is-' + row.tone">
                <FeatherIcon :name="row.icon" :size="15" />
              </span>
              <span class="cm-ch-copy">
                <strong>{{ row.label }}</strong>
                <small>{{ row.accounts > 0 ? `${row.accounts} ${row.accounts === 1 ? 'account' : 'accounts'}` : 'No accounts linked' }}</small>
              </span>
            </td>
            <td>
              <Badge :label="row.status.label" :theme="row.status.theme" />
            </td>
            <td class="is-num">{{ formatMetricCount(row.received) }}</td>
            <td class="is-num">{{ formatMetricCount(row.replied) }}</td>
            <td class="is-num">
              <span class="cm-unreplied" :class="{ 'is-amber': row.unreplied > 0 }">
                {{ formatMetricCount(row.unreplied) }}
              </span>
            </td>
            <td class="is-num">{{ row.replyRateText }}</td>
            <td class="is-num">
              <span class="cm-open-val">
                {{ formatMetricCount(row.open_chats) }}
                <small v-if="row.unread_chats > 0" class="cm-unread-dot">{{ formatMetricCount(row.unread_chats) }} unread</small>
              </span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- Mobile stacked cards (<= 820px) -->
    <div class="cm-mobile-cards" aria-label="Metrics by channel">
      <button
        v-for="row in metrics.channels"
        :key="row.channel"
        type="button"
        class="cm-mcard"
        @click="emit('select-channel', row.key)"
      >
        <div class="cm-mcard__top">
          <span class="cm-ch-icon" :class="'is-' + row.tone">
            <FeatherIcon :name="row.icon" :size="15" />
          </span>
          <span class="cm-mcard__title">
            <strong>{{ row.label }}</strong>
            <small>{{ row.accounts > 0 ? `${row.accounts} ${row.accounts === 1 ? 'account' : 'accounts'}` : 'No accounts linked' }}</small>
          </span>
          <Badge class="cm-mcard__badge" :label="row.status.label" :theme="row.status.theme" />
          <FeatherIcon name="chevron-right" :size="15" class="cm-mcard__chev" />
        </div>

        <dl class="cm-mcard__grid">
          <div>
            <dt>Received</dt>
            <dd>{{ formatMetricCount(row.received) }}</dd>
          </div>
          <div>
            <dt>Replied</dt>
            <dd>{{ formatMetricCount(row.replied) }}</dd>
          </div>
          <div :class="{ 'is-amber': row.unreplied > 0 }">
            <dt>Unreplied</dt>
            <dd>{{ formatMetricCount(row.unreplied) }}</dd>
          </div>
          <div>
            <dt>Reply %</dt>
            <dd>{{ row.replyRateText }}</dd>
          </div>
          <div>
            <dt>Open chats</dt>
            <dd>{{ formatMetricCount(row.open_chats) }}</dd>
          </div>
        </dl>
      </button>
    </div>
  </section>
</template>

<style scoped>
.cm-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}

.cm-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 12px;
}

.cm-head__title {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.cm-head__icon {
  display: grid;
  place-items: center;
  width: 32px;
  height: 32px;
  border-radius: 8px;
  background: var(--relay-accent-soft);
  color: var(--relay-accent-text);
  flex-shrink: 0;
}

.cm-head__copy {
  min-width: 0;
}

.cm-head__copy h3 {
  font-size: 14.5px;
  font-weight: 600;
  color: var(--relay-ink);
  line-height: 1.25;
}

.cm-head__copy p {
  font-size: 12px;
  color: var(--relay-ink-soft);
  margin-top: 1px;
}

.cm-head__controls {
  display: flex;
  align-items: center;
  gap: 8px;
}

.cm-range {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 2px;
  border: 1px solid var(--relay-stroke);
  border-radius: 999px;
  background: var(--relay-layer);
}

.cm-range__pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 26px;
  padding: 0 10px;
  border-radius: 999px;
  color: var(--relay-ink-3);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  transition: background-color var(--relay-fast) ease, color var(--relay-fast) ease;
}

.cm-range__pill:hover {
  color: var(--relay-ink);
  background: var(--relay-hover);
}

.cm-range__pill[aria-pressed='true'] {
  background: var(--relay-ink);
  color: var(--relay-layer);
  font-weight: 600;
}

.cm-refresh {
  display: grid;
  place-items: center;
  width: 30px;
  height: 30px;
  border: 1px solid var(--relay-stroke);
  border-radius: 8px;
  background: var(--relay-layer);
  color: var(--relay-ink-3);
}

.cm-refresh:hover {
  background: var(--relay-hover);
  color: var(--relay-ink);
}

.cm-refresh:disabled {
  opacity: 0.6;
}

.is-spinning {
  animation: cm-spin 0.9s linear infinite;
}

@keyframes cm-spin {
  to { transform: rotate(360deg); }
}

.cm-error {
  min-width: 0;
}

.cm-kpis {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.cm-kpi {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  padding: 12px 14px;
  border: 1px solid var(--relay-stroke);
  border-radius: 10px;
  background: var(--relay-layer);
}

.cm-kpi.is-amber {
  border-color: color-mix(in srgb, var(--relay-amber) 45%, var(--relay-stroke));
  background: var(--relay-note-bg);
}

.cm-kpi__label {
  font-size: 12px;
  font-weight: 500;
  color: var(--relay-ink-3);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.cm-kpi__value {
  font-size: 22px;
  font-weight: 700;
  color: var(--relay-ink);
  line-height: 1.25;
  font-variant-numeric: tabular-nums;
}

.cm-kpi.is-amber .cm-kpi__value {
  color: var(--relay-amber-ink);
}

.cm-kpi__hint {
  font-size: 11.5px;
  color: var(--relay-ink-soft);
}

.cm-kpi.is-amber .cm-kpi__hint {
  color: var(--relay-amber-ink);
}

.cm-table-wrap {
  border: 1px solid var(--relay-stroke);
  border-radius: 12px;
  background: var(--relay-layer);
  overflow-x: auto;
}

.cm-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}

.cm-table th {
  padding: 10px 14px;
  border-bottom: 1px solid var(--relay-stroke);
  background: var(--relay-wall);
  color: var(--relay-ink-soft);
  font-size: 11.5px;
  font-weight: 600;
  text-align: left;
  white-space: nowrap;
}

.cm-table td {
  padding: 11px 14px;
  border-bottom: 1px solid var(--relay-stroke);
  color: var(--relay-ink);
  vertical-align: middle;
}

.cm-table tbody tr:last-child td {
  border-bottom: 0;
}

.cm-table .is-num {
  text-align: right;
  white-space: nowrap;
}

.cm-row {
  cursor: pointer;
  transition: background-color var(--relay-fast) ease;
}

.cm-row:hover {
  background: var(--relay-hover);
}

.cm-row:focus-visible {
  outline: 2px solid var(--relay-accent);
  outline-offset: -2px;
}

.cm-cell-channel {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.cm-ch-icon {
  display: grid;
  place-items: center;
  width: 30px;
  height: 30px;
  border-radius: 8px;
  flex-shrink: 0;
}

.cm-ch-icon.is-wa {
  background: var(--surface-green-1);
  color: var(--relay-whatsapp);
}

.cm-ch-icon.is-email {
  background: var(--surface-blue-1);
  color: var(--relay-email);
}

.cm-ch-icon.is-tg {
  background: color-mix(in srgb, var(--relay-telegram) 14%, transparent);
  color: var(--relay-telegram);
}

.cm-ch-icon.is-messenger {
  background: color-mix(in srgb, var(--relay-messenger, var(--relay-accent)) 14%, transparent);
  color: var(--relay-messenger, var(--relay-accent-text));
}

.cm-ch-icon.is-instagram {
  background: color-mix(in srgb, var(--relay-instagram, var(--relay-purple)) 14%, transparent);
  color: var(--relay-instagram, var(--relay-purple));
}

.cm-ch-icon.is-default {
  background: var(--relay-accent-soft);
  color: var(--relay-accent-text);
}

.cm-ch-copy {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.cm-ch-copy strong {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--relay-ink);
  line-height: 1.25;
}

.cm-ch-copy small {
  font-size: 11.5px;
  color: var(--relay-ink-soft);
}

.cm-unreplied {
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.cm-unreplied.is-amber {
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--surface-amber-1);
  color: var(--relay-amber-ink);
  font-weight: 600;
}

.cm-open-val {
  display: inline-flex;
  flex-direction: column;
  align-items: flex-end;
  line-height: 1.25;
}

.cm-unread-dot {
  font-size: 11px;
  color: var(--relay-accent-text);
  font-weight: 500;
}

.cm-mobile-cards {
  display: none;
}

@media (max-width: 820px) {
  .cm-kpis {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px;
  }

  .cm-kpi {
    padding: 10px 12px;
  }

  .cm-kpi__value {
    font-size: 19px;
  }

  .cm-table-wrap {
    display: none;
  }

  .cm-mobile-cards {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .cm-mcard {
    display: flex;
    flex-direction: column;
    gap: 10px;
    width: 100%;
    padding: 12px;
    border: 1px solid var(--relay-stroke);
    border-radius: 10px;
    background: var(--relay-layer);
    text-align: left;
    color: var(--relay-ink);
    min-width: 0;
  }

  .cm-mcard:active {
    background: var(--relay-hover);
  }

  .cm-mcard__top {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }

  .cm-mcard__title {
    display: flex;
    flex-direction: column;
    min-width: 0;
    flex: 1;
  }

  .cm-mcard__title strong {
    font-size: 13.5px;
    font-weight: 600;
    color: var(--relay-ink);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .cm-mcard__title small {
    font-size: 11.5px;
    color: var(--relay-ink-soft);
  }

  .cm-mcard__badge {
    flex-shrink: 0;
  }

  .cm-mcard__chev {
    color: var(--relay-ink-soft);
    flex-shrink: 0;
  }

  .cm-mcard__grid {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 8px 6px;
    margin: 0;
    padding-top: 8px;
    border-top: 1px solid var(--relay-stroke);
    font-variant-numeric: tabular-nums;
  }

  .cm-mcard__grid > div {
    display: flex;
    flex-direction: column;
    gap: 1px;
    min-width: 0;
  }

  .cm-mcard__grid dt {
    font-size: 11px;
    color: var(--relay-ink-soft);
  }

  .cm-mcard__grid dd {
    margin: 0;
    font-size: 13.5px;
    font-weight: 600;
    color: var(--relay-ink);
  }

  .cm-mcard__grid > div.is-amber dd {
    color: var(--relay-amber-ink);
  }
}
</style>
