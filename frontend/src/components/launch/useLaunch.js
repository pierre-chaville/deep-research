// Launch status shared by the pages that start, resume or stop jobs: whether launching is on,
// the spending ceilings, today's spend and the job this API started last.
import { ref } from 'vue'
import { getJson } from '../../api.js'

const status = ref(null)
const error = ref('')
let pending = null

export function useLaunch() {
  async function refresh() {
    pending ??= getJson('/api/launch', 'Could not load the launch settings.')
      .then((data) => {
        status.value = data
        error.value = ''
      })
      .catch((failure) => {
        error.value = failure.message
      })
      .finally(() => {
        pending = null
      })
    return pending
  }
  return { status, error, refresh }
}

// Why a job cannot start now, or null.
export function blockedReason(status) {
  if (!status) return 'Loading the launch settings…'
  if (!status.enabled) return 'Starting jobs from the browser is off. Set GENE_RESEARCH_WEB_LAUNCH=1 in .env and restart the API.'
  if (status.job?.running) return `The ${status.job.kind} job ${status.job.key} is still running.`
  if (status.spent_today_error) return status.spent_today_error
  return null
}
