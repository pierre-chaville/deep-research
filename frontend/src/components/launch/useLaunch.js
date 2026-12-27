// Launch status shared by the pages that start, resume or stop jobs: whether launching is on,
// the spending ceilings, today's spend and the job this API started last. The watch fields are
// about `status.disease`: the one asked for, or the default.
import { ref } from 'vue'
import { getJson } from '../../api.js'

const status = ref(null)
const error = ref('')
let latest = null // the last request: an older one that answers later is ignored

export function useLaunch() {
  function refresh(disease = '') {
    if (latest?.disease === disease) return latest.promise
    const request = { disease }
    latest = request
    const query = disease ? `?disease=${encodeURIComponent(disease)}` : ''
    request.promise = getJson(`/api/launch${query}`, 'Could not load the launch settings.')
      .then((data) => {
        if (latest !== request) return
        status.value = data
        error.value = ''
      })
      .catch((failure) => {
        if (latest === request) error.value = failure.message
      })
      .finally(() => {
        if (latest === request) latest = null
      })
    return request.promise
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
