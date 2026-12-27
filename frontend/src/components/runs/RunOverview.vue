<script setup>
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import Badge from '../ui/Badge.vue'
import IdentifierLink from '../ui/IdentifierLink.vue'
import MeterBar from '../ui/MeterBar.vue'
import NotReported from '../ui/NotReported.vue'
import ScoreRun from '../launch/ScoreRun.vue'
import { useDiseases } from '../disease/useDiseases.js'
import { formatCost, formatDate, formatDuration } from '../../labels.js'

const props = defineProps({ detail: { type: Object, required: true } })
const emit = defineEmits(['changed'])
const { diseaseName } = useDiseases()
const budget = computed(() => props.detail.budget)
const limits = computed(() => budget.value.limits ?? props.detail.run.limits ?? {})
const fractions = computed(() => budget.value.fractions ?? {})
const failedSearches = computed(() => props.detail.searches.filter((search) => search.error).length)
const meters = computed(() => [
  { label: 'Time', fraction: fractions.value.wall_clock, detail: `${formatDuration(budget.value.seconds) ?? '?'} of ${limits.value.max_minutes ?? '?'} min` },
  { label: 'Cost', fraction: fractions.value.cost, detail: `${formatCost(budget.value.cost_usd) ?? '?'} of ${formatCost(limits.value.max_cost_usd) ?? '?'}` },
  { label: 'API calls', fraction: fractions.value.api_calls, detail: `${budget.value.api_calls ?? '?'} of ${limits.value.max_api_calls ?? '?'}` },
  { label: 'Sub-agent launches', fraction: fractions.value.spawns, detail: `${budget.value.spawns ?? '?'} of ${limits.value.max_spawns ?? '?'}` },
])
const counts = computed(() => [
  ['Sub-questions', props.detail.plan?.sub_questions.length ?? 0],
  ['Evidence entries', props.detail.ledger.length],
  ['Critic checks', props.detail.checks.length],
  ['Searches', `${props.detail.searches.length} (${failedSearches.value} failed)`],
  ['Rounds', props.detail.waves.length],
  ['Sub-agent reports', props.detail.notes.length],
])
const metricLabels = {
  fabrication_rate: 'Fabrication rate', citation_traceability: 'Citation traceability',
  quote_match_rate: 'Quote match rate', coverage_rate: 'Coverage rate',
  label_completeness: 'Label completeness', contradiction_surfacing: 'Contradiction surfacing',
}
</script>

<template>
  <div class="grid gap-6 lg:grid-cols-2">
    <section class="rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]" aria-labelledby="run-facts">
      <h2 id="run-facts" class="font-serif text-2xl">Run</h2>
      <dl class="mt-3 grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
        <dt class="font-semibold">Disease</dt><dd>{{ diseaseName(detail.summary.disease) }}</dd>
        <dt class="font-semibold">Started</dt><dd>{{ formatDate(detail.run.started_at) ?? detail.run.started_at }}</dd>
        <dt class="font-semibold">Stop reason</dt><dd>{{ detail.summary.stop_reason ?? 'none yet' }}</dd>
        <dt class="font-semibold">Report</dt><dd>{{ detail.summary.report_accepted ? 'Checked and accepted' : 'Not accepted: the run ended with the fallback report, or has not finished' }}</dd>
        <dt class="font-semibold">Orchestrator model</dt><dd class="font-mono">{{ detail.run.models?.orchestrator ?? '—' }}</dd>
        <dt class="font-semibold">Sub-agent model</dt><dd class="font-mono">{{ detail.run.models?.subagent ?? '—' }}</dd>
        <dt class="font-semibold">Prompt version</dt><dd class="font-mono">{{ detail.run.prompt_version ?? '—' }}</dd>
        <dt class="font-semibold">Analogist</dt><dd>{{ detail.run.analogist ? 'enabled' : 'disabled' }}</dd>
        <template v-if="detail.run.seeded_by"><dt class="font-semibold">Started by</dt><dd>{{ detail.run.seeded_by }}</dd></template>
      </dl>
      <h3 class="mt-5 font-semibold">Contents</h3>
      <dl class="mt-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
        <template v-for="[label, value] in counts" :key="label"><dt>{{ label }}</dt><dd>{{ value }}</dd></template>
      </dl>
    </section>

    <section class="rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]" aria-labelledby="run-budget">
      <h2 id="run-budget" class="font-serif text-2xl">Budget</h2>
      <p class="mt-1 text-sm text-emerald-950/70 dark:text-emerald-100/70">The run stops expanding at 100 % of any limit and is cut off at 110 %.</p>
      <div class="mt-4 space-y-4">
        <MeterBar v-for="meter in meters" :key="meter.label" v-bind="meter" />
      </div>
      <dl v-if="budget.cost_by_model" class="mt-5 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
        <template v-for="(cost, model) in budget.cost_by_model" :key="model"><dt class="font-mono">{{ model }}</dt><dd>{{ formatCost(cost) }}</dd></template>
        <dt>Tokens in / out</dt><dd>{{ budget.input_tokens ?? '?' }} / {{ budget.output_tokens ?? '?' }}</dd>
        <template v-if="budget.cost_unknown_calls"><dt>Calls without a known cost</dt><dd>{{ budget.cost_unknown_calls }}</dd></template>
      </dl>
    </section>

    <section class="rounded-xl border border-emerald-950/15 bg-white p-5 lg:col-span-2 dark:border-emerald-100/20 dark:bg-[#182720]" aria-labelledby="run-eval">
      <h2 id="run-eval" class="font-serif text-2xl">Evaluation</h2>
      <p v-if="!detail.evaluations.length" class="mt-2 text-sm">This run has not been scored. Score it with <code class="font-mono">python -m gene_research eval score {{ detail.summary.run_id }} --scenario &lt;name&gt;</code>.</p>
      <div v-for="score in detail.evaluations" :key="score.scenario" class="mt-3">
        <p class="flex flex-wrap items-center gap-2">
          <RouterLink :to="`/eval/${detail.summary.run_id}/${score.scenario}`" class="font-semibold underline underline-offset-4">Scenario {{ score.scenario }}</RouterLink>
          <Badge :tone="score.passed ? 'good' : 'bad'">{{ score.passed ? 'Passed' : 'Failed' }}</Badge>
        </p>
        <p class="mt-1 text-sm text-emerald-950/70 dark:text-emerald-100/70">Deterministic checks: every quote is re-verified against the stored text, and every citation is resolved against the ledger. No model judges pass or fail.</p>
        <dl class="mt-3 grid gap-x-6 gap-y-1 text-sm sm:grid-cols-3">
          <div v-for="(label, key) in metricLabels" :key="key"><dt class="inline font-semibold">{{ label }}:</dt> <dd class="inline">{{ score.metrics[key] ?? 'not applicable' }}</dd></div>
        </dl>
        <ul class="mt-3 flex flex-wrap gap-1.5">
          <li v-for="(passed, check) in score.checks" :key="check"><Badge :tone="passed ? 'good' : 'bad'">{{ check }}: {{ passed ? 'pass' : 'fail' }}</Badge></li>
        </ul>
      </div>
      <ScoreRun v-if="detail.summary.status === 'finished'" :run-id="detail.summary.run_id" :disease="detail.summary.disease" @scored="emit('changed')" />
    </section>

    <section v-if="detail.ingest_candidates.length" class="rounded-xl border border-emerald-950/15 bg-white p-5 lg:col-span-2 dark:border-emerald-100/20 dark:bg-[#182720]" aria-labelledby="run-ingest">
      <h2 id="run-ingest" class="font-serif text-2xl">Candidates for the knowledge base</h2>
      <p class="mt-1 text-sm">Records this run relied on, proposed for ingestion and extraction. <NotReported text="Not ingested automatically." /></p>
      <ul class="mt-3 flex flex-wrap gap-x-4 gap-y-1">
        <li v-for="identifier in detail.ingest_candidates" :key="identifier"><IdentifierLink :identifier="identifier" /></li>
      </ul>
    </section>
  </div>
</template>
