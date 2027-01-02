<script setup>
import { Badge } from '@relay/ui'
import { lineSummary } from '../../services/flowLines.js'
import { resultTheme } from '../../services/flowWaiting.js'
// The answers of a campaign in one row: "Yes: Confirmed".
defineProps({ flow: { type: Object, required: true } })
const says = (line, nodes) => lineSummary(line, nodes).result
</script>

<template>
  <ul class="flow-summary"><template v-for="line in flow.lines" :key="line.key"><li v-if="says(line, flow.nodes)"><Badge class="work-pill" :label="`${line.label}: ${says(line, flow.nodes)}`" :theme="resultTheme(says(line, flow.nodes), flow.draft?.settings?.colors)" /></li></template></ul>
</template>

<style scoped>.flow-summary { display:flex; flex-wrap:wrap; gap:8px; margin-top:8px; }</style>
