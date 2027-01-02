<script setup>
import { Button, Dialog } from '@relay/ui'
// The rows that are not sent, each with its reason, and the same as Excel.
defineProps({ campaign: { type: Object, required: true }, busy: Boolean })
defineEmits(['download'])
const open = defineModel({ type: Boolean, default: false })
</script>

<template>
  <Dialog v-model="open" :options="{ title: 'Rows that are left out', size: 'lg' }">
    <table><thead><tr><th scope="col">Row</th><th scope="col">Mobile number</th><th scope="col">Why</th></tr></thead>
      <tbody><tr v-for="row in campaign.error_rows" :key="row.sheet_row"><td>{{ row.sheet_row }}</td><td>{{ row.destination || 'Missing' }}</td><td>{{ row.destination ? row.reason : 'No mobile number' }}</td></tr></tbody></table>
    <p v-if="campaign.error_rows?.length === 50" class="work-quiet">These are the first 50. All are in the Excel file.</p>
    <ul v-if="campaign.file_issues?.length" class="work-quiet"><li v-for="(issue, index) in campaign.file_issues" :key="index">{{ issue.filename }}: {{ issue.reason }}</li></ul>
    <template #actions><Button label="Excel" icon-left="download" variant="outline" :loading="busy" @click="$emit('download')" /><Button label="Close" variant="solid" @click="open = false" /></template>
  </Dialog>
</template>

<style scoped>
table { width:100%; border-collapse:collapse; font-size:14px; line-height:20px; table-layout:fixed; }
th, td { padding:9px 8px 9px 0; border-bottom:1px solid var(--relay-stroke); text-align:left; vertical-align:top; overflow-wrap:anywhere; }
th { color:var(--relay-ink-3); font-size:12px; font-weight:500; }
th:first-child { width:52px; } th:nth-child(2) { width:36%; }
ul, p { margin-top:10px; }
</style>
