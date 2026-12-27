<script setup>
import { computed, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { getJson } from '../api.js'
import AsyncState from '../components/ui/AsyncState.vue'
import Badge from '../components/ui/Badge.vue'
import DiseaseSelect from '../components/disease/DiseaseSelect.vue'
import { diseaseQuery, queryDisease, useDiseases } from '../components/disease/useDiseases.js'
import SourceHealth from '../components/watch/SourceHealth.vue'
import WatchEvents from '../components/watch/WatchEvents.vue'
import WatchLaunch from '../components/launch/WatchLaunch.vue'
import { eventStatusLabels, formatCost, formatDate, humanize, publicationLabels, weekStatusLabels } from '../labels.js'

const route = useRoute()
const router = useRouter()
const { defaultDisease, diseaseName } = useDiseases()
// The disease is in the URL; without one the API answers for the default.
const disease = computed(() => queryDisease(route.query))
const selected = computed({
  get: () => disease.value || defaultDisease.value,
  set: (value) => router.push({ query: { disease: value } }),
})
const params = (values) => {
  const text = new URLSearchParams({ ...diseaseQuery(disease.value), ...values }).toString()
  return text && `?${text}`
}
const overview = ref(null)
const loading = ref(false)
const error = ref('')
const events = ref([])
const eventStatus = ref('')
const eventsLoading = ref(false)
const eventsError = ref('')

async function load() {
  const wanted = disease.value // an answer for a disease no longer selected is dropped
  loading.value = true
  error.value = ''
  try {
    const data = await getJson(`/api/watch/weeks${params()}`, 'Could not load the weekly watch.')
    if (wanted === disease.value) overview.value = data
  } catch (failure) {
    if (wanted === disease.value) error.value = failure.message
  } finally {
    if (wanted === disease.value) loading.value = false
  }
}

async function loadEvents() {
  const query = params(eventStatus.value ? { status: eventStatus.value } : {})
  const stale = () => query !== params(eventStatus.value ? { status: eventStatus.value } : {})
  eventsLoading.value = true
  eventsError.value = ''
  try {
    const data = await getJson(`/api/watch/events${query}`, 'Could not load the materiality events.')
    if (!stale()) events.value = data
  } catch (failure) {
    if (!stale()) eventsError.value = failure.message
  } finally {
    if (!stale()) eventsLoading.value = false
  }
}

const statusTone = (week) => ({ finished: week.failed_sources.length ? 'caution' : 'good', failed: 'bad' })[week.status] ?? 'neutral'
const newTotal = (week) => (week.new_records ? Object.values(week.new_records).reduce((sum, n) => sum + n, 0) : null)
const eventTotal = (week) => (week.events ? Object.values(week.events).reduce((sum, n) => sum + n, 0) : null)
const classLabel = (name) => (name === 'unclassified' ? 'Unclassified' : publicationLabels[name] ?? humanize(name))

watch(disease, () => {
  overview.value = null
  events.value = []
  load()
  loadEvents()
}, { immediate: true })
watch(eventStatus, loadEvents)
</script>

<template>
  <main class="mx-auto max-w-6xl px-6 py-12">
    <h1 class="font-serif text-5xl tracking-tight">Weekly watch</h1>
    <p class="mt-4 max-w-2xl text-lg text-emerald-950/75 dark:text-emerald-100/80">
      What each weekly run retrieved and detected: new records by evidence class, registry changes, rule matches and the research runs they triggered.
      Run a week here or with <code class="font-mono text-base">python -m gene_research watch run --disease {{ selected || '&lt;id&gt;' }}</code>.
    </p>
    <DiseaseSelect id="watch-disease" v-model="selected" class="mt-5" />
    <p class="mt-1 text-sm text-emerald-950/70 dark:text-emerald-100/70">Each disease has its own weeks, watermarks and budget.</p>
    <div class="mt-5"><WatchLaunch :disease="disease" @changed="load(); loadEvents()" /></div>

    <div class="mt-8">
    <AsyncState :loading="loading && !overview" :error="error" :empty="overview && !overview.weeks.length"
      loading-text="Loading the watch weeks…" :empty-text="`No watch week has been recorded yet for ${diseaseName(selected)}.`">
      <template v-if="overview">
        <section aria-labelledby="timeline-heading">
          <h2 id="timeline-heading" class="font-serif text-3xl">Weeks</h2>
          <p class="mt-1 text-sm" aria-live="polite">{{ overview.weeks.length }} recorded weeks, newest first. Counts cover what the configured searches returned, not the literature as a whole.</p>
          <ol class="mt-4 space-y-4 border-l-2 border-emerald-950/15 pl-5 dark:border-emerald-100/20">
            <li v-for="week in overview.weeks" :key="week.week" class="relative">
              <span class="absolute -left-[1.72rem] top-6 h-3 w-3 rounded-full bg-[#245240] dark:bg-emerald-300" aria-hidden="true" />
              <article class="rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]">
                <div class="flex flex-wrap items-center gap-2">
                  <h3 class="font-serif text-2xl">
                    <RouterLink :to="{ path: `/watch/${week.week}`, query: { disease: week.disease } }" class="underline decoration-emerald-900/35 underline-offset-4 hover:decoration-current dark:decoration-emerald-200/50">{{ week.week }}</RouterLink>
                  </h3>
                  <Badge :tone="statusTone(week)">{{ weekStatusLabels[week.status] ?? week.status }}</Badge>
                  <Badge v-if="week.baseline">Baseline week for trials</Badge>
                  <span class="text-sm text-emerald-950/70 dark:text-emerald-100/70">run {{ formatDate(week.started_at) }}</span>
                </div>
                <p v-if="week.failed_sources.length" role="alert" class="mt-2 text-sm font-semibold text-red-900 dark:text-red-200">
                  Failed sources: {{ week.failed_sources.join(', ') }}. They are polled again from their last successful window.
                </p>
                <p v-for="step in week.failed_steps" :key="step.step" role="alert" class="mt-2 text-sm text-red-900 dark:text-red-200">
                  Step {{ step.step }} failed: {{ step.error }}
                </p>
                <dl class="mt-3 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2 lg:grid-cols-4">
                  <div>
                    <dt class="font-semibold">New records</dt>
                    <dd v-if="week.new_records">
                      {{ newTotal(week) }}
                      <span v-if="newTotal(week)" class="text-emerald-950/70 dark:text-emerald-100/70">
                        ({{ Object.entries(week.new_records).filter(([, n]) => n).map(([name, n]) => `${n} ${classLabel(name).toLowerCase()}`).join(', ') }})
                      </span>
                    </dd>
                    <dd v-else>not polled</dd>
                    <dd v-for="(count, label) in week.first_registry" :key="label" class="text-emerald-950/70 dark:text-emerald-100/70">
                      First poll of {{ label }}: {{ count }} stored, not counted as new
                    </dd>
                  </div>
                  <div>
                    <dt class="font-semibold">Registry changes</dt>
                    <dd>{{ week.trial_changes.changes }} changes in {{ week.trial_changes.trials }} trials</dd>
                    <dd v-if="week.trials_refreshed != null" class="text-emerald-950/70 dark:text-emerald-100/70">{{ week.trials_refreshed }} records refreshed</dd>
                  </div>
                  <div>
                    <dt class="font-semibold">Extraction</dt>
                    <dd v-if="week.extraction">
                      {{ week.extraction.accepted }} accepted<template v-if="week.extraction.quarantined">, {{ week.extraction.quarantined }} quarantined</template><template v-if="week.extraction.failed">, {{ week.extraction.failed }} failed</template><template v-if="week.extraction.not_extracted">, {{ week.extraction.not_extracted }} not extracted</template>
                    </dd>
                    <dd v-else>not run</dd>
                    <dd v-if="week.org_updates" class="text-emerald-950/70 dark:text-emerald-100/70">{{ week.org_updates }} organization page updates</dd>
                  </div>
                  <div>
                    <dt class="font-semibold">Rule matches</dt>
                    <dd v-if="week.events && !eventTotal(week)">none</dd>
                    <dd v-else-if="week.events">
                      {{ eventTotal(week) }}<template v-if="week.escalation">, {{ week.escalation.runs }} research runs ({{ formatCost(week.escalation.cost_usd) }})</template>
                    </dd>
                    <dd v-else>not evaluated</dd>
                    <dd v-for="(count, status) in week.events" :key="status" class="text-emerald-950/70 dark:text-emerald-100/70">{{ count }} {{ (eventStatusLabels[status] ?? status).toLowerCase() }}</dd>
                  </div>
                </dl>
              </article>
            </li>
          </ol>
        </section>

        <section class="mt-12" aria-labelledby="sources-heading">
          <h2 id="sources-heading" class="font-serif text-3xl">Source health</h2>
          <p class="mt-1 mb-4 text-sm text-emerald-950/70 dark:text-emerald-100/70">
            A source's watermark advances only after a successful poll, so a failed source is searched again from where it last succeeded. Hover a failed cell for the error, or open the week.
          </p>
          <SourceHealth :weeks="overview.weeks" :watermarks="overview.watermarks" />
        </section>
      </template>
    </AsyncState>
    </div>

    <section class="mt-12" aria-labelledby="events-heading">
      <div class="flex flex-wrap items-end justify-between gap-3">
        <h2 id="events-heading" class="font-serif text-3xl">Rule matches across weeks</h2>
        <div>
          <label for="event-status" class="block text-sm font-semibold">Status</label>
          <select id="event-status" v-model="eventStatus" class="mt-1 rounded-lg border border-emerald-950/25 bg-white px-3 py-2 text-sm dark:border-emerald-100/25 dark:bg-[#182720]">
            <option value="">Any</option>
            <option v-for="(label, value) in eventStatusLabels" :key="value" :value="value">{{ label }}</option>
          </select>
        </div>
      </div>
      <p class="mt-1 mb-4 text-sm text-emerald-950/70 dark:text-emerald-100/70">
        Declarative rules (<code class="font-mono">config/materiality.toml</code>) matched against structured fields. A match is a reason to look, not a finding.
      </p>
      <AsyncState :loading="eventsLoading && !events.length" :error="eventsError" :empty="!events.length"
        loading-text="Loading rule matches…" :empty-text="eventStatus ? 'No rule match with this status.' : 'No rule has matched in any recorded week.'">
        <WatchEvents :events="events" :disease="disease" show-week />
      </AsyncState>
    </section>
  </main>
</template>
