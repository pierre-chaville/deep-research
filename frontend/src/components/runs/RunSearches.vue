<script setup>
import { computed, ref } from 'vue'
import Badge from '../ui/Badge.vue'
import { formatDate, humanize } from '../../labels.js'

const props = defineProps({ detail: { type: Object, required: true } })
const source = ref('all')
const outcome = ref('all')
const text = ref('')

const sources = computed(() => {
  const totals = {}
  for (const search of props.detail.searches) {
    const item = (totals[search.source] ??= { source: search.source, searches: 0, failed: 0, empty: 0 })
    item.searches += 1
    if (search.error) item.failed += 1
    else if (!search.results) item.empty += 1
  }
  return Object.values(totals).sort((a, b) => b.searches - a.searches)
})
const rows = computed(() => {
  const needle = text.value.trim().toLowerCase()
  return props.detail.searches.filter((search) =>
    (source.value === 'all' || search.source === source.value)
    && (outcome.value === 'all'
      || (outcome.value === 'failed' && search.error)
      || (outcome.value === 'empty' && !search.error && !search.results)
      || (outcome.value === 'results' && !search.error && search.results))
    && (!needle || search.query.toLowerCase().includes(needle)))
})
</script>

<template>
  <p class="max-w-3xl text-sm text-emerald-950/70 dark:text-emerald-100/70">
    Every search and citation hop the agents made, including failed and empty ones. An empty search shows what was looked for, where and when; it is not evidence that nothing exists.
  </p>
  <div class="mt-4 overflow-x-auto">
    <table class="text-sm">
      <caption class="sr-only">Searches by source</caption>
      <thead><tr class="text-left"><th class="pr-6">Source</th><th class="pr-6">Searches</th><th class="pr-6">Empty</th><th>Failed</th></tr></thead>
      <tbody>
        <tr v-for="item in sources" :key="item.source"><td class="pr-6">{{ item.source }}</td><td class="pr-6">{{ item.searches }}</td><td class="pr-6">{{ item.empty }}</td><td :class="item.failed ? 'font-semibold text-red-900 dark:text-red-200' : ''">{{ item.failed }}</td></tr>
      </tbody>
    </table>
  </div>
  <form class="mt-5 flex flex-wrap items-end gap-4" @submit.prevent>
    <div>
      <label for="se-source" class="block text-sm font-semibold">Source</label>
      <select id="se-source" v-model="source" class="mt-1 rounded-lg border border-emerald-950/30 bg-white px-3 py-2 dark:border-emerald-100/35 dark:bg-[#101a16]">
        <option value="all">All</option>
        <option v-for="item in sources" :key="item.source" :value="item.source">{{ item.source }}</option>
      </select>
    </div>
    <div>
      <label for="se-outcome" class="block text-sm font-semibold">Outcome</label>
      <select id="se-outcome" v-model="outcome" class="mt-1 rounded-lg border border-emerald-950/30 bg-white px-3 py-2 dark:border-emerald-100/35 dark:bg-[#101a16]">
        <option value="all">All</option>
        <option value="results">With results</option>
        <option value="empty">No results</option>
        <option value="failed">Failed</option>
      </select>
    </div>
    <div class="grow">
      <label for="se-text" class="block text-sm font-semibold">Query contains</label>
      <input id="se-text" v-model="text" type="search" class="mt-1 w-full rounded-lg border border-emerald-950/30 px-3 py-2 dark:border-emerald-100/35 dark:bg-[#101a16]">
    </div>
  </form>
  <p class="mt-4 text-sm" aria-live="polite">{{ rows.length }} of {{ detail.searches.length }} searches</p>
  <div class="mt-2 overflow-x-auto rounded-xl border border-emerald-950/15 bg-white dark:border-emerald-100/20 dark:bg-[#182720]">
    <table class="w-full text-sm">
      <thead class="border-b border-emerald-950/15 text-left dark:border-emerald-100/20">
        <tr><th class="px-3 py-2">ID</th><th class="px-3 py-2">Tool</th><th class="px-3 py-2">Source</th><th class="px-3 py-2">Query</th><th class="px-3 py-2">Results</th><th class="px-3 py-2">When</th></tr>
      </thead>
      <tbody>
        <tr v-for="search in rows" :key="search.id" class="border-b border-emerald-950/10 align-top last:border-0 dark:border-emerald-100/10">
          <td class="px-3 py-2 font-mono">{{ search.id }}</td>
          <td class="px-3 py-2">{{ humanize(search.tool) }}</td>
          <td class="px-3 py-2">{{ search.source }}</td>
          <td class="px-3 py-2 font-mono text-xs break-all">{{ search.query }}</td>
          <td class="px-3 py-2">
            <Badge v-if="search.error" tone="bad">failed: {{ search.error }}</Badge>
            <template v-else>{{ search.results }}</template>
          </td>
          <td class="px-3 py-2 whitespace-nowrap">{{ formatDate(search.at) }}</td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
