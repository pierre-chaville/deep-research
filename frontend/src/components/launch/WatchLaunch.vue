<script setup>
// Run (or resume) one disease's current watch week from the browser, after a confirmation.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { postJson } from '../../api.js'
import ConfirmDialog from './ConfirmDialog.vue'
import JobPanel from './JobPanel.vue'
import { useDiseases } from '../disease/useDiseases.js'
import { blockedReason, useLaunch } from './useLaunch.js'
import { formatCost } from '../../labels.js'

const props = defineProps({ disease: { type: String, default: '' } }) // '' is the API's default
const emit = defineEmits(['changed'])
const { status, error: statusError, refresh } = useLaunch()
const { diseaseName } = useDiseases()
const confirming = ref(false)
const busy = ref(false)
const error = ref('')
let timer = null

const week = computed(() => status.value?.current_week)
// The shared status can still be about the disease shown before.
const current = computed(() => !props.disease || status.value?.disease === props.disease)
const blocked = computed(() => {
  if (!current.value) return statusError.value || 'Loading the launch settings…'
  const reason = blockedReason(status.value)
  if (reason) return reason
  if (!status.value.database_set) return 'The watch needs DATABASE_URL in .env.'
  if (status.value.watch_week_finished) return `Week ${week.value} is already finished for ${diseaseName(status.value.disease)}.`
  if (status.value.watch_worst_case_usd == null) return 'The watch configuration (config/watch.toml) could not be read.'
  return null
})
const limits = computed(() => status.value?.watch_limits)

async function poll() {
  clearTimeout(timer)
  const wasRunning = status.value?.job?.kind === 'watch' && status.value.job.running
  await refresh(props.disease)
  const running = status.value?.job?.kind === 'watch' && status.value.job.running
  if (wasRunning && !running) emit('changed') // the week's steps are recorded: reload them
  if (running) timer = setTimeout(poll, 5000)
}
async function start() {
  if (busy.value || blocked.value) return
  busy.value = true
  error.value = ''
  try {
    await postJson('/api/launch/watch', { disease: status.value.disease, week: week.value }, 'Could not start the watch.')
    confirming.value = false
    await poll()
  } catch (failure) {
    error.value = failure.message
  } finally {
    busy.value = false
  }
}
onMounted(poll)
watch(() => props.disease, () => {
  confirming.value = false
  poll()
})
watch(() => status.value?.job?.running, (running) => {
  if (running) poll()
})
onBeforeUnmount(() => clearTimeout(timer))
</script>

<template>
  <div v-if="status" class="space-y-3">
    <JobPanel :job="status.job" :kinds="['watch']" @changed="poll(); emit('changed')" />
    <div class="flex flex-wrap items-center gap-3">
      <button type="button" class="rounded-lg bg-[#245240] px-5 py-2.5 font-semibold text-white hover:bg-[#1b3f31] disabled:opacity-60" :disabled="Boolean(blocked)" @click="confirming = true">
        Run week {{ week }} for {{ diseaseName(status.disease) }}…
      </button>
      <span v-if="blocked" class="text-sm text-emerald-950/70 dark:text-emerald-100/70">{{ blocked }}</span>
      <span v-else class="text-sm text-emerald-950/70 dark:text-emerald-100/70">Runs or resumes this week; may spend up to {{ formatCost(status.watch_worst_case_usd) }}.</span>
    </div>
    <ConfirmDialog :open="confirming" :title="`Run the ${diseaseName(status.disease)} watch for ${week}?`" :confirm-label="`Run the week (spends up to ${formatCost(status.watch_worst_case_usd)})`" :busy="busy" :error="error" @close="confirming = false" @confirm="start">
      <p>The same steps as <code class="font-mono">python -m gene_research watch run --disease {{ status.disease }}</code>:</p>
      <ul class="mt-2 list-disc space-y-1 pl-5">
        <li>Polls the sources configured for {{ diseaseName(status.disease) }} and saves new records to the main knowledge-base database.</li>
        <li>Refreshes the tracked ClinicalTrials.gov records and stores their typed changes.</li>
        <li v-if="limits">Extracts up to {{ limits.extraction_max_records }} new publications and preprints, within {{ formatCost(limits.extraction_max_cost_usd) }}.</li>
        <li v-if="limits">Escalates rule matches to at most {{ limits.escalation_max_runs }} research runs, within {{ formatCost(limits.escalation_max_cost_usd) }} (hard stop {{ Math.round((status.overrun - 1) * 100) }} % above).</li>
        <li>Writes the digest and advances the watermarks of the sources that succeeded.</li>
      </ul>
      <p class="mt-3">At most <strong>{{ formatCost(status.watch_worst_case_usd) }}</strong> in total. Today {{ formatCost(status.spent_today_usd) ?? 'unknown' }} of the {{ formatCost(status.daily_cost_usd) }} daily ceiling is spent.</p>
      <p class="mt-2">Queries go to the literature sources and registries; extraction and escalation send source text to OpenRouter.</p>
    </ConfirmDialog>
  </div>
</template>
