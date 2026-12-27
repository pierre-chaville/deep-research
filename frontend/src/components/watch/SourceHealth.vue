<script setup>
// Per source: its poll status in recent weeks and the watermark it was polled through.
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import { formatDate, sourceStatusLabels } from '../../labels.js'

const props = defineProps({
  weeks: { type: Array, required: true }, // newest first
  watermarks: { type: Object, required: true },
})
const shown = computed(() => props.weeks.slice(0, 8))
const sources = computed(() => {
  const labels = {}
  for (const week of shown.value) for (const [source, item] of Object.entries(week.sources)) labels[source] ??= item.label
  for (const source of Object.keys(props.watermarks)) labels[source] ??= source
  return Object.entries(labels).map(([source, label]) => ({ source, label }))
})
const cellClass = (status) =>
  status === 'ok'
    ? 'text-emerald-900 dark:text-emerald-200'
    : status === 'failed'
      ? 'font-semibold text-red-900 dark:text-red-200'
      : 'text-emerald-950/60 dark:text-emerald-100/60'
</script>

<template>
  <div class="overflow-x-auto rounded-xl border border-emerald-950/15 bg-white dark:border-emerald-100/20 dark:bg-[#182720]">
    <table class="w-full text-sm">
      <caption class="sr-only">Poll status of each source per week, and its watermark</caption>
      <thead>
        <tr class="border-b border-emerald-950/15 text-left dark:border-emerald-100/20">
          <th scope="col" class="px-4 py-2">Source</th>
          <th v-for="week in shown" :key="week.week" scope="col" class="px-3 py-2">
            <RouterLink :to="{ path: `/watch/${week.week}`, query: { disease: week.disease } }" class="underline underline-offset-4">{{ week.week }}</RouterLink>
          </th>
          <th scope="col" class="px-4 py-2">Polled through</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in sources" :key="row.source" class="border-b border-emerald-950/10 last:border-0 dark:border-emerald-100/10">
          <th scope="row" class="px-4 py-2 text-left font-semibold">{{ row.label }}</th>
          <td v-for="week in shown" :key="week.week" class="px-3 py-2" :class="cellClass(week.sources[row.source]?.status)"
            :title="week.sources[row.source]?.error ?? undefined">
            <template v-if="week.sources[row.source]">
              {{ sourceStatusLabels[week.sources[row.source].status] ?? week.sources[row.source].status }}
              <span v-if="week.sources[row.source].first_poll" class="text-xs font-normal">(first poll)</span>
            </template>
            <template v-else>not configured</template>
          </td>
          <td class="px-4 py-2">{{ formatDate(watermarks[row.source]) ?? 'never succeeded' }}</td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
