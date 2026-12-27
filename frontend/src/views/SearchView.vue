<script setup>
import { computed, ref, watch } from 'vue'
import { Disclosure, DisclosureButton, DisclosurePanel } from '@headlessui/vue'
import { getJson } from '../api.js'
import DiseaseSelect from '../components/disease/DiseaseSelect.vue'
import { useDiseases } from '../components/disease/useDiseases.js'
import StudyExtraction from '../components/StudyExtraction.vue'

const { defaultDisease, diseaseName } = useDiseases()
const disease = ref('')
watch(defaultDisease, (value) => (disease.value ||= value), { immediate: true })
const example = computed(() => `${diseaseName(disease.value)} AND (communication OR eye gaze) AND adult`)
const query = ref('')
const source = ref('all')
const results = ref(null)
const error = ref('')
const loading = ref(false)
const extractionUrls = computed(() => new Set(results.value?.extraction_urls ?? []))

async function search() {
  if (loading.value || query.value.trim().length < 2) return
  loading.value = true
  results.value = null
  error.value = ''
  try {
    const params = new URLSearchParams({ q: query.value.trim(), source: source.value })
    if (disease.value) params.set('disease', disease.value)
    results.value = await getJson('/api/literature?' + params, 'Search failed.')
  } catch (failure) {
    error.value = failure.message
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <main class="mx-auto max-w-5xl px-6 py-12 sm:py-18">
    <h1 class="font-serif text-5xl tracking-tight sm:text-6xl">Literature search</h1>
    <p class="mt-4 max-w-xl text-lg text-emerald-950/75 dark:text-emerald-100/80">Find publications and trial records about a genetic disease, then open the original sources.</p>

    <form class="mt-9 rounded-2xl border border-emerald-950/15 bg-white p-5 sm:p-7 dark:border-emerald-100/20 dark:bg-[#182720]" @submit.prevent="search">
      <DiseaseSelect id="search-disease" v-model="disease" />
      <p class="mt-1 text-sm text-emerald-950/70 dark:text-emerald-100/70">The records found are saved to the knowledge base under this disease. It is not added to your search terms: name it there.</p>
      <label for="query" class="mt-5 block font-semibold">Search terms</label>
      <input id="query" v-model="query" required minlength="2" maxlength="400"
        class="mt-2 w-full rounded-lg border border-emerald-950/30 px-4 py-3 dark:border-emerald-100/35 dark:bg-[#101a16]"
        :placeholder="disease && `${diseaseName(disease)} and adult communication`">
      <button v-if="disease" type="button" class="mt-3 text-left text-sm text-emerald-800 underline underline-offset-4 dark:text-emerald-300" @click="query = example">
        Use the adult communication example
      </button>
      <div class="mt-6 flex flex-wrap items-end justify-between gap-4">
        <div>
          <label for="source" class="block text-sm font-semibold">Source</label>
          <select id="source" v-model="source" class="mt-2 rounded-lg border border-emerald-950/30 bg-white px-3 py-2 dark:border-emerald-100/35 dark:bg-[#101a16]">
            <option value="all">All sources</option>
            <option value="pubmed">PubMed</option>
            <option value="europe-pmc">Europe PMC</option>
            <option value="trials">ClinicalTrials.gov</option>
          </select>
        </div>
        <button type="submit" :disabled="loading"
          class="rounded-lg bg-[#245240] px-5 py-3 font-semibold text-white hover:bg-[#193d2f] disabled:opacity-60 dark:bg-emerald-300 dark:text-emerald-950 dark:hover:bg-emerald-200">
          {{ loading ? 'Searching…' : 'Search literature' }}
        </button>
      </div>
    </form>

    <p v-if="loading" role="status" class="mt-8">Searching selected sources…</p>
    <p v-if="error" role="alert" class="mt-8 rounded-lg bg-red-50 p-4 text-red-900 dark:bg-red-950 dark:text-red-200">{{ error }}</p>
    <section v-if="results" class="mt-10" aria-labelledby="results-heading">
      <h2 id="results-heading" class="font-serif text-3xl" aria-live="polite">{{ results.studies.length }} records returned</h2>
      <p v-if="results.unavailable_sources.length" role="status" class="mt-3 text-amber-900 dark:text-amber-200">
        Unavailable sources: {{ results.unavailable_sources.join(', ') }}.
      </p>
      <p v-if="results.extraction_availability_error" role="status" class="mt-3 text-amber-900 dark:text-amber-200">
        {{ results.extraction_availability_error }}
      </p>
      <ul class="mt-5 space-y-3">
        <li v-for="study in results.studies" :key="study.url" class="rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]">
          <p class="text-sm text-emerald-950/75 dark:text-emerald-100/80">
            {{ study.source }}<span v-if="study.pmid"> · PMID {{ study.pmid }}</span><span v-if="study.trial_id"> · {{ study.trial_id }}</span>
          </p>
          <h3 class="mt-1 text-lg font-semibold">
            <a :href="study.url" class="underline decoration-emerald-900/35 underline-offset-4 hover:decoration-current dark:decoration-emerald-200/50">{{ study.title }}</a>
          </h3>
          <Disclosure v-if="study.abstract">
            <DisclosureButton class="mt-3 text-sm font-semibold text-emerald-800 dark:text-emerald-300">Show or hide summary</DisclosureButton>
            <DisclosurePanel class="mt-2 whitespace-pre-line text-sm leading-6">{{ study.abstract }}</DisclosurePanel>
          </Disclosure>
          <StudyExtraction v-if="extractionUrls.has(study.url)" :study-url="study.url" />
        </li>
      </ul>
    </section>
  </main>
</template>
