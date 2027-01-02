<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { FeatherIcon } from '@relay/ui'
import { activeMobileTab, splitMobileNav } from '../../services/mobileNav'

const props = defineProps({ items: { type: Array, required: true }, sections: { type: Array, default: () => [] }, view: String, section: String, badge: String })
const emit = defineEmits(['navigate', 'section'])
const open = defineModel('open', { type: Boolean, default: false })
const split = computed(() => splitMobileNav(props.items, props.sections))
const activeTab = computed(() => activeMobileTab(split.value.tabs, props.view, props.section))
const sheet = ref(null)
function go(name) {
  open.value = false
  emit('navigate', name)
}
function openTab(tab) {
  if (tab.section) goSection(tab.section)
  else go(tab.name)
}
function goSection(name) {
  open.value = false
  emit('section', name)
}
watch(open, async value => {
  if (!value) return
  await nextTick()
  sheet.value?.querySelector('button, a[href]')?.focus()
})
</script>

<template>
  <nav class="mobile-tabbar" aria-label="Relay sections">
    <button v-for="item in split.tabs" :key="item.name" type="button" class="mobile-tab" :class="{ active: activeTab === item.name }"
      :aria-current="activeTab === item.name ? 'page' : undefined" @click="openTab(item)">
      <span class="mobile-tab-icon"><FeatherIcon :name="item.icon" :size="20" />
        <span v-if="item.name === 'Messages' && badge" class="mobile-tab-badge" :aria-label="`${badge} unread chats`">{{ badge }}</span></span>
      <span>{{ item.label }}</span>
    </button>
    <button type="button" class="mobile-tab" :class="{ active: open || activeTab === 'More' }"
      aria-haspopup="dialog" :aria-expanded="open" @click="open = !open">
      <span class="mobile-tab-icon"><FeatherIcon name="menu" :size="20" /></span><span>More</span>
    </button>
  </nav>
  <Transition name="relay-fade">
    <button v-if="open" type="button" class="mobile-sheet-backdrop" aria-label="Close menu" @click="open = false" />
  </Transition>
  <Transition name="relay-sheet">
    <div v-if="open" ref="sheet" class="mobile-sheet" role="dialog" aria-modal="true" aria-label="More pages" @keydown.esc="open = false">
      <span class="mobile-sheet-handle" aria-hidden="true" />
      <button v-for="item in split.more" :key="item.name" type="button" class="mobile-sheet-item" :class="{ active: view === item.name }"
        :aria-current="view === item.name ? 'page' : undefined" @click="go(item.name)">
        <span class="mobile-sheet-icon"><FeatherIcon :name="item.icon" :size="18" /></span><span>{{ item.label }}</span>
        <FeatherIcon name="chevron-right" :size="16" class="mobile-sheet-chevron" />
      </button>
      <template v-if="sections.length">
        <p class="mobile-sheet-group">WhatsApp</p>
        <button v-for="item in sections" :key="item.name" type="button" class="mobile-sheet-item" :class="{ active: section === item.name }"
          :aria-current="section === item.name ? 'page' : undefined" @click="goSection(item.name)">
          <span class="mobile-sheet-icon"><FeatherIcon :name="item.icon" :size="18" /></span><span>{{ item.label }}</span>
          <FeatherIcon name="chevron-right" :size="16" class="mobile-sheet-chevron" />
        </button>
      </template>
      <slot name="footer" />
    </div>
  </Transition>
</template>
