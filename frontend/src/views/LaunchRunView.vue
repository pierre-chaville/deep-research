<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import { postJson } from '../api.js'
import AsyncState from '../components/ui/AsyncState.vue'
import ConfirmDialog from '../components/launch/ConfirmDialog.vue'
import DiseaseSelect from '../components/disease/DiseaseSelect.vue'
import { useDiseases } from '../components/disease/useDiseases.js'
import { blockedReason, useLaunch } from '../components/launch/useLaunch.js'
import { formatCost } from '../labels.js'

const router = useRouter()
const { status, error: statusError, refresh } = useLaunch()
const { diseases, defaultDisease, diseaseName } = useDiseases()
const disease = ref('')
watch(defaultDisease, (value) => (disease.value ||= value), { immediate: true })
const profile = computed(() => diseases.value.find((item) => item.id === disease.value))
const question = ref('')
const analogist = ref(true)
const limits = reactive({ max_cost_usd: 2, max_minutes: 45, max_api_calls: 600, max_depth: 3, max_spawns: 24 })
const reviewing = ref(false)
const busy = ref(false)
const error = ref('')

onMounted(refresh)
// Start from the agent's defaults, capped by the per-run ceiling.
watch(status, (value, previous) => {
  if (!value || previous) return
  Object.assign(limits, value.defaults, { max_cost_usd: Math.min(value.defaults.max_cost_usd, value.max_run_cost_usd, 2) })
})

const blocked = computed(() => blockedReason(status.value) ?? (status.value && !status.value.openrouter_key_set ? 'Set OPENROUTER_API_KEY in .env to run the research agent.' : null))
const worstCase = computed(() => (status.value ? limits.max_cost_usd * status.value.overrun : null))
const remainingToday = computed(() => (status.value?.spent_today_usd == null ? null : status.value.daily_cost_usd - status.value.spent_today_usd))
const costs = computed(() => [...(status.value?.finished_run_costs ?? [])].sort((a, b) => a - b))
const median = computed(() => (costs.value.length ? costs.value[Math.floor((costs.value.length - 1) / 2)] : null))
const problems = computed(() => {
  const list = []
  const text = question.value.trim()
  if (!profile.value) list.push('Choose a disease.')
  if (text.length < 10) list.push('Write the question in at least 10 characters.')
  if (text.length > 2000) list.push('Keep the question under 2000 characters.')
  if (status.value && limits.max_cost_usd > status.value.max_run_cost_usd) list.push(`The cost budget may not exceed ${formatCost(status.value.max_run_cost_usd)}.`)
  if (!(limits.max_cost_usd > 0)) list.push('Give a cost budget above zero.')
  if (remainingToday.value != null && worstCase.value > remainingToday.value) list.push(`This run may spend up to ${formatCost(worstCase.value)}, more than the ${formatCost(Math.max(remainingToday.value, 0))} left under today's ceiling.`)
  if (!(limits.max_minutes > 0 && limits.max_api_calls >= 1 && limits.max_spawns >= 1 && limits.max_depth >= 1 && limits.max_depth <= 5)) list.push('Check the other limits: positive values, citation depth from 1 to 5.')
  return list
})

async function launch() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    const launched = await postJson('/api/launch/research', { disease: disease.value, question: question.value.trim(), limits: { ...limits }, analogist: analogist.value }, 'Could not start the run.')
    await refresh()
    router.push(`/runs/${launched.key}`)
  } catch (failure) {
    error.value = failure.message
  } finally {
    busy.value = false
  }
}
const input = 'mt-1 w-full rounded-lg border border-emerald-950/25 bg-white px-3 py-2 dark:border-emerald-100/25 dark:bg-[#10201a]'
const fields = [
  { key: 'max_cost_usd', label: 'Cost budget (USD)', step: '0.1', min: '0.1' },
  { key: 'max_minutes', label: 'Time limit (minutes)', step: '1', min: '1' },
  { key: 'max_api_calls', label: 'Source API calls', step: '1', min: '1' },
  { key: 'max_spawns', label: 'Sub-agent launches', step: '1', min: '1' },
  { key: 'max_depth', label: 'Citation depth (1 to 5)', step: '1', min: '1', max: '5' },
]
</script>

<template>
  <main class="mx-auto max-w-4xl px-6 py-10">
    <p class="text-sm"><RouterLink to="/runs" class="underline underline-offset-4">All research runs</RouterLink></p>
    <h1 class="mt-3 font-serif text-4xl tracking-tight">Start a research run</h1>
    <p class="mt-3 text-emerald-950/75 dark:text-emerald-100/80">
      The research agent plans sub-questions, searches the literature and registries, verifies every quote against the stored source text, has a critic challenge the evidence and writes a cited report.
      The run continues in the background; its page shows progress as it goes.
    </p>

    <div class="mt-6">
    <AsyncState :loading="!status && !statusError" :error="statusError" loading-text="Loading the launch settings…">
      <form v-if="status" class="mt-6 space-y-6" @submit.prevent="reviewing = true">
        <p v-if="blocked" role="alert" class="rounded-lg bg-amber-50 p-4 text-sm text-amber-950 dark:bg-amber-950/60 dark:text-amber-100">{{ blocked }}</p>

        <div>
          <DiseaseSelect id="run-disease" v-model="disease" />
          <p class="mt-1 text-sm text-emerald-950/70 dark:text-emerald-100/70">Sets the genes, relevance terms and related disorders the agent works with. It does not rewrite your question.</p>
        </div>

        <div>
          <label for="question" class="block font-semibold">Research question</label>
          <textarea id="question" v-model="question" rows="3" :class="input" maxlength="2000"
            :placeholder="profile && `For example: Are there studies focused on improving communication in adults with ${profile.name}?`" />
          <p class="mt-1 text-sm text-amber-900 dark:text-amber-200">Do not include names or other details that could identify a patient: the question is sent to outside services.</p>
        </div>

        <fieldset>
          <legend class="font-semibold">Limits (hard ceilings)</legend>
          <p class="text-sm text-emerald-950/70 dark:text-emerald-100/70">The run stops when the first is reached and still writes a report from the evidence it has.</p>
          <div class="mt-3 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            <div v-for="field in fields" :key="field.key">
              <label :for="field.key" class="block text-sm font-semibold">{{ field.label }}</label>
              <input :id="field.key" v-model.number="limits[field.key]" type="number" :step="field.step" :min="field.min" :max="field.key === 'max_cost_usd' ? status.max_run_cost_usd : field.max" :class="input" required />
            </div>
          </div>
          <label class="mt-4 flex items-center gap-2 text-sm">
            <input v-model="analogist" type="checkbox" /> Offer the cross-disease analogist: it searches related disorders<template v-if="profile"> ({{ profile.related_disorders.join(', ') }})</template>; its evidence records the disorder actually studied, and the transfer to {{ profile?.name ?? 'the chosen disease' }} is its interpretation
          </label>
        </fieldset>

        <section class="rounded-xl border border-emerald-950/15 bg-white p-5 text-sm dark:border-emerald-100/20 dark:bg-[#182720]" aria-labelledby="cost-heading">
          <h2 id="cost-heading" class="font-semibold">What it may cost</h2>
          <ul class="mt-2 list-disc space-y-1 pl-5">
            <li>At most <strong>{{ formatCost(worstCase) }}</strong>: the cost budget plus the {{ Math.round((status.overrun - 1) * 100) }} % allowed before the hard stop.</li>
            <li v-if="costs.length">Finished runs so far cost {{ costs.map(formatCost).join(', ') }}<template v-if="costs.length > 2"> (median {{ formatCost(median) }})</template>. That is a record, not a prediction.</li>
            <li v-else>No finished run yet to compare with.</li>
            <li>
              Today: {{ formatCost(status.spent_today_usd) ?? 'unknown' }} spent of the {{ formatCost(status.daily_cost_usd) }} daily ceiling; at most {{ formatCost(status.max_run_cost_usd) }} per run.
            </li>
          </ul>
        </section>

        <ul v-if="question && problems.length" class="list-disc space-y-1 pl-5 text-sm text-red-900 dark:text-red-200" role="alert">
          <li v-for="problem in problems" :key="problem">{{ problem }}</li>
        </ul>
        <div class="flex justify-end">
          <button type="submit" class="rounded-lg bg-[#245240] px-5 py-2.5 font-semibold text-white hover:bg-[#1b3f31] disabled:opacity-60" :disabled="Boolean(blocked) || problems.length > 0">
            Review and start
          </button>
        </div>
      </form>
    </AsyncState>
    </div>

    <ConfirmDialog v-if="status" :open="reviewing" title="Start this research run?" :confirm-label="`Start run (spends up to ${formatCost(worstCase)})`"
      :busy="busy" :error="error" @close="reviewing = false" @confirm="launch">
      <p class="font-semibold">{{ question.trim() }}</p>
      <dl class="mt-3 grid grid-cols-2 gap-x-4 gap-y-1">
        <dt>Disease</dt><dd class="font-semibold">{{ diseaseName(disease) }}</dd>
        <dt>Models</dt><dd class="font-mono text-xs">{{ status.models.orchestrator }} (orchestrator, critic) · {{ status.models.subagent }} (other sub-agents)</dd>
        <dt>Cost budget</dt><dd>{{ formatCost(limits.max_cost_usd) }}, hard stop at {{ formatCost(worstCase) }}</dd>
        <dt>Time limit</dt><dd>{{ limits.max_minutes }} min</dd>
        <dt>Source API calls</dt><dd>{{ limits.max_api_calls }}</dd>
        <dt>Sub-agent launches</dt><dd>{{ limits.max_spawns }}</dd>
        <dt>Citation depth</dt><dd>{{ limits.max_depth }}</dd>
        <dt>Analogist</dt><dd>{{ analogist ? 'offered' : 'not offered' }}</dd>
      </dl>
      <p class="mt-3">The question and what the agent reads are sent to:</p>
      <ul class="list-disc pl-5"><li v-for="service in status.external_services" :key="service">{{ service }}</li></ul>
      <p class="mt-3">The run uses your OpenRouter key and is charged to it. You can stop it from its page; what it spent until then stays spent.</p>
    </ConfirmDialog>
  </main>
</template>
