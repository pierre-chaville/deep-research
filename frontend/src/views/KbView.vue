<script setup>
import { computed, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { getJson } from '../api.js'
import AsyncState from '../components/ui/AsyncState.vue'
import DiseaseSelect from '../components/disease/DiseaseSelect.vue'
import { diseaseQuery, queryDisease, useDiseases } from '../components/disease/useDiseases.js'
import KbFilters from '../components/kb/KbFilters.vue'
import KbHitCard from '../components/kb/KbHitCard.vue'
import KbScope from '../components/kb/KbScope.vue'
import { dimensionLabels, vocabularyLabel } from '../labels.js'

const DIMENSIONS = Object.keys(dimensionLabels)
const route = useRoute()
const router = useRouter()

// The form mirrors the URL, so a search can be bookmarked or shared.
const { diseaseName } = useDiseases()
const disease = ref('') // '' searches all diseases
const text = ref('')
const semantic = ref(true)
const filters = ref({})
const result = ref(null)
const loading = ref(false)
const error = ref('')

const activeFilters = computed(() => Object.fromEntries(Object.entries(filters.value).filter(([, value]) => value)))
const canSearch = computed(() => text.value.trim().length >= 2 || Object.keys(activeFilters.value).length > 0)
const searchedLabel = computed(() => {
  if (!result.value) return ''
  const parts = Object.entries(result.value.searched).map(([name, value]) =>
    name === 'text' ? `text “${value}”` : name === 'disease' ? `studies collected for ${diseaseName(value)}` : `${dimensionLabels[name]}: ${vocabularyLabel(name, value)}`)
  return parts.join(', ')
})

function readQuery(query) {
  disease.value = queryDisease(query)
  text.value = typeof query.q === 'string' ? query.q : ''
  semantic.value = query.semantic !== '0'
  filters.value = Object.fromEntries(DIMENSIONS.filter((name) => typeof query[name] === 'string').map((name) => [name, query[name]]))
}

function submit() {
  if (!canSearch.value || loading.value) return
  const query = { ...activeFilters.value, ...diseaseQuery(disease.value) }
  if (text.value.trim()) query.q = text.value.trim()
  if (!semantic.value) query.semantic = '0'
  router.push({ query })
}

async function search() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  result.value = null
  try {
    const params = new URLSearchParams({ ...activeFilters.value, ...diseaseQuery(disease.value), semantic: String(semantic.value) })
    if (text.value.trim()) params.set('q', text.value.trim())
    result.value = await getJson('/api/kb/search?' + params, 'The knowledge-base search failed.')
  } catch (failure) {
    error.value = failure.message
  } finally {
    loading.value = false
  }
}

watch(() => route.query, (query) => {
  readQuery(query)
  if (canSearch.value) search()
  else result.value = null
}, { immediate: true })
</script>

<template>
  <main class="mx-auto max-w-6xl px-6 py-12">
    <h1 class="font-serif text-5xl tracking-tight">Knowledge base</h1>
    <p class="mt-4 max-w-3xl text-lg text-emerald-950/75 dark:text-emerald-100/80">
      Search the studies saved so far and their extracted evidence. Unlike the literature search, this does not query PubMed or the registries: it covers stored records only.
      <RouterLink :to="{ path: '/kb/compare', query: diseaseQuery(disease) }" class="underline underline-offset-4">Compare studies in a matrix</RouterLink>.
    </p>

    <form class="mt-8 rounded-2xl border border-emerald-950/15 bg-white p-5 sm:p-7 dark:border-emerald-100/20 dark:bg-[#182720]" @submit.prevent="submit">
      <DiseaseSelect id="kb-disease" v-model="disease" allow-all />
      <label for="kb-text" class="mt-5 block font-semibold">Search text</label>
      <input id="kb-text" v-model="text" type="search" maxlength="400" placeholder="eye-gaze communication in adults"
        class="mt-2 w-full rounded-lg border border-emerald-950/30 px-4 py-3 dark:border-emerald-100/35 dark:bg-[#101a16]">
      <label class="mt-3 flex items-start gap-2 text-sm">
        <input v-model="semantic" type="checkbox" class="mt-1">
        <span>Also match by meaning. This sends the search text to OpenRouter to compute an embedding; text matching stays local.</span>
      </label>
      <div class="mt-6"><KbFilters v-model="filters" id-prefix="kb-search" /></div>
      <div class="mt-6 flex flex-wrap items-center justify-between gap-3">
        <p class="text-sm text-emerald-950/70 dark:text-emerald-100/70">Give search text, at least one filter, or both.</p>
        <button type="submit" :disabled="loading || !canSearch"
          class="rounded-lg bg-[#245240] px-5 py-3 font-semibold text-white hover:bg-[#193d2f] disabled:opacity-60 dark:bg-emerald-300 dark:text-emerald-950 dark:hover:bg-emerald-200">
          {{ loading ? 'Searching…' : 'Search the knowledge base' }}
        </button>
      </div>
    </form>

    <section v-if="loading || error || result" class="mt-10" aria-labelledby="kb-results">
      <AsyncState :loading="loading" :error="error" loading-text="Searching stored studies…">
        <template v-if="result">
          <h2 id="kb-results" class="font-serif text-3xl" aria-live="polite">{{ result.hits.length }} stored studies</h2>
          <p class="mt-2 text-sm">Searched: {{ searchedLabel }}. Matching: text<template v-if="result.semantic === 'used'"> and meaning</template>.</p>
          <p v-if="result.semantic_note" role="status" class="mt-2 text-sm text-amber-900 dark:text-amber-200">{{ result.semantic_note }}</p>
          <p v-if="!result.hits.length" role="status" class="mt-4 rounded-lg bg-emerald-950/5 p-4 dark:bg-emerald-100/10">
            No stored study matched. Only records saved to the knowledge base are searched, so this is not evidence that no such study exists. Try the literature search to query the sources.
          </p>
          <ul class="mt-5 space-y-3"><KbHitCard v-for="hit in result.hits" :key="hit.study_id" :hit="hit" /></ul>
        </template>
      </AsyncState>
    </section>

    <div class="mt-10"><KbScope :disease="disease" /></div>
  </main>
</template>
