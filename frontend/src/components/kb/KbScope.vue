<script setup>
// What the knowledge base holds. Counts cover stored records only, never the literature.
import { computed, ref, watch } from 'vue'
import { getJson } from '../../api.js'
import AsyncState from '../ui/AsyncState.vue'
import { useDiseases } from '../disease/useDiseases.js'
import { dimensionLabels, formatDate, vocabularyLabel } from '../../labels.js'

const props = defineProps({ disease: { type: String, default: '' } }) // '' covers all diseases
const { diseaseName } = useDiseases()
const stats = ref(null)
const loading = ref(false)
const error = ref('')

async function load() {
  const wanted = props.disease // an answer for a disease no longer selected is dropped
  loading.value = true
  error.value = ''
  try {
    const query = wanted ? `?disease=${encodeURIComponent(wanted)}` : ''
    const data = await getJson(`/api/kb/stats${query}`, 'Could not load the knowledge-base counts.')
    if (wanted === props.disease) stats.value = data
  } catch (failure) {
    if (wanted === props.disease) error.value = failure.message
  } finally {
    if (wanted === props.disease) loading.value = false
  }
}

const bar = (count) => ({ width: `${stats.value.extracted ? Math.round((count / stats.value.extracted) * 100) : 0}%` })
const extraction = computed(() => stats.value && [
  { label: 'Extracted (accepted)', count: stats.value.extracted },
  { label: 'Quarantined only', count: stats.value.quarantined_only },
  { label: 'Not extracted yet', count: stats.value.not_extracted },
])
watch(() => props.disease, load, { immediate: true })
</script>

<template>
  <section class="rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]" aria-labelledby="scope-heading">
    <h2 id="scope-heading" class="font-serif text-2xl">What is stored{{ disease ? ` for ${diseaseName(disease)}` : '' }}</h2>
    <AsyncState :loading="loading" :error="error" loading-text="Loading counts…">
      <template v-if="stats">
        <p class="mt-2 text-sm text-emerald-950/70 dark:text-emerald-100/70">
          Counts cover records saved by searches, ingestion and the weekly watch, not the literature as a whole. Last record stored {{ formatDate(stats.last_stored) ?? 'never' }}.
        </p>
        <dl class="mt-4 grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
          <div><dt class="text-emerald-950/70 dark:text-emerald-100/70">Studies</dt><dd class="font-serif text-3xl">{{ stats.studies }}</dd></div>
          <div><dt class="text-emerald-950/70 dark:text-emerald-100/70">Source snapshots</dt><dd class="font-serif text-3xl">{{ stats.snapshots }}</dd></div>
          <div><dt class="text-emerald-950/70 dark:text-emerald-100/70">Passages</dt><dd class="font-serif text-3xl">{{ stats.passages }}</dd></div>
          <div><dt class="text-emerald-950/70 dark:text-emerald-100/70">Embedded for semantic search</dt><dd class="font-serif text-3xl">{{ stats.embedded }}</dd></div>
        </dl>
        <div class="mt-5 grid gap-6 md:grid-cols-2">
          <div>
            <h3 class="font-semibold">Extraction</h3>
            <dl class="mt-2 grid grid-cols-[1fr_auto] gap-x-4 gap-y-1 text-sm">
              <template v-for="item in extraction" :key="item.label"><dt>{{ item.label }}</dt><dd>{{ item.count }}</dd></template>
            </dl>
            <template v-if="!disease">
              <h3 class="mt-4 font-semibold">Studies by disease</h3>
              <p class="text-sm text-emerald-950/70 dark:text-emerald-100/70">What they were collected for; a study can count for several.</p>
              <dl class="mt-2 grid grid-cols-[1fr_auto] gap-x-4 gap-y-1 text-sm">
                <template v-for="item in stats.by_disease" :key="item.disease"><dt>{{ diseaseName(item.disease) }}</dt><dd>{{ item.studies }}</dd></template>
              </dl>
            </template>
            <h3 class="mt-4 font-semibold">Studies by source</h3>
            <dl class="mt-2 grid grid-cols-[1fr_auto] gap-x-4 gap-y-1 text-sm">
              <template v-for="item in stats.by_source" :key="item.source"><dt>{{ item.source }}</dt><dd>{{ item.studies }}</dd></template>
            </dl>
          </div>
          <div>
            <h3 class="font-semibold">Extracted studies by label</h3>
            <p v-if="!stats.extracted" class="mt-2 text-sm">No study has an accepted extraction yet.</p>
            <div v-for="(counts, name) in stats.by_label" v-else :key="name" class="mt-3">
              <p class="text-sm font-semibold">{{ dimensionLabels[name] ?? name }}</p>
              <ul class="mt-1 space-y-1">
                <li v-for="(count, value) in counts" :key="value" class="grid grid-cols-[10rem_1fr_auto] items-center gap-2 text-sm">
                  <span class="truncate">{{ vocabularyLabel(name, value) }}</span>
                  <span class="h-2 rounded-full bg-emerald-950/10 dark:bg-emerald-100/15"><span class="block h-full rounded-full bg-[#245240] dark:bg-emerald-300" :style="bar(count)" /></span>
                  <span>{{ count }}</span>
                </li>
              </ul>
            </div>
          </div>
        </div>
        <p v-if="!stats.embedded" class="mt-4 text-sm text-amber-900 dark:text-amber-200">
          No passage is embedded with {{ stats.embedding_model }}, so semantic matching finds nothing yet. Run <code class="font-mono">python -m gene_research embed</code>.
        </p>
      </template>
    </AsyncState>
  </section>
</template>
