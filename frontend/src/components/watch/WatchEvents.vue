<script setup>
// Materiality events: the rule that matched, its subject, and what escalation did.
// Accepts both a week's step results (run_id, cost_usd, ...) and stored rows (escalation_*).
import { RouterLink } from 'vue-router'
import Badge from '../ui/Badge.vue'
import { diseaseQuery } from '../disease/useDiseases.js'
import { eventStatusLabels, formatCost, humanize } from '../../labels.js'

defineProps({
  events: { type: Array, required: true },
  showWeek: { type: Boolean, default: false },
  disease: { type: String, default: '' }, // kept on the links to the weeks
})
const runId = (event) => event.run_id ?? event.escalation_run_id ?? null
const cost = (event) => event.cost_usd ?? event.escalation_cost_usd ?? null
const stopReason = (event) => event.stop_reason ?? event.escalation_stop_reason ?? null
const tone = (status) => ({ escalated: 'good', escalation_failed: 'bad', pending: 'neutral' })[status] ?? 'caution'
</script>

<template>
  <ul class="space-y-3">
    <li v-for="event in events" :key="`${event.week ?? ''}-${event.rule_id}-${event.subject}`"
      class="rounded-lg border border-emerald-950/15 p-4 text-sm dark:border-emerald-100/20">
      <p class="flex flex-wrap items-center gap-2">
        <RouterLink v-if="showWeek" :to="{ path: `/watch/${event.week}`, query: diseaseQuery(disease) }" class="font-semibold underline underline-offset-4">{{ event.week }}</RouterLink>
        <Badge>{{ humanize(event.rule_id) }}</Badge>
        <RouterLink v-if="event.study_id" :to="`/kb/studies/${event.study_id}`" class="font-mono underline underline-offset-4">{{ event.subject }}</RouterLink>
        <span v-else class="font-mono">{{ event.subject }}</span>
        <Badge :tone="tone(event.status)">{{ eventStatusLabels[event.status] ?? event.status }}</Badge>
      </p>
      <p class="mt-2"><span class="font-semibold">Question set by the rule:</span> {{ event.question }}</p>
      <p v-if="event.reason" class="mt-1 text-emerald-950/70 dark:text-emerald-100/70">{{ event.reason }}</p>
      <p v-if="runId(event)" class="mt-1">
        Research run
        <RouterLink :to="`/runs/${runId(event)}`" class="font-mono underline underline-offset-4">{{ runId(event) }}</RouterLink>
        <template v-if="stopReason(event)"> · stopped: {{ humanize(stopReason(event)) }}</template>
        <template v-if="cost(event) != null"> · {{ formatCost(cost(event)) }}</template>
      </p>
    </li>
  </ul>
</template>
