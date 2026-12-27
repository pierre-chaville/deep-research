<script setup>
import { onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { getJson } from '../api.js'
import AsyncState from '../components/ui/AsyncState.vue'
import Badge from '../components/ui/Badge.vue'
import JobPanel from '../components/launch/JobPanel.vue'
import { useLaunch } from '../components/launch/useLaunch.js'
import { useDiseases } from '../components/disease/useDiseases.js'
import { formatCost, formatDate, statusLabels } from '../labels.js'

const { diseaseName } = useDiseases()
const runs = ref([])
const loading = ref(false)
const error = ref('')

async function load() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  try {
    runs.value = await getJson('/api/runs', 'Could not load the research runs.')
  } catch (failure) {
    error.value = failure.message
  } finally {
    loading.value = false
  }
}

const statusTone = (run) => (run.status === 'finished' ? (run.report_accepted ? 'good' : 'caution') : 'neutral')
const { status: launch, refresh: refreshLaunch } = useLaunch()
onMounted(() => {
  load()
  refreshLaunch()
})
</script>

<template>
  <main class="mx-auto max-w-6xl px-6 py-12">
    <h1 class="font-serif text-5xl tracking-tight">Research runs</h1>
    <p class="mt-4 max-w-2xl text-lg text-emerald-950/75 dark:text-emerald-100/80">
      Multi-step investigations by the research agent: its plan, the sub-agents it launched, the evidence they verified, the critic's checks and the final report.
      Start one here, or with <code class="font-mono text-base">python -m gene_research research start "&lt;question&gt;"</code>.
    </p>
    <p class="mt-5">
      <RouterLink to="/runs/new" class="inline-block rounded-lg bg-[#245240] px-5 py-2.5 font-semibold text-white hover:bg-[#1b3f31]">Start a research run</RouterLink>
      <span v-if="launch && !launch.enabled" class="ml-3 text-sm text-emerald-950/70 dark:text-emerald-100/70">Off until GENE_RESEARCH_WEB_LAUNCH=1 is set in .env.</span>
    </p>
    <div v-if="launch?.job" class="mt-6"><JobPanel :job="launch.job" :kinds="['research', 'resume']" @changed="refreshLaunch(); load()" /></div>
    <div class="mt-8">
      <AsyncState :loading="loading && !runs.length" :error="error" :empty="!runs.length"
        loading-text="Loading research runs…" empty-text="No research runs were found in the runs folder.">
        <p class="text-sm" aria-live="polite">{{ runs.length }} runs, newest first</p>
        <ul class="mt-3 space-y-3">
          <li v-for="run in runs" :key="run.run_id"
            class="rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]">
            <div class="flex flex-wrap items-center gap-2 text-sm text-emerald-950/75 dark:text-emerald-100/80">
              <Badge :tone="statusTone(run)">{{ statusLabels[run.status] ?? run.status }}</Badge>
              <Badge>{{ diseaseName(run.disease) }}</Badge>
              <span>{{ formatDate(run.started_at) ?? run.run_id }}</span>
              <span class="font-mono">{{ run.run_id }}</span>
              <Badge v-if="run.seeded_by">Started by {{ run.seeded_by }}</Badge>
            </div>
            <h2 class="mt-2 text-lg font-semibold">
              <RouterLink :to="`/runs/${run.run_id}`" class="underline decoration-emerald-900/35 underline-offset-4 hover:decoration-current dark:decoration-emerald-200/50">
                {{ run.question || 'Question not recorded' }}
              </RouterLink>
            </h2>
            <dl class="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-sm">
              <div><dt class="inline font-semibold">Stop reason:</dt> <dd class="inline">{{ run.stop_reason ?? 'none yet' }}</dd></div>
              <div><dt class="inline font-semibold">Report:</dt> <dd class="inline">{{ run.report_accepted ? 'checked and accepted' : 'not accepted (fallback or missing)' }}</dd></div>
              <div><dt class="inline font-semibold">Evidence entries:</dt> <dd class="inline">{{ run.ledger_entries }}</dd></div>
              <div><dt class="inline font-semibold">Sub-agents:</dt> <dd class="inline">{{ run.spawns ?? 'not recorded' }}</dd></div>
              <div><dt class="inline font-semibold">Cost:</dt> <dd class="inline">{{ formatCost(run.cost_usd) ?? 'not recorded' }}</dd></div>
            </dl>
            <p v-if="run.evaluations.length" class="mt-3 flex flex-wrap gap-2 text-sm">
              <Badge v-for="score in run.evaluations" :key="score.scenario" :tone="score.passed ? 'good' : 'bad'">
                Evaluation {{ score.scenario }}: {{ score.passed ? 'passed' : 'failed' }}
              </Badge>
            </p>
          </li>
        </ul>
      </AsyncState>
    </div>
  </main>
</template>
