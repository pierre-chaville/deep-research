<script setup>
import { computed, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { Disclosure, DisclosureButton, DisclosurePanel } from '@headlessui/vue'
import { getJson } from '../api.js'
import AsyncState from '../components/ui/AsyncState.vue'
import Badge from '../components/ui/Badge.vue'
import IdentifierLink from '../components/ui/IdentifierLink.vue'
import { useDiseases } from '../components/disease/useDiseases.js'
import StudyExtraction from '../components/StudyExtraction.vue'
import TrialHistory from '../components/kb/TrialHistory.vue'
import { formatCost, formatDate, humanize } from '../labels.js'

const props = defineProps({ studyId: { type: String, required: true } })
const { diseaseName } = useDiseases()
const page = ref(null)
const loading = ref(false)
const error = ref('')

const prefixes = { pmid: 'PMID:', doi: 'DOI:', nct: '', euct: 'EU-CT:' }
const identifierLabel = (item) => (item.scheme === 'nct' ? item.identifier.toUpperCase() : `${prefixes[item.scheme] ?? `${item.scheme}:`}${item.identifier}`)
const extractionUrl = computed(() => page.value?.url ?? page.value?.snapshots[0]?.url ?? null)
const current = computed(() => page.value?.extraction_runs.find((run) => run.current) ?? null)
const sourceBySnapshot = computed(() => Object.fromEntries((page.value?.snapshots ?? []).map((item) => [item.id, item.source])))

async function load() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  page.value = null
  try {
    page.value = await getJson(`/api/kb/studies/${encodeURIComponent(props.studyId)}`, 'Could not load the study.')
    document.title = `${page.value.title ?? 'Study'} · Genetic Disease Research Assistant`
  } catch (failure) {
    error.value = failure.message
  } finally {
    loading.value = false
  }
}
watch(() => props.studyId, load, { immediate: true })
</script>

<template>
  <main class="mx-auto max-w-6xl px-6 py-10">
    <p class="text-sm"><RouterLink to="/kb" class="underline underline-offset-4">Knowledge base</RouterLink></p>
    <AsyncState :loading="loading" :error="error" loading-text="Loading the study…">
      <template v-if="page">
        <h1 class="mt-3 font-serif text-4xl tracking-tight">{{ page.title ?? 'Title not stored' }}</h1>
        <p class="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1">
          <IdentifierLink v-for="item in page.identifiers" :key="`${item.scheme}:${item.identifier}`" :identifier="identifierLabel(item)" />
          <Badge v-for="id in page.diseases" :key="id">Collected for {{ diseaseName(id) }}</Badge>
          <Badge v-if="!current" tone="caution">Not extracted yet</Badge>
        </p>

        <div class="mt-8 grid gap-6 lg:grid-cols-[2fr_1fr]">
          <div class="space-y-6">
            <section class="rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]" aria-labelledby="extraction-heading">
              <h2 id="extraction-heading" class="font-serif text-2xl">Extracted evidence</h2>
              <p class="mt-1 text-sm text-emerald-950/70 dark:text-emerald-100/70">
                The current accepted extraction. Each value comes from a quote verified against the stored text or from a structured source field; empty fields mean "not found in the sections read".
              </p>
              <StudyExtraction v-if="current && extractionUrl" :study-url="extractionUrl" open />
              <p v-else class="mt-3 text-sm">No accepted extraction. Run <code class="font-mono">python -m gene_research extract</code> to extract stored studies.</p>
            </section>

            <section v-if="page.trial" class="rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]" aria-labelledby="trial-heading">
              <h2 id="trial-heading" class="font-serif text-2xl">Registry history</h2>
              <p class="mt-1 mb-4 text-sm text-emerald-950/70 dark:text-emerald-100/70">Versions of the registry record stored by the weekly watch, and the typed changes found between consecutive versions.</p>
              <TrialHistory :trial="page.trial" />
            </section>

            <section class="rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]" aria-labelledby="passages-heading">
              <h2 id="passages-heading" class="font-serif text-2xl">Stored source text</h2>
              <p class="mt-1 text-sm text-emerald-950/70 dark:text-emerald-100/70">
                The passages quotes are verified against, as retrieved from the source.
                <template v-if="page.passage_total > page.passages.length">Showing {{ page.passages.length }} of {{ page.passage_total }}.</template>
              </p>
              <p v-if="!page.passages.length" class="mt-3 text-sm">No passage stored: the source returned no abstract or summary text.</p>
              <ul class="mt-3 space-y-2">
                <li v-for="passage in page.passages" :key="passage.id">
                  <Disclosure v-slot="{ open }">
                    <DisclosureButton class="flex w-full flex-wrap items-center gap-2 text-left text-sm font-semibold">
                      <span>{{ open ? '▾' : '▸' }} {{ passage.locator }}</span>
                      <Badge>{{ humanize(passage.section) }}</Badge>
                      <Badge>{{ sourceBySnapshot[passage.snapshot_id] ?? 'source' }}</Badge>
                      <Badge v-if="passage.quantitative">has numbers</Badge>
                      <Badge :tone="passage.embedded ? 'good' : 'neutral'">{{ passage.embedded ? 'embedded' : 'not embedded' }}</Badge>
                    </DisclosureButton>
                    <DisclosurePanel class="mt-2 whitespace-pre-line rounded-lg bg-emerald-950/5 p-3 text-sm leading-6 dark:bg-emerald-100/10">{{ passage.text }}</DisclosurePanel>
                  </Disclosure>
                </li>
              </ul>
            </section>
          </div>

          <aside class="space-y-6">
            <section class="rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]" aria-labelledby="sources-heading">
              <h2 id="sources-heading" class="font-serif text-2xl">Sources</h2>
              <p class="mt-1 text-sm text-emerald-950/70 dark:text-emerald-100/70">Each distinct version of the record retrieved from a source.</p>
              <ul class="mt-3 space-y-3 text-sm">
                <li v-for="snapshot in page.snapshots" :key="snapshot.id">
                  <a :href="snapshot.url" target="_blank" rel="noopener noreferrer" class="font-semibold underline underline-offset-4">{{ snapshot.source }}</a>
                  <span class="ml-1.5 font-mono">{{ snapshot.external_id }}</span>
                  <p class="text-emerald-950/70 dark:text-emerald-100/70">Stored {{ formatDate(snapshot.observed_at) }} · snapshot {{ snapshot.id }}<template v-if="snapshot.registry_type"> · {{ humanize(snapshot.registry_type) }}</template></p>
                </li>
              </ul>
            </section>

            <section class="rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]" aria-labelledby="runs-heading">
              <h2 id="runs-heading" class="font-serif text-2xl">Extraction attempts</h2>
              <p v-if="!page.extraction_runs.length" class="mt-2 text-sm">Never extracted.</p>
              <ul class="mt-3 space-y-3 text-sm">
                <li v-for="run in page.extraction_runs" :key="run.id">
                  <p class="flex flex-wrap items-center gap-2">
                    <span class="font-mono">run {{ run.id }}</span>
                    <Badge :tone="run.status === 'accepted' ? 'good' : 'caution'">{{ run.status }}</Badge>
                    <Badge v-if="run.current" tone="good">current</Badge>
                  </p>
                  <p class="text-emerald-950/70 dark:text-emerald-100/70">
                    {{ formatDate(run.finished_at) }} · {{ run.model ?? run.requested_model }} · schema {{ run.schema_version }}, prompt {{ run.prompt_version }}<template v-if="run.cost_usd != null"> · {{ formatCost(run.cost_usd) }}</template>
                  </p>
                  <p v-if="run.quarantine_reason" class="text-amber-900 dark:text-amber-200">Quarantined: {{ run.quarantine_reason }}</p>
                </li>
              </ul>
            </section>

            <section class="rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]" aria-labelledby="cited-heading">
              <h2 id="cited-heading" class="font-serif text-2xl">Cited by research runs</h2>
              <p v-if="page.research_runs_error" role="alert" class="mt-2 text-sm text-red-900 dark:text-red-200">{{ page.research_runs_error }}</p>
              <p v-else-if="!page.research_runs.length" class="mt-2 text-sm">No research run quoted this study.</p>
              <ul class="mt-3 space-y-3 text-sm">
                <li v-for="run in page.research_runs" :key="run.run_id">
                  <RouterLink :to="`/runs/${run.run_id}`" class="font-semibold underline underline-offset-4">{{ run.question || run.run_id }}</RouterLink>
                  <p class="mt-1 flex flex-wrap gap-1.5">
                    <RouterLink v-for="entry in run.entry_ids" :key="entry" :to="{ path: `/runs/${run.run_id}`, query: { tab: 'evidence', entry } }"
                      class="rounded border border-emerald-950/20 px-1.5 font-mono text-xs hover:bg-emerald-950/5 dark:border-emerald-100/25 dark:hover:bg-emerald-100/10">{{ entry }}</RouterLink>
                  </p>
                </li>
              </ul>
            </section>

            <section class="rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]" aria-labelledby="weeks-heading">
              <h2 id="weeks-heading" class="font-serif text-2xl">Weekly watch</h2>
              <p v-if="!page.watch_weeks.length" class="mt-2 text-sm">No watch week listed this study as new or updated.</p>
              <ul class="mt-3 space-y-1 text-sm">
                <li v-for="week in page.watch_weeks" :key="`${week.disease}-${week.week}`">
                  <RouterLink :to="{ path: `/watch/${week.week}`, query: { disease: week.disease } }" class="font-semibold underline underline-offset-4">{{ week.week }}</RouterLink>, {{ diseaseName(week.disease) }}: {{ week.steps.includes('trials') ? 'registry poll' : 'literature poll' }}
                </li>
              </ul>
            </section>
          </aside>
        </div>
      </template>
    </AsyncState>
  </main>
</template>
