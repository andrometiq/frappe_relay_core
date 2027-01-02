<script setup>
import { computed, inject, ref } from 'vue'
import { Badge, Button, FeatherIcon } from '@relay/ui'
import { channelMeta, channelStatusBadge, resolveChannelCatalog } from '../../services/channelsHub'

const props = defineProps({
  channel: { type: String, required: true },
  entry: { type: Object, default: null },
})

const capabilities = inject('relayCapabilities', ref({}))
const connectNotice = ref('')

const resolved = computed(() => {
  if (props.entry) return props.entry
  const catalog = resolveChannelCatalog(capabilities.value)
  return catalog.find(item => item.name === props.channel || item.key === props.channel.toLowerCase()) || {
    ...channelMeta(props.channel),
    connected: false,
    account_count: 0,
    accounts: [],
    configurable: true,
    adapter_ready: true,
  }
})

const badge = computed(() => channelStatusBadge(resolved.value))
const canConfigure = computed(() => Boolean(capabilities.value?.configure || capabilities.value?.manage))
const accounts = computed(() => Array.isArray(resolved.value?.accounts) ? resolved.value.accounts : [])
const guide = computed(() => resolved.value?.metaGuide || channelMeta(props.channel)?.metaGuide || [])
const oauthLabel = computed(() => resolved.value?.oauthLabel || channelMeta(props.channel)?.oauthLabel || 'Connect with Meta')

function startConnect() {
  connectNotice.value = `${resolved.value.label} OAuth connects your Meta Business Portfolio through Relay Hub. Verify your Hub connection in Settings to complete Stage 2 Meta authorization.`
}
</script>

<template>
  <section class="meta-channel-panel" :aria-label="`${resolved.label} setup`">
    <header class="meta-channel-head">
      <div class="meta-channel-identity">
        <span class="meta-channel-icon" :class="'is-' + resolved.tone">
          <FeatherIcon :name="resolved.icon" :size="18" />
        </span>
        <div class="meta-channel-title">
          <h3>{{ resolved.label }}</h3>
          <p>{{ resolved.subtitle }}</p>
        </div>
      </div>
      <Badge :label="badge.label" :theme="badge.theme" />
    </header>

    <div class="meta-channel-body">
      <p class="meta-channel-desc">{{ resolved.description }}</p>

      <div class="meta-channel-tags" aria-label="Channel capabilities">
        <span v-for="tag in resolved.capabilityTags" :key="tag" class="meta-tag">
          <FeatherIcon name="check" :size="12" />
          <span>{{ tag }}</span>
        </span>
      </div>

      <div v-if="accounts.length" class="meta-accounts">
        <h4>Connected {{ resolved.key === 'messenger' ? 'Facebook Pages' : 'Instagram accounts' }}</h4>
        <ul>
          <li v-for="acc in accounts" :key="acc.name || acc.id || acc.label" class="meta-account-row">
            <span class="meta-account-main">
              <strong>{{ acc.label || acc.name || acc.address }}</strong>
              <small v-if="acc.address && acc.address !== acc.label">{{ acc.address }}</small>
            </span>
            <Badge :label="acc.enabled === false ? 'Paused' : 'Active'" :theme="acc.enabled === false ? 'gray' : 'green'" />
          </li>
        </ul>
      </div>

      <div class="meta-guide-card">
        <div class="meta-guide-title">
          <FeatherIcon name="info" :size="15" />
          <strong>Meta Connect checklist</strong>
        </div>
        <ul>
          <li v-for="(item, idx) in guide" :key="idx">
            <span class="meta-guide-num">{{ idx + 1 }}</span>
            <span>{{ item }}</span>
          </li>
        </ul>
      </div>

      <p v-if="connectNotice" role="status" class="meta-notice">
        <FeatherIcon name="clock" :size="15" />
        <span>{{ connectNotice }}</span>
      </p>

      <div class="meta-actions">
        <Button
          v-if="canConfigure"
          variant="solid"
          icon-left="link"
          :label="oauthLabel"
          @click="startConnect"
        />
        <a href="#/settings?tab=hub" class="relay-button relay-button--outline relay-button--sm hit-zone">
          <FeatherIcon name="settings" :size="14" />
          <span>Hub connection</span>
        </a>
      </div>
    </div>
  </section>
</template>

<style scoped>
.meta-channel-panel {
  border: 1px solid var(--relay-stroke);
  border-radius: 12px;
  background: var(--relay-layer);
  overflow: hidden;
}

.meta-channel-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 12px;
  padding: 16px 18px;
  border-bottom: 1px solid var(--relay-stroke);
  background: var(--relay-panel);
}

.meta-channel-identity {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.meta-channel-icon {
  display: grid;
  place-items: center;
  width: 38px;
  height: 38px;
  border-radius: 10px;
  flex-shrink: 0;
}

.meta-channel-icon.is-messenger {
  background: color-mix(in srgb, var(--relay-messenger, var(--relay-accent)) 14%, transparent);
  color: var(--relay-messenger, var(--relay-accent-text));
}

.meta-channel-icon.is-instagram {
  background: color-mix(in srgb, var(--relay-instagram, var(--relay-purple)) 14%, transparent);
  color: var(--relay-instagram, var(--relay-purple));
}

.meta-channel-title {
  min-width: 0;
}

.meta-channel-title h3 {
  font-size: 15px;
  font-weight: 600;
  color: var(--relay-ink);
  line-height: 1.3;
}

.meta-channel-title p {
  font-size: 12.5px;
  color: var(--relay-ink-3);
  margin-top: 1px;
}

.meta-channel-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 18px;
}

.meta-channel-desc {
  font-size: 13.5px;
  color: var(--relay-ink-2);
  line-height: 1.5;
}

.meta-channel-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.meta-tag {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 24px;
  padding: 2px 10px;
  border: 1px solid var(--relay-stroke);
  border-radius: 999px;
  background: var(--relay-panel);
  color: var(--relay-ink-2);
  font-size: 12px;
  font-weight: 500;
}

.meta-accounts {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.meta-accounts h4 {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--relay-ink-3);
}

.meta-accounts ul {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.meta-account-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--relay-stroke);
  border-radius: 8px;
  background: var(--relay-panel);
}

.meta-account-main {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.meta-account-main strong {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--relay-ink);
  overflow-wrap: anywhere;
}

.meta-account-main small {
  font-size: 12px;
  color: var(--relay-ink-3);
  overflow-wrap: anywhere;
}

.meta-guide-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px;
  border: 1px solid var(--relay-stroke);
  border-radius: 10px;
  background: var(--relay-panel);
}

.meta-guide-title {
  display: flex;
  align-items: center;
  gap: 7px;
  color: var(--relay-ink);
  font-size: 13px;
}

.meta-guide-card ul {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.meta-guide-card li {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  font-size: 13px;
  color: var(--relay-ink-2);
  line-height: 1.45;
}

.meta-guide-num {
  display: grid;
  place-items: center;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: var(--relay-accent-soft);
  color: var(--relay-accent-text);
  font-size: 11px;
  font-weight: 600;
  flex-shrink: 0;
  margin-top: 1px;
}

.meta-notice {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 10px 12px;
  border: 1px solid var(--relay-accent-border);
  border-radius: 8px;
  background: var(--relay-accent-soft);
  color: var(--relay-accent-text);
  font-size: 12.5px;
  line-height: 1.45;
}

.meta-notice svg {
  flex-shrink: 0;
  margin-top: 2px;
}

.meta-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

@media (max-width: 820px) {
  .meta-channel-head {
    padding: 14px;
  }

  .meta-channel-body {
    padding: 14px;
  }

  .meta-actions {
    flex-direction: column;
    align-items: stretch;
  }

  .meta-actions > * {
    justify-content: center;
  }
}
</style>
