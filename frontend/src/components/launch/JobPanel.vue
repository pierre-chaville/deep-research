<script setup>
// The job this API started last: what it is, whether it still runs, its log, and Stop.
import { computed, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { postJson } from '../../api.js'
import Badge from '../ui/Badge.vue'
import ConfirmDialog from './ConfirmDialog.vue'
import { useDiseases } from '../disease/useDiseases.js'
import { formatCost, formatDate } from '../../labels.js'

const props = defineProps({
  job: { type: Object, default: null },
  kinds: { type: Array, default: () => ['research', 'resume', 'watch'] }, // which jobs to show
})
const emit = defineEmits(['changed'])
const confirming = ref(false)
const busy = ref(false)
const error = ref('')
const shown = computed(() => (props.job && props.kinds.includes(props.job.kind) ? props.job : null))
const link = computed(() => (shown.value?.kind === 'watch' ? { path: `/watch/${shown.value.key}`, query: { disease: shown.value.disease } } : `/runs/${shown.value?.key}`))
const { diseaseName } = useDiseases()
const kindLabel = { research: 'Research run', resume: 'Resumed research run', watch: 'Watch week' }

async function stop() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await postJson('/api/launch/stop', {}, 'Could not stop the job.')
    confirming.value = false
    emit('changed')
  } catch (failure) {
    error.value = failure.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section v-if="shown" class="rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]" aria-labelledby="job-heading">
    <div class="flex flex-wrap items-center gap-2">
      <h2 id="job-heading" class="font-semibold">Started from the browser: {{ kindLabel[shown.kind] ?? shown.kind }}</h2>
      <RouterLink :to="link" class="font-mono text-sm underline underline-offset-4">{{ shown.key }}</RouterLink>
      <Badge :tone="shown.running ? 'neutral' : shown.exit_code === 0 ? 'good' : 'bad'" role="status">
        {{ shown.running ? 'Running' : shown.exit_code === 0 ? 'Process ended normally' : `Process ended (exit code ${shown.exit_code})` }}
      </Badge>
      <button v-if="shown.running" type="button" class="ml-auto rounded-lg border border-red-700/40 px-3 py-1.5 text-sm font-semibold text-red-900 dark:border-red-300/40 dark:text-red-200" @click="confirming = true">Stop</button>
    </div>
    <p class="mt-1 text-sm text-emerald-950/70 dark:text-emerald-100/70">{{ diseaseName(shown.disease) }} · started {{ formatDate(shown.started_at) }} · may spend up to {{ formatCost(shown.max_cost_usd) }}</p>
    <details v-if="shown.log_tail?.length" class="mt-3 text-sm">
      <summary class="cursor-pointer font-semibold">Process log (last lines)</summary>
      <pre class="mt-2 max-h-64 overflow-auto rounded-lg bg-emerald-950/5 p-3 font-mono text-xs leading-5 whitespace-pre-wrap dark:bg-emerald-100/10">{{ shown.log_tail.join('\n') }}</pre>
    </details>
    <ConfirmDialog :open="confirming" title="Stop this job?" confirm-label="Stop the job" danger :busy="busy" :error="error" @close="confirming = false" @confirm="stop">
      <p>The process is ended at once. What it has written stays; a research run is left unfinished and can be resumed, and a watch week resumes at its first unfinished step when run again.</p>
      <p class="mt-2">Spending already made is not refunded.</p>
    </ConfirmDialog>
  </section>
</template>
