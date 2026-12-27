<script setup>
import { computed, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { getJson } from '../api.js'
import AsyncState from '../components/ui/AsyncState.vue'
import Badge from '../components/ui/Badge.vue'
import { coverageLabels, describeCheck, isCovered, runStarted } from '../components/eval/metrics.js'
import { formatCost, formatDate, humanize, percent } from '../labels.js'

const props = defineProps({
  runId: { type: String, required: true },
  scenario: { type: String, required: true },
})
const result = ref(null)
const scenarioChecks = ref(null) // the scenario's current thresholds, for scores that lack them
const loading = ref(false)
const error = ref('')

async function load() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  result.value = null
  scenarioChecks.value = null
  try {
    result.value = await getJson(`/api/eval/results/${encodeURIComponent(props.runId)}/${encodeURIComponent(props.scenario)}`, 'Could not load this score.')
    document.title = `Evaluation ${props.scenario} · Genetic Disease Research Assistant`
    if (!result.value.expected) {
      const overview = await getJson('/api/eval', 'Could not load the scenario thresholds.')
      scenarioChecks.value = overview.scenarios.find((item) => item.name === props.scenario)?.checks ?? null
    }
  } catch (failure) {
    error.value = failure.message
  } finally {
    loading.value = false
  }
}
watch(() => [props.runId, props.scenario], load, { immediate: true })

const thresholds = computed(() => result.value?.expected ?? scenarioChecks.value)
const metrics = computed(() => result.value?.metrics ?? {})
const rate = (value) => (value == null ? 'not applicable' : percent(value))
const runLink = (query = {}) => ({ path: `/runs/${props.runId}`, query })
const card = 'rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]'
const muted = 'text-sm text-emerald-950/70 dark:text-emerald-100/70'
</script>

<template>
  <main class="mx-auto max-w-6xl px-6 py-10">
    <p class="text-sm"><RouterLink to="/eval" class="underline underline-offset-4">Evaluation</RouterLink></p>
    <AsyncState :loading="loading" :error="error" loading-text="Loading the score…">
      <template v-if="result">
        <div class="mt-3 flex flex-wrap items-center gap-3">
          <h1 class="font-serif text-4xl tracking-tight">Scenario <span class="font-mono">{{ result.scenario }}</span></h1>
          <Badge :tone="result.passed ? 'good' : 'bad'">{{ result.passed ? 'Passed' : 'Failed' }}</Badge>
        </div>
        <p class="mt-2">
          Run <RouterLink :to="runLink()" class="font-mono underline underline-offset-4">{{ runId }}</RouterLink>
          <template v-if="runStarted(runId)">, started {{ formatDate(runStarted(runId)) }}</template>.
          <span v-if="result.question"> Question: {{ result.question }}</span>
          <span v-else class="text-amber-900 dark:text-amber-200"> The run's files were not found, so its evidence cannot be opened.</span>
        </p>
        <p :class="['mt-1', muted]">Scored {{ formatDate(result.scored_at) }}. A score is a snapshot: rescoring after a change to the scoring code can give a different result.</p>

        <div class="mt-8 grid gap-6 lg:grid-cols-2">
          <section :class="[card, 'lg:col-span-2']" aria-labelledby="checks-heading">
            <h2 id="checks-heading" class="font-serif text-2xl">Property checks</h2>
            <p v-if="!result.expected" class="mt-1 text-sm text-amber-900 dark:text-amber-200">
              This score was saved before thresholds were recorded with it. The thresholds below are the scenario's current ones, which may differ from those it was scored against.
            </p>
            <table class="mt-3 w-full text-sm">
              <thead>
                <tr class="border-b border-emerald-950/15 text-left dark:border-emerald-100/20">
                  <th scope="col" class="py-2 pr-4">Check</th><th scope="col" class="py-2 pr-4">Measured</th><th scope="col" class="py-2">Result</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(passed, key) in result.checks" :key="key" class="border-b border-emerald-950/10 last:border-0 dark:border-emerald-100/10">
                  <th scope="row" class="py-2 pr-4 text-left font-normal">{{ describeCheck(key, thresholds, metrics).label }}</th>
                  <td class="py-2 pr-4">{{ describeCheck(key, thresholds, metrics).actual ?? '—' }}</td>
                  <td class="py-2"><Badge :tone="passed ? 'good' : 'bad'">{{ passed ? 'pass' : 'fail' }}</Badge></td>
                </tr>
              </tbody>
            </table>
          </section>

          <section :class="card" aria-labelledby="integrity-heading">
            <h2 id="integrity-heading" class="font-serif text-2xl">Citation integrity</h2>
            <dl class="mt-3 space-y-2 text-sm">
              <div><dt class="inline font-semibold">Citation traceability:</dt> <dd class="inline">{{ rate(metrics.citation_traceability) }} of {{ metrics.citation_markers }} citation markers in the report body resolve to a ledger entry</dd></div>
              <div>
                <dt class="inline font-semibold">Quotes re-verified:</dt>
                <dd class="ml-1 inline">{{ rate(metrics.quote_match_rate) }} ({{ metrics.quote_match?.exact ?? 0 }} exact, {{ metrics.quote_match?.normalized ?? 0 }} after normalization, {{ metrics.quote_match?.failed ?? 0 }} failed)</dd>
              </div>
              <div><dt class="inline font-semibold">Fabrication rate:</dt> <dd class="inline">{{ rate(metrics.fabrication_rate) }} (failed quotes and unresolved markers over ledger entries and markers)</dd></div>
            </dl>
            <template v-if="result.details">
              <div v-if="result.details.failed_quotes.length" class="mt-4 text-sm">
                <p class="font-semibold text-red-900 dark:text-red-200">Ledger entries whose quote no longer matches its stored passage</p>
                <p class="mt-1 flex flex-wrap gap-1.5">
                  <RouterLink v-for="entry in result.details.failed_quotes" :key="entry" :to="runLink({ tab: 'evidence', entry })"
                    class="rounded border border-red-700/40 px-1.5 font-mono text-xs hover:bg-red-50 dark:border-red-300/40 dark:hover:bg-red-950">{{ entry }}</RouterLink>
                </p>
              </div>
              <div v-if="result.details.unresolved_markers.length" class="mt-4 text-sm">
                <p class="font-semibold text-red-900 dark:text-red-200">Citation markers in the report with no ledger entry</p>
                <p class="mt-1">
                  <span class="font-mono">{{ result.details.unresolved_markers.join(', ') }}</span>.
                  <RouterLink :to="runLink({ tab: 'report' })" class="underline underline-offset-4">Open the report</RouterLink>
                </p>
              </div>
            </template>
            <p v-else :class="['mt-4', muted]">This score predates the recording of which entries failed; rescore the run to list them.</p>
          </section>

          <section :class="card" aria-labelledby="coverage-heading">
            <h2 id="coverage-heading" class="font-serif text-2xl">Coverage of the plan</h2>
            <p :class="['mt-1', muted]">Each active sub-question is covered by evidence, or recorded as an evidence gap with the searches that found nothing. {{ rate(metrics.coverage_rate) }} are.</p>
            <ul class="mt-3 space-y-1 text-sm">
              <li v-for="(value, id) in metrics.coverage ?? {}" :key="id" class="flex flex-wrap items-center gap-2">
                <span class="font-mono font-semibold">{{ id }}</span>
                <Badge :tone="isCovered(value) ? 'good' : 'bad'">{{ coverageLabels[value] ?? 'missing' }}</Badge>
                <span v-if="!isCovered(value)">{{ value }}</span>
              </li>
            </ul>
            <p class="mt-3 text-sm"><RouterLink :to="runLink({ tab: 'plan' })" class="underline underline-offset-4">Open the run's plan</RouterLink></p>
            <dl class="mt-4 space-y-2 text-sm">
              <div><dt class="inline font-semibold">Label completeness:</dt> <dd class="inline">{{ rate(metrics.label_completeness) }} of ledger entries have a study design and an endpoint domain</dd></div>
              <div>
                <dt class="inline font-semibold">Seeded conflicts surfaced:</dt>
                <dd class="ml-1 inline">{{ metrics.contradiction_surfacing == null ? 'not applicable (the scenario seeds no conflict)' : percent(metrics.contradiction_surfacing) }}</dd>
              </div>
            </dl>
          </section>

          <section :class="[card, 'lg:col-span-2']" aria-labelledby="process-heading">
            <h2 id="process-heading" class="font-serif text-2xl">How the run went</h2>
            <dl class="mt-3 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2 lg:grid-cols-4">
              <div><dt class="font-semibold">Ledger entries</dt><dd>{{ metrics.ledger_entries }}</dd></div>
              <div><dt class="font-semibold">Critic checks</dt><dd>{{ metrics.adversarial_checks }}</dd></div>
              <div><dt class="font-semibold">Rounds</dt><dd>{{ metrics.waves }}</dd></div>
              <div><dt class="font-semibold">Stop reason</dt><dd>{{ humanize(metrics.stop_reason) ?? 'not recorded' }}</dd></div>
              <div><dt class="font-semibold">Report</dt><dd>{{ metrics.report_accepted ? 'checked and accepted' : 'not accepted (fallback)' }}</dd></div>
              <div><dt class="font-semibold">Cost</dt><dd>{{ formatCost(metrics.cost_usd) ?? 'not recorded' }}</dd></div>
              <div><dt class="font-semibold">API calls</dt><dd>{{ metrics.api_calls ?? 'not recorded' }}</dd></div>
              <div><dt class="font-semibold">Sub-agents</dt><dd>{{ metrics.spawns ?? 'not recorded' }}</dd></div>
            </dl>
          </section>
        </div>
      </template>
    </AsyncState>
  </main>
</template>
