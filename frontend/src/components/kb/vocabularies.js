import { ref } from 'vue'
import { getJson } from '../../api.js'

// The closed vocabularies of the extraction schema, fetched once per page load.
let pending = null
const vocabularies = ref(null)
const error = ref('')

export function useVocabularies() {
  if (!pending) {
    pending = getJson('/api/kb/vocabularies', 'Could not load the filter values.')
      .then((data) => { vocabularies.value = data })
      .catch((failure) => {
        error.value = failure.message
        pending = null // allow a retry on the next use
      })
  }
  return { vocabularies, error }
}
