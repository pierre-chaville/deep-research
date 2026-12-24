<script setup>
import { computed, onMounted, ref } from 'vue'
import { Disclosure, DisclosureButton, DisclosurePanel } from '@headlessui/vue'
import ExtractionFields from './ExtractionFields.vue'

const props = defineProps({
  studyUrl: { type: String, required: true },
  open: { type: Boolean, default: false }, // start expanded and loaded (study page)
})
const extraction = ref(null)
const loaded = ref(false)
const loading = ref(false)
const error = ref('')

const studyLabels = {
  study_design: 'Study design', evidence_basis: 'Evidence basis',
  publication_status: 'Publication status', age_group: 'Age group',
  limitations: 'Limitations', adult_relevance: 'Adult relevance',
}
const populationLabels = {
  age_range: 'Age range', sex: 'Sex', mutation: 'Mutation profile',
  sample_size: 'Sample size', model_strain: 'Model strain',
}
const findingLabels = {
  endpoint_domain: 'Endpoint domain', result: 'Result', effect_size: 'Effect size',
  significance: 'Significance', uncertainty: 'Uncertainty',
  table_locator: 'Table or registry location',
}
const sectionNames = {
  abstract: 'abstract', full_text: 'full text', full_text_tables: 'full-text tables',
  registry_summary: 'registry summary', registry_protocol: 'registry protocol',
  registry_results: 'registry results',
}

const humanize = (value) => (typeof value === 'string' ? value.replaceAll('_', ' ') : value)
const vocabulary = new Set(['study_design', 'evidence_basis', 'publication_status', 'age_group', 'endpoint_domain', 'modality'])
const display = (field, value) => (vocabulary.has(field) ? humanize(value) : value)

const result = computed(() => extraction.value?.extraction)
const record = computed(() => extraction.value?.record)
const missingLabel = computed(() => {
  const read = result.value.examined_sections.map((section) => sectionNames[section] ?? section)
  return `Not found in ${read.join(', ')}`
})

function fieldsFor(labels, values, prefix) {
  const evidence = result.value.field_evidence
  return Object.entries(labels).map(([field, label]) => ({
    label, value: display(field, values?.[field]), reference: evidence[prefix + field],
  }))
}

const sections = computed(() => [
  { title: 'Study details', fields: fieldsFor(studyLabels, result.value, '') },
  { title: 'Population', fields: fieldsFor(populationLabels, result.value.population, 'population.') },
])

function interventionFields(item, index) {
  return fieldsFor({ regimen: 'Regimen', modality: 'Modality' }, item, `interventions.${index}.`)
}

function findingFields(finding, index) {
  return fieldsFor(findingLabels, finding, `findings.${index}.`)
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
onMounted(() => {
  if (props.open) loadExtraction()
})
</script>

<template>
  <Disclosure v-slot="{ open }" :default-open="props.open">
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
          <a :href="record.url" class="underline underline-offset-2">{{ record.source }}</a>
          <span v-if="record.pmid"> · PMID {{ record.pmid }}</span>
          <span v-if="record.doi"> · DOI {{ record.doi }}</span>
          <span v-if="record.trial_id"> · {{ record.trial_id }}</span>
          · Snapshot {{ extraction.snapshot_id }} · {{ missingLabel.replace('Not found in', 'Read:') }}
        </p>
        <p v-if="result.rejected.length" class="mt-2 text-amber-900 dark:text-amber-200">
          {{ result.rejected.length }} proposed {{ result.rejected.length === 1 ? 'value was' : 'values were' }}
          dropped because the quote could not be verified.
        </p>

        <div v-for="section in sections" :key="section.title" class="mt-4">
          <h4 class="font-semibold">{{ section.title }}</h4>
          <ExtractionFields :fields="section.fields" :missing-label="missingLabel" />
        </div>

        <h4 class="mt-5 font-semibold">Interventions</h4>
        <p v-if="!result.interventions.length" class="mt-2">{{ missingLabel }}.</p>
        <ul v-else class="mt-2 space-y-2">
          <li v-for="(item, index) in result.interventions" :key="index">
            <p class="break-words font-medium">{{ item.name }}</p>
            <ExtractionFields :fields="interventionFields(item, index)" :missing-label="missingLabel" />
          </li>
        </ul>

        <h4 class="mt-5 font-semibold">Mechanisms</h4>
        <p v-if="!result.mechanisms.length" class="mt-2">{{ missingLabel }}.</p>
        <ul v-else class="mt-2 list-disc space-y-1 pl-5">
          <li v-for="(item, index) in result.mechanisms" :key="index" class="break-words">{{ item.description }}</li>
        </ul>

        <h4 class="mt-5 font-semibold">Findings</h4>
        <p v-if="!result.findings.length" class="mt-2">No findings were extracted.</p>
        <ul v-else class="mt-3 space-y-3">
          <li v-for="(finding, index) in result.findings" :key="index"
            class="rounded-lg border border-emerald-950/15 bg-white p-3 dark:border-emerald-100/20 dark:bg-[#182720]">
            <h5 class="break-words font-semibold">{{ finding.endpoint }}</h5>
            <ExtractionFields :fields="findingFields(finding, index)" :missing-label="missingLabel" />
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
