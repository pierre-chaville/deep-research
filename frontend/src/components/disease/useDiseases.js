// The disease profiles (config/diseases/), fetched once per page load.
import { ref } from 'vue'
import { getJson } from '../../api.js'

let pending = null
const diseases = ref([]) // {id, name, genes, related_disorders}
const defaultDisease = ref('')
const error = ref('')

export function useDiseases() {
  pending ??= getJson('/api/diseases', 'Could not load the diseases.')
    .then((data) => {
      diseases.value = data.diseases
      defaultDisease.value = data.default
      error.value = ''
    })
    .catch((failure) => {
      error.value = failure.message
      pending = null // allow a retry on the next use
    })
  // The ID stands in for a disease whose profile was removed or has not loaded yet.
  const diseaseName = (id) => diseases.value.find((item) => item.id === id)?.name ?? id
  return { diseases, defaultDisease, diseaseName, error }
}

// `?disease=` of a page URL; '' when absent.
export const queryDisease = (query) => (typeof query.disease === 'string' ? query.disease : '')

// Router query that keeps the disease on links between pages about the same one.
export const diseaseQuery = (id) => (id ? { disease: id } : {})
