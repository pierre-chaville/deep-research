<script setup>
import { computed, ref } from 'vue'
import { Disclosure, DisclosureButton, DisclosurePanel } from '@headlessui/vue'
import ExtractionFields from './ExtractionFields.vue'

const props = defineProps({ studyUrl: { type: String, required: true } })
const extraction = ref(null)
const loaded = ref(false)
const loading = ref(false)
const error = ref('')

const studyLabels = {
  study_type: 'Study type', phase: 'Trial phase', intervention: 'Intervention', regimen: 'Regimen',
  mechanism: 'Mechanism', limitations: 'Limitations', adult_relevance: 'Adult relevance',
}
const populationLabels = {
  age_range: 'Age range', sex: 'Sex', mutation: 'Mutation profile',
  sample_size: 'Sample size', model_strain: 'Model strain',
}
const findingLabels = {
  result: 'Result', effect_size: 'Effect size', significance: 'Significance',
  uncertainty: 'Uncertainty', table_locator: 'Table or registry location',
}

const sections = computed(() => {
  const { study, field_evidence: evidence } = extraction.value
  return [
    {
      title: 'Study details',
      fields: Object.entries(studyLabels).map(([field, label]) => ({
        label, value: study[field], reference: evidence[field],
      })),
    },
    {
      title: 'Population',
      fields: Object.entries(populationLabels).map(([field, label]) => ({
        label, value: study.population?.[field], reference: evidence['population.' + field],
      })),
    },
  ]
})

function findingFields(finding) {
  return Object.entries(findingLabels).map(([field, label]) => ({ label, value: finding[field] }))
}

async function loadExtraction() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  try {
    const params = new URLSearchParams({ study_url: props.studyUrl })
    const response = await fetch('/api/literature/extraction?' + params)
    const data = await response.json()
    if (!response.ok) {
      throw new Error(typeof data.detail === 'string' ? data.detail : 'Could not load extraction.')
    }
    extraction.value = data
    loaded.value = true
  } catch (failure) {
    error.value = failure instanceof SyntaxError ? 'Could not load extraction.' : failure.message
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <Disclosure v-slot="{ open }">
    <DisclosureButton
      class="mt-3 block text-sm font-semibold text-emerald-800 dark:text-emerald-300"
      @click="!open && loadExtraction()">
      {{ open ? 'Hide AI extraction' : 'View AI extraction' }}
    </DisclosureButton>
    <DisclosurePanel class="mt-3 rounded-lg bg-emerald-50 p-4 text-sm dark:bg-emerald-950/40">
      <p v-if="loading" role="status">Loading saved extraction…</p>
      <p v-else-if="error" role="alert" class="text-red-800 dark:text-red-200">{{ error }}</p>
      <p v-else-if="loaded && !extraction" role="status">No saved extraction for this study.</p>
      <template v-else-if="extraction">
        <p class="break-words text-emerald-950/75 dark:text-emerald-100/80">
          Extracted by {{ extraction.model }} on
          <time :datetime="extraction.extracted_at">{{ new Date(extraction.extracted_at).toLocaleDateString() }}</time>
          from
          <a :href="extraction.study.url" class="underline underline-offset-2">{{ extraction.study.source }}</a>
          <span v-if="extraction.study.pmid"> · PMID {{ extraction.study.pmid }}</span>
          <span v-if="extraction.study.doi"> · DOI {{ extraction.study.doi }}</span>
          <span v-if="extraction.study.trial_id"> · {{ extraction.study.trial_id }}</span>
          · Snapshot {{ extraction.snapshot_id }}
        </p>

        <div v-for="section in sections" :key="section.title" class="mt-4">
          <h4 class="font-semibold">{{ section.title }}</h4>
          <ExtractionFields :fields="section.fields" />
        </div>

        <h4 class="mt-5 font-semibold">Findings</h4>
        <p v-if="!extraction.study.findings.length" class="mt-2">No findings were extracted.</p>
        <ul v-else class="mt-3 space-y-3">
          <li v-for="(finding, index) in extraction.study.findings" :key="index"
            class="rounded-lg border border-emerald-950/15 bg-white p-3 dark:border-emerald-100/20 dark:bg-[#182720]">
            <h5 class="break-words font-semibold">{{ finding.endpoint }}</h5>
            <ExtractionFields :fields="findingFields(finding)" />
            <h6 class="mt-3 font-medium">Source excerpts</h6>
            <figure v-for="(evidence, evidenceIndex) in finding.evidence" :key="evidenceIndex"
              class="mt-2 border-l-2 border-emerald-800/35 pl-3 dark:border-emerald-300/50">
              <blockquote class="whitespace-pre-line break-words">{{ evidence.quote }}</blockquote>
              <figcaption class="mt-1 break-words text-xs">
                <a :href="evidence.url" class="text-emerald-800 underline underline-offset-2 dark:text-emerald-300">
                  {{ evidence.identifier }} · {{ evidence.locator }}
                </a>
              </figcaption>
            </figure>
          </li>
        </ul>
      </template>
    </DisclosurePanel>
  </Disclosure>
</template>
