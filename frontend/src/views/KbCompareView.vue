<script setup>
import { computed, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { getJson } from '../api.js'
import AsyncState from '../components/ui/AsyncState.vue'
import EvidenceBadges from '../components/ui/EvidenceBadges.vue'
import DiseaseSelect from '../components/disease/DiseaseSelect.vue'
import { diseaseQuery, queryDisease } from '../components/disease/useDiseases.js'
import KbFilters from '../components/kb/KbFilters.vue'
import { basisLabels, dimensionLabels, humanize, vocabularyLabel } from '../labels.js'

const DIMENSIONS = Object.keys(dimensionLabels)
const UNCLASSIFIED = '(not classified)'
const route = useRoute()
const router = useRouter()

const disease = ref('') // '' compares all diseases
const rows = ref('modality')
const cols = ref('endpoint_domain')
const filters = ref({})
const matrix = ref(null)
const loading = ref(false)
const error = ref('')
const selected = ref(null) // {row, col}

const activeFilters = computed(() => Object.fromEntries(Object.entries(filters.value).filter(([, value]) => value)))
const params = computed(() => new URLSearchParams({ rows: rows.value, cols: cols.value, ...activeFilters.value, ...diseaseQuery(disease.value) }))
const csvHref = computed(() => '/api/kb/compare.csv?' + params.value)
const cells = computed(() => Object.fromEntries((matrix.value?.cells ?? []).map((cell) => [`${cell.row}\u0000${cell.col}`, cell])))
const cellAt = (row, col) => cells.value[`${row}\u0000${col}`]
const valueLabel = (dimension, value) => (value === UNCLASSIFIED ? 'Not classified' : vocabularyLabel(dimension, value))
const basisLabel = (basis) => (basis === UNCLASSIFIED ? 'basis not classified' : (basisLabels[basis] ?? humanize(basis)).toLowerCase())
const studyCount = (cell) => new Set(Object.values(cell.by_basis).flat()).size
const selectedStudies = computed(() => {
  if (!selected.value) return []
  const cell = cellAt(selected.value.row, selected.value.col)
  if (!cell) return []
  return [...new Set(Object.values(cell.by_basis).flat())].map((id) => ({ id, ...matrix.value.titles[String(id)] }))
})

function readQuery(query) {
  disease.value = queryDisease(query)
  rows.value = DIMENSIONS.includes(query.rows) ? query.rows : 'modality'
  cols.value = DIMENSIONS.includes(query.cols) ? query.cols : 'endpoint_domain'
  filters.value = Object.fromEntries(DIMENSIONS.filter((name) => typeof query[name] === 'string').map((name) => [name, query[name]]))
}

function submit() {
  if (rows.value === cols.value || loading.value) return
  router.push({ query: Object.fromEntries(params.value) })
}

async function load() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  selected.value = null
  try {
    matrix.value = await getJson('/api/kb/compare?' + params.value, 'Could not build the comparison.')
  } catch (failure) {
    error.value = failure.message
    matrix.value = null
  } finally {
    loading.value = false
  }
}

watch(() => route.query, (query) => {
  readQuery(query)
  if (rows.value !== cols.value) load()
}, { immediate: true })
</script>

<template>
  <main class="mx-auto max-w-6xl px-6 py-12">
    <p class="text-sm"><RouterLink :to="{ path: '/kb', query: diseaseQuery(disease) }" class="underline underline-offset-4">Knowledge base</RouterLink></p>
    <h1 class="mt-3 font-serif text-5xl tracking-tight">Compare studies</h1>
    <p class="mt-4 max-w-3xl text-lg text-emerald-950/75 dark:text-emerald-100/80">
      Cross two labels of the current extractions. Each cell counts studies by evidence basis; select a cell to list its studies. A study can appear in several cells.
    </p>

    <form class="mt-8 rounded-2xl border border-emerald-950/15 bg-white p-5 sm:p-7 dark:border-emerald-100/20 dark:bg-[#182720]" @submit.prevent="submit">
      <div class="flex flex-wrap items-end gap-4">
        <DiseaseSelect id="cmp-disease" v-model="disease" allow-all />
        <div>
          <label for="cmp-rows" class="block font-semibold">Rows</label>
          <select id="cmp-rows" v-model="rows" class="mt-1 rounded-lg border border-emerald-950/30 bg-white px-3 py-2 dark:border-emerald-100/35 dark:bg-[#101a16]">
            <option v-for="name in DIMENSIONS" :key="name" :value="name">{{ dimensionLabels[name] }}</option>
          </select>
        </div>
        <div>
          <label for="cmp-cols" class="block font-semibold">Columns</label>
          <select id="cmp-cols" v-model="cols" class="mt-1 rounded-lg border border-emerald-950/30 bg-white px-3 py-2 dark:border-emerald-100/35 dark:bg-[#101a16]">
            <option v-for="name in DIMENSIONS" :key="name" :value="name">{{ dimensionLabels[name] }}</option>
          </select>
        </div>
        <p v-if="rows === cols" role="alert" class="text-sm text-red-900 dark:text-red-200">Choose two different labels.</p>
      </div>
      <div class="mt-6"><KbFilters v-model="filters" id-prefix="kb-compare" /></div>
      <div class="mt-6 flex justify-end">
        <button type="submit" :disabled="loading || rows === cols"
          class="rounded-lg bg-[#245240] px-5 py-3 font-semibold text-white hover:bg-[#193d2f] disabled:opacity-60 dark:bg-emerald-300 dark:text-emerald-950 dark:hover:bg-emerald-200">
          {{ loading ? 'Building…' : 'Build the matrix' }}
        </button>
      </div>
    </form>

    <section class="mt-10" aria-labelledby="matrix-heading">
      <AsyncState :loading="loading" :error="error" :empty="!!matrix && !matrix.cells.length" loading-text="Building the matrix…"
        empty-text="No extracted study has both labels with these filters. Only studies with an accepted extraction are counted; this is not evidence that no study exists.">
        <template v-if="matrix">
          <div class="flex flex-wrap items-baseline justify-between gap-3">
            <h2 id="matrix-heading" class="font-serif text-3xl">{{ dimensionLabels[matrix.rows] }} by {{ dimensionLabels[matrix.cols].toLowerCase() }}</h2>
            <a :href="csvHref" class="text-sm font-semibold underline underline-offset-4">Download CSV</a>
          </div>
          <p class="mt-2 text-sm">{{ matrix.studies }} studies with an accepted extraction. An empty cell means nothing was extracted there, not that no study exists.</p>
          <div class="mt-4 overflow-x-auto rounded-xl border border-emerald-950/15 bg-white dark:border-emerald-100/20 dark:bg-[#182720]">
            <table class="w-full text-sm">
              <caption class="sr-only">Studies by {{ dimensionLabels[matrix.rows] }} and {{ dimensionLabels[matrix.cols] }}, counted by evidence basis</caption>
              <thead class="border-b border-emerald-950/15 dark:border-emerald-100/20">
                <tr>
                  <th scope="col" class="px-3 py-2 text-left">{{ dimensionLabels[matrix.rows] }} \ {{ dimensionLabels[matrix.cols] }}</th>
                  <th v-for="col in matrix.col_values" :key="col" scope="col" class="px-3 py-2 text-left">{{ valueLabel(matrix.cols, col) }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in matrix.row_values" :key="row" class="border-b border-emerald-950/10 last:border-0 dark:border-emerald-100/10">
                  <th scope="row" class="px-3 py-2 text-left align-top">{{ valueLabel(matrix.rows, row) }}</th>
                  <td v-for="col in matrix.col_values" :key="col" class="px-2 py-1 align-top">
                    <button v-if="cellAt(row, col)" type="button"
                      class="w-full rounded-lg px-2 py-1 text-left hover:bg-emerald-950/5 dark:hover:bg-emerald-100/10"
                      :class="selected?.row === row && selected?.col === col ? 'bg-emerald-950/10 ring-2 ring-[#245240] dark:bg-emerald-100/15 dark:ring-emerald-300' : ''"
                      :aria-pressed="selected?.row === row && selected?.col === col"
                      @click="selected = { row, col }">
                      <span class="block font-semibold">{{ studyCount(cellAt(row, col)) }} {{ studyCount(cellAt(row, col)) === 1 ? 'study' : 'studies' }}</span>
                      <span class="block text-xs">{{ Object.entries(cellAt(row, col).by_basis).map(([basis, ids]) => `${ids.length} ${basisLabel(basis)}`).join(' · ') }}</span>
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <div v-if="selected" class="mt-6" aria-live="polite">
            <h3 class="font-serif text-2xl">{{ valueLabel(matrix.rows, selected.row) }} × {{ valueLabel(matrix.cols, selected.col) }}</h3>
            <ul class="mt-3 space-y-2">
              <li v-for="study in selectedStudies" :key="study.id" class="rounded-lg border border-emerald-950/15 bg-white p-4 dark:border-emerald-100/20 dark:bg-[#182720]">
                <RouterLink :to="`/kb/studies/${study.id}`" class="font-semibold underline decoration-emerald-900/35 underline-offset-4 hover:decoration-current">{{ study.title ?? 'Title not stored' }}</RouterLink>
                <p class="mt-1 flex flex-wrap items-center gap-2 text-sm">
                  <span v-for="(value, scheme) in study.identifiers" :key="scheme" class="font-mono">{{ scheme === 'trial_id' ? value : `${scheme.toUpperCase()}:${value}` }}</span>
                  <EvidenceBadges :publication-status="study.labels?.publication_status" :evidence-basis="study.labels?.evidence_basis" :study-design="study.labels?.study_design" />
                </p>
              </li>
            </ul>
          </div>
        </template>
      </AsyncState>
    </section>
  </main>
</template>
