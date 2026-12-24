<script setup>
// On a run's page: the job running it (with Stop), Resume for an unfinished run, and the
// process log of a run started from the browser.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { getJson, postJson } from '../../api.js'
import ConfirmDialog from './ConfirmDialog.vue'
import JobPanel from './JobPanel.vue'
import { blockedReason, useLaunch } from './useLaunch.js'
import { formatCost } from '../../labels.js'

const props = defineProps({ detail: { type: Object, required: true } })
const emit = defineEmits(['changed'])
const { status, refresh } = useLaunch()
const log = ref(null)
const confirming = ref(false)
const busy = ref(false)
const error = ref('')
let timer = null

const runId = computed(() => props.detail.summary.run_id)
const ownJob = computed(() => (status.value?.job && status.value.job.key === runId.value ? status.value.job : null))
const canResume = computed(() => props.detail.summary.status === 'unfinished')
const worstCase = computed(() => {
  const limit = props.detail.run.limits?.max_cost_usd
  if (limit == null || !status.value) return null
  return Math.max(limit * status.value.overrun - (props.detail.summary.cost_usd ?? 0), 0)
})
const blocked = computed(() => blockedReason(status.value) ?? (status.value && !status.value.openrouter_key_set ? 'Set OPENROUTER_API_KEY in .env to run the research agent.' : null))

async function loadLog() {
  try {
    log.value = (await getJson(`/api/runs/${encodeURIComponent(runId.value)}/log`, 'Could not read the process log.')).lines
  } catch {
    log.value = null // the log is an aid; the run's own files remain the record
  }
}
async function poll() {
  clearTimeout(timer)
  await Promise.all([refresh(), loadLog()])
  if (ownJob.value?.running || props.detail.summary.status === 'active') timer = setTimeout(poll, 5000)
}
async function resume() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await postJson(`/api/launch/research/${encodeURIComponent(runId.value)}/resume`, {}, 'Could not resume the run.')
    confirming.value = false
    emit('changed')
    poll()
  } catch (failure) {
    error.value = failure.message
  } finally {
    busy.value = false
  }
}
onMounted(poll)
watch(() => props.detail.summary.status, (now, before) => {
  if (now !== before) poll()
})
onBeforeUnmount(() => clearTimeout(timer))
</script>

<template>
  <div class="mt-4 space-y-3">
    <JobPanel v-if="ownJob" :job="ownJob" @changed="poll(); emit('changed')" />
    <details v-else-if="log?.length" class="rounded-xl border border-emerald-950/15 bg-white p-4 text-sm dark:border-emerald-100/20 dark:bg-[#182720]">
      <summary class="cursor-pointer font-semibold">Process log of the browser-started run (last lines)</summary>
      <pre class="mt-2 max-h-64 overflow-auto rounded-lg bg-emerald-950/5 p-3 font-mono text-xs leading-5 whitespace-pre-wrap dark:bg-emerald-100/10">{{ log.join('\n') }}</pre>
    </details>
    <div v-if="canResume && !ownJob?.running" class="flex flex-wrap items-center gap-3 rounded-xl border border-amber-700/30 bg-amber-50 p-4 text-sm dark:border-amber-300/30 dark:bg-amber-950/40">
      <p class="grow">This run stopped before finishing (no stop reason, no recent writes). Resuming continues from its files.</p>
      <button type="button" class="rounded-lg bg-[#245240] px-4 py-2 font-semibold text-white disabled:opacity-60" :disabled="Boolean(blocked)" :title="blocked ?? undefined" @click="confirming = true">Resume…</button>
      <p v-if="blocked" class="w-full text-amber-950 dark:text-amber-100">{{ blocked }}</p>
    </div>
    <ConfirmDialog :open="confirming" title="Resume this research run?" :confirm-label="`Resume (spends up to ${formatCost(worstCase) ?? 'its remaining budget'})`" :busy="busy" :error="error" @close="confirming = false" @confirm="resume">
      <p>The agent continues from the run's plan, ledger and checks with its original limits.</p>
      <p class="mt-2">Spent so far {{ formatCost(detail.summary.cost_usd) ?? 'not recorded' }}; it may spend up to {{ formatCost(worstCase) ?? 'the rest of its budget' }} more before its hard stop. The question and what it reads are sent to OpenRouter and the literature sources, as when it started.</p>
    </ConfirmDialog>
  </div>
</template>
