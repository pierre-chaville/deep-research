<script setup>
import { computed, onMounted, ref } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { getJson } from '../api.js'
import AsyncState from '../components/ui/AsyncState.vue'
import Badge from '../components/ui/Badge.vue'
import { describeCheck, runStarted, tableMetrics, trend } from '../components/eval/metrics.js'
import { useDiseases } from '../components/disease/useDiseases.js'
import { formatCost, formatDate, humanize } from '../labels.js'

const route = useRoute()
const router = useRouter()
const { diseaseName } = useDiseases()
const overview = ref(null)
const loading = ref(false)
const error = ref('')

async function load() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  try {
    overview.value = await getJson('/api/eval', 'Could not load the evaluations.')
  } catch (failure) {
    error.value = failure.message
  } finally {
    loading.value = false
  }
}
onMounted(load)

const scenarioFilter = computed({
  get: () => route.query.scenario ?? '',
  set: (value) => router.replace({ query: value ? { scenario: value } : {} }),
})
// Newest first, each with the previous score of the same scenario for the trend.
const rows = computed(() => {
  const previous = {}
  const out = []
  for (const result of overview.value?.results ?? []) {
    out.push({ result, previous: previous[result.scenario] ?? null })
    previous[result.scenario] = result
  }
  return out.reverse().filter((row) => !scenarioFilter.value || row.result.scenario === scenarioFilter.value)
})
const resultsOf = (name) => (overview.value?.results ?? []).filter((result) => result.scenario === name)
const latest = (name) => resultsOf(name).at(-1) ?? null
const trendText = { better: '▲ better than the previous score', worse: '▼ worse than the previous score' }
</script>

<template>
  <main class="mx-auto max-w-6xl px-6 py-12">
    <h1 class="font-serif text-5xl tracking-tight">Evaluation</h1>
    <p class="mt-4 max-w-3xl text-lg text-emerald-950/75 dark:text-emerald-100/80">
      Research runs scored against scenarios with deterministic property checks: every ledger quote is re-verified against its stored passage and every citation in the report is resolved against the ledger.
      No model judges pass or fail, and a scenario has no expected answer.
    </p>
    <p class="mt-2 text-sm text-emerald-950/70 dark:text-emerald-100/70">
      Score a run with <code class="font-mono">python -m gene_research eval score &lt;run id&gt; --scenario &lt;name&gt;</code>, or run a scenario live with <code class="font-mono">python -m gene_research eval run --scenario &lt;name&gt;</code>.
    </p>

    <div class="mt-8">
      <AsyncState :loading="loading && !overview" :error="error" loading-text="Loading the evaluations…">
        <template v-if="overview">
          <p v-if="overview.runs_error" role="alert" class="mb-4 text-sm text-red-900 dark:text-red-200">{{ overview.runs_error }}</p>

          <section aria-labelledby="scenarios-heading">
            <h2 id="scenarios-heading" class="font-serif text-3xl">Scenarios</h2>
            <p v-if="!overview.scenarios.length" class="mt-2 text-sm">No scenario in <code class="font-mono">eval/scenarios/</code>.</p>
            <div class="mt-4 grid gap-4 md:grid-cols-2">
              <article v-for="scenario in overview.scenarios" :key="scenario.name"
                class="rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]">
                <div class="flex flex-wrap items-center gap-2">
                  <h3 class="font-mono text-lg font-semibold">{{ scenario.name }}</h3>
                  <Badge>{{ diseaseName(scenario.disease) }}</Badge>
                  <Badge v-if="latest(scenario.name)" :tone="latest(scenario.name).passed ? 'good' : 'bad'">
                    Latest score {{ latest(scenario.name).passed ? 'passed' : 'failed' }}
                  </Badge>
                  <Badge v-else>Never scored</Badge>
                </div>
                <p class="mt-2">{{ scenario.question }}</p>
                <h4 class="mt-3 text-sm font-semibold">Property checks</h4>
                <ul class="mt-1 list-disc space-y-0.5 pl-5 text-sm">
                  <li v-for="(value, key) in scenario.checks ?? {}" :key="key">
                    <template v-if="key === 'report_mentions'">The report body mentions {{ value.map((phrase) => `“${phrase}”`).join(', ') }}</template>
                    <template v-else>{{ describeCheck(key, scenario.checks, {}).label }}</template>
                  </li>
                </ul>
                <p v-if="scenario.budget" class="mt-3 text-sm text-emerald-950/70 dark:text-emerald-100/70">
                  Run budget: {{ formatCost(scenario.budget.max_cost_usd) }}, {{ scenario.budget.max_minutes }} min, {{ scenario.budget.max_api_calls }} API calls, {{ scenario.budget.max_spawns }} sub-agents, citation depth {{ scenario.budget.max_depth }}.
                </p>
                <p v-if="scenario.seeded_conflicts?.length" class="mt-1 text-sm">{{ scenario.seeded_conflicts.length }} seeded conflicts must be surfaced.</p>
                <p class="mt-3 text-sm">
                  {{ resultsOf(scenario.name).length }} {{ resultsOf(scenario.name).length === 1 ? 'score' : 'scores' }}.
                  <button v-if="resultsOf(scenario.name).length" type="button" class="font-semibold underline underline-offset-4" @click="scenarioFilter = scenario.name">Show its history</button>
                </p>
              </article>
            </div>
          </section>

          <section class="mt-12" aria-labelledby="results-heading">
            <div class="flex flex-wrap items-end justify-between gap-3">
              <h2 id="results-heading" class="font-serif text-3xl">Scores</h2>
              <div>
                <label for="scenario-filter" class="block text-sm font-semibold">Scenario</label>
                <select id="scenario-filter" v-model="scenarioFilter" class="mt-1 rounded-lg border border-emerald-950/25 bg-white px-3 py-2 text-sm dark:border-emerald-100/25 dark:bg-[#182720]">
                  <option value="">All</option>
                  <option v-for="scenario in overview.scenarios" :key="scenario.name" :value="scenario.name">{{ scenario.name }}</option>
                </select>
              </div>
            </div>
            <p class="mt-1 text-sm text-emerald-950/70 dark:text-emerald-100/70" aria-live="polite">
              {{ rows.length }} {{ rows.length === 1 ? 'score' : 'scores' }}, newest run first. Arrows compare with the previous score of the same scenario, to catch regressions after a prompt or model change.
            </p>
            <p v-if="!rows.length" class="mt-4 text-sm">No score saved in <code class="font-mono">eval/results/</code><template v-if="scenarioFilter"> for this scenario</template>.</p>
            <div v-else class="mt-4 overflow-x-auto rounded-xl border border-emerald-950/15 bg-white dark:border-emerald-100/20 dark:bg-[#182720]">
              <table class="w-full text-sm">
                <thead>
                  <tr class="border-b border-emerald-950/15 text-left align-bottom dark:border-emerald-100/20">
                    <th scope="col" class="px-4 py-2">Run</th>
                    <th scope="col" class="px-3 py-2">Scenario</th>
                    <th scope="col" class="px-3 py-2">Result</th>
                    <th v-for="metric in tableMetrics" :key="metric.key" scope="col" class="px-3 py-2">{{ metric.label }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="{ result, previous } in rows" :key="`${result.run_id}-${result.scenario}`" class="border-b border-emerald-950/10 align-top last:border-0 dark:border-emerald-100/10">
                    <th scope="row" class="px-4 py-2 text-left font-normal">
                      <RouterLink :to="`/eval/${result.run_id}/${result.scenario}`" class="font-semibold underline underline-offset-4">{{ formatDate(runStarted(result.run_id)) ?? result.run_id }}</RouterLink>
                      <p class="max-w-xs text-emerald-950/70 dark:text-emerald-100/70">{{ result.question ?? 'Run files not found' }}</p>
                    </th>
                    <td class="px-3 py-2 font-mono">{{ result.scenario }}</td>
                    <td class="px-3 py-2">
                      <Badge :tone="result.passed ? 'good' : 'bad'">{{ result.passed ? 'Passed' : 'Failed' }}</Badge>
                      <p v-if="!result.passed" class="mt-1 text-xs">{{ Object.entries(result.checks).filter(([, ok]) => !ok).map(([key]) => humanize(key)).join(', ') }}</p>
                    </td>
                    <td v-for="metric in tableMetrics" :key="metric.key" class="px-3 py-2">
                      {{ metric.format(result.metrics[metric.key]) }}
                      <span v-if="trend(metric, result, previous)" class="block text-xs"
                        :class="trend(metric, result, previous) === 'worse' ? 'font-semibold text-red-900 dark:text-red-200' : 'text-emerald-900 dark:text-emerald-200'">
                        {{ trendText[trend(metric, result, previous)] }}
                      </span>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>
        </template>
      </AsyncState>
    </div>
  </main>
</template>
