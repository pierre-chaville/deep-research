<script setup>
import { computed, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import { Disclosure, DisclosureButton, DisclosurePanel } from '@headlessui/vue'
import { getJson } from '../api.js'
import AsyncState from '../components/ui/AsyncState.vue'
import Badge from '../components/ui/Badge.vue'
import IdentifierLink from '../components/ui/IdentifierLink.vue'
import MarkdownView from '../components/ui/MarkdownView.vue'
import { diseaseQuery, queryDisease, useDiseases } from '../components/disease/useDiseases.js'
import WatchEvents from '../components/watch/WatchEvents.vue'
import WatchRecordList from '../components/watch/WatchRecordList.vue'
import { formatCost, formatDate, humanize, relationLabels, weekStatusLabels } from '../labels.js'

const props = defineProps({ week: { type: String, required: true } })
const route = useRoute()
const { diseaseName } = useDiseases()
const disease = computed(() => queryDisease(route.query)) // '' is the API's default
const detail = ref(null)
const loading = ref(false)
const error = ref('')

// The same classes, wording and order as the Markdown digest (gene_research/watch/digest.py).
const classes = [
  { status: 'journal_article', title: 'Journal records', note: 'Indexed journal records. Indexing does not by itself establish peer review.' },
  { status: 'preprint', title: 'Preprints', note: 'Not peer reviewed.' },
  { status: 'registry', title: 'Registry records', note: 'Trial registrations, not results.' },
  { status: null, title: 'Unclassified records', note: 'The source did not say what kind of record this is.' },
]

async function load() {
  const wanted = `${disease.value} ${props.week}` // an answer for another week is dropped
  const stale = () => wanted !== `${disease.value} ${props.week}`
  loading.value = true
  error.value = ''
  detail.value = null
  try {
    const query = new URLSearchParams(diseaseQuery(disease.value))
    const data = await getJson(`/api/watch/weeks/${encodeURIComponent(props.week)}?${query}`, `Could not load watch week ${props.week}.`)
    if (stale()) return
    detail.value = data
    document.title = `Watch ${props.week} · Genetic Disease Research Assistant`
  } catch (failure) {
    if (!stale()) error.value = failure.message
  } finally {
    if (!stale()) loading.value = false
  }
}
watch([() => props.week, disease], load, { immediate: true })

const summary = computed(() => detail.value?.summary)
const byClass = (status) => detail.value.new_records.filter((item) => item.publication_status === status)
const changesByTrial = computed(() => {
  const groups = {}
  for (const item of detail.value?.trial_changes ?? []) {
    groups[item.trial_id] ??= { trial_id: item.trial_id, title: item.title, phases: item.phases, study_id: item.study_id, changes: [] }
    groups[item.trial_id].changes.push(item)
  }
  return Object.values(groups)
})
const relationGroups = computed(() =>
  Object.entries(relationLabels)
    .map(([relation, title]) => ({ relation, title, items: (detail.value?.relations ?? []).filter((item) => item.relation === relation) }))
    .filter((group) => group.items.length),
)
const span = (row) => {
  if (row.source === 'ctis') return 'all records for the condition'
  if (row.source === 'clinicaltrials') return 'all records for the condition, plus tracked trials'
  return `${formatDate(row.start)} to ${formatDate(row.end)}`
}
const show = (value) => (value == null ? 'not stated' : typeof value === 'object' ? JSON.stringify(value) : String(value))
const card = 'rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]'
const muted = 'text-sm text-emerald-950/70 dark:text-emerald-100/70'
</script>

<template>
  <main class="mx-auto max-w-6xl px-6 py-10">
    <p class="text-sm"><RouterLink :to="{ path: '/watch', query: diseaseQuery(disease) }" class="underline underline-offset-4">Weekly watch</RouterLink></p>
    <AsyncState :loading="loading" :error="error" loading-text="Loading the week…">
      <template v-if="detail">
        <div class="mt-3 flex flex-wrap items-center gap-3">
          <h1 class="font-serif text-4xl tracking-tight">Week {{ week }}</h1>
          <Badge>{{ diseaseName(summary.disease) }}</Badge>
          <Badge :tone="summary.status === 'finished' ? 'good' : summary.status === 'failed' ? 'bad' : 'neutral'">{{ weekStatusLabels[summary.status] ?? summary.status }}</Badge>
          <Badge v-if="summary.baseline">Baseline week for trials</Badge>
        </div>
        <p :class="['mt-2', muted]">
          Run started {{ formatDate(summary.started_at) }}<template v-if="summary.finished_at">, finished {{ formatDate(summary.finished_at) }}</template>.
          Steps completed: {{ summary.steps_done.join(', ') || 'none' }}.
        </p>
        <p v-for="step in summary.failed_steps" :key="step.step" role="alert" class="mt-2 text-sm text-red-900 dark:text-red-200">Step {{ step.step }} failed: {{ step.error }}</p>

        <div class="mt-8 space-y-6">
          <section :class="card" aria-labelledby="coverage-heading">
            <h2 id="coverage-heading" class="font-serif text-2xl">What was searched</h2>
            <p :class="['mt-1', muted]">Absence of results means these searches found nothing in their window, not that nothing was published.</p>
            <div class="mt-3 overflow-x-auto">
              <table class="w-full text-sm">
                <thead>
                  <tr class="border-b border-emerald-950/15 text-left dark:border-emerald-100/20">
                    <th scope="col" class="py-2 pr-4">Source</th><th scope="col" class="py-2 pr-4">Window</th><th scope="col" class="py-2 pr-4">Status</th>
                    <th scope="col" class="py-2 pr-4">Results</th><th scope="col" class="py-2 pr-4">Stored for the first time</th><th scope="col" class="py-2">Note</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="row in detail.coverage" :key="row.source" class="border-b border-emerald-950/10 last:border-0 dark:border-emerald-100/10">
                    <th scope="row" class="py-2 pr-4 text-left font-semibold">{{ row.label }}</th>
                    <td class="py-2 pr-4">{{ span(row) }}</td>
                    <td class="py-2 pr-4" :class="row.status === 'failed' ? 'font-semibold text-red-900 dark:text-red-200' : ''">{{ row.status }}</td>
                    <td class="py-2 pr-4">{{ row.results ?? '—' }}</td>
                    <td class="py-2 pr-4">{{ row.new ?? '—' }}</td>
                    <td class="py-2">{{ row.error ?? (row.first_poll ? 'first poll' : '') }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          <section :class="card" aria-labelledby="new-heading">
            <h2 id="new-heading" class="font-serif text-2xl">New evidence by class</h2>
            <p v-if="!summary.new_records" class="mt-2 text-sm">The poll step did not complete this week.</p>
            <template v-else>
              <p v-for="(count, label) in summary.first_registry" :key="label" :class="['mt-1', muted]">
                First poll of {{ label }}: {{ count }} records stored, not listed as new.
              </p>
              <div v-for="group in classes" :key="group.title" class="mt-5">
                <template v-if="group.status !== null || byClass(null).length">
                  <h3 class="font-semibold">{{ group.title }} ({{ byClass(group.status).length }})</h3>
                  <p :class="['mb-2 italic', muted]">{{ group.note }}</p>
                  <WatchRecordList :items="byClass(group.status)" empty-text="None found in the searched windows." />
                </template>
              </div>
              <div v-if="detail.updated_records.length" class="mt-5">
                <h3 class="font-semibold">Updated records ({{ detail.updated_records.length }})</h3>
                <p :class="['mb-2', muted]">Studies stored before whose source record changed since the previous week.</p>
                <WatchRecordList :items="detail.updated_records" />
              </div>
              <div class="mt-5">
                <h3 class="font-semibold">Organization updates ({{ detail.org_items.length }})</h3>
                <p :class="['mb-2 italic', muted]">Organization communications, not evidence.</p>
                <p v-if="!detail.org_items.length" class="text-sm">None new or changed in the searched windows.</p>
                <ul class="space-y-1 text-sm">
                  <li v-for="item in detail.org_items" :key="item.url">
                    <Badge>{{ item.source }}</Badge> <Badge>{{ humanize(item.kind) }}</Badge> <Badge>{{ item.status }}</Badge>
                    <a :href="item.url" target="_blank" rel="noopener noreferrer" class="ml-1 underline underline-offset-4">{{ item.title ?? 'Untitled page' }}</a>
                  </li>
                </ul>
              </div>
            </template>
          </section>

          <section :class="card" aria-labelledby="trials-heading">
            <h2 id="trials-heading" class="font-serif text-2xl">Registry changes (ClinicalTrials.gov)</h2>
            <p v-if="!detail.trials" class="mt-2 text-sm">The trials step did not complete this week.</p>
            <p v-else-if="detail.trials.status !== 'ok'" role="alert" class="mt-2 text-sm text-red-900 dark:text-red-200">
              The registry could not be refreshed this week ({{ detail.trials.error ?? detail.trials.status }}).
            </p>
            <template v-else>
              <p :class="['mt-1', muted]">Typed differences between the previous and the new stored version of each record; the locator is the registry field.</p>
              <p v-if="detail.trials.baseline" class="mt-2 text-sm">Baseline week: {{ detail.trials.results }} trial records were stored for the first time, so there is nothing to compare yet.</p>
              <p v-else-if="!changesByTrial.length" class="mt-2 text-sm">No tracked field changed in the {{ detail.trials.results }} records refreshed.</p>
              <ul class="mt-3 space-y-3">
                <li v-for="trial in changesByTrial" :key="trial.trial_id" class="rounded-lg border border-emerald-950/15 p-4 dark:border-emerald-100/20">
                  <p class="flex flex-wrap items-center gap-2 text-sm">
                    <IdentifierLink :identifier="trial.trial_id" />
                    <span v-if="trial.phases?.length" class="text-emerald-950/70 dark:text-emerald-100/70">{{ trial.phases.join(', ') }}</span>
                    <RouterLink v-if="trial.study_id" :to="`/kb/studies/${trial.study_id}`" class="underline underline-offset-4">version history</RouterLink>
                  </p>
                  <p class="mt-1 font-semibold">{{ trial.title ?? 'Title not stored' }}</p>
                  <ul class="mt-2 space-y-2 text-sm">
                    <li v-for="item in trial.changes" :key="item.change_id">
                      <p class="flex flex-wrap items-center gap-2"><Badge>{{ humanize(item.change.change_type) }}</Badge> {{ item.summary }}</p>
                      <p class="mt-0.5 text-xs text-emerald-950/70 dark:text-emerald-100/70">
                        <code class="font-mono">{{ item.change.locator }}</code>: {{ show(item.change.old) }} → {{ show(item.change.new) }} · versions {{ item.from_version }} → {{ item.to_version }}
                      </p>
                    </li>
                  </ul>
                </li>
              </ul>
              <div v-if="detail.trials.failed?.length" class="mt-4 text-sm">
                <p class="font-semibold">Records that could not be refreshed</p>
                <ul class="mt-1 space-y-1">
                  <li v-for="item in detail.trials.failed" :key="item.trial_id"><IdentifierLink :identifier="item.trial_id" />: {{ item.error }}</li>
                </ul>
              </div>
              <p v-if="detail.trials.not_refreshed?.length" class="mt-3 text-sm">
                Not refreshed (over the per-week cap): {{ detail.trials.not_refreshed.join(', ') }}.
              </p>
            </template>
          </section>

          <section :class="card" aria-labelledby="extraction-heading">
            <h2 id="extraction-heading" class="font-serif text-2xl">Extraction</h2>
            <p v-if="!detail.extraction" class="mt-2 text-sm">The extraction step did not complete this week.</p>
            <template v-else>
              <p :class="['mt-1', muted]">New publications and preprints sent to extraction, within the weekly budget. Cost this week: {{ formatCost(detail.extraction.cost_usd) }}.</p>
              <div v-for="group in [
                { key: 'accepted', title: 'Accepted', detail: '' },
                { key: 'quarantined', title: 'Quarantined (output did not validate)', detail: 'reason' },
                { key: 'failed', title: 'Failed', detail: 'error' },
                { key: 'overflow', title: 'Not extracted', detail: 'reason' },
              ]" :key="group.key">
                <template v-if="detail.extraction[group.key].length">
                  <h3 class="mt-4 mb-2 font-semibold">{{ group.title }} ({{ detail.extraction[group.key].length }})</h3>
                  <WatchRecordList :items="detail.extraction[group.key]" :detail-key="group.detail" />
                </template>
              </div>
              <p v-if="!['accepted', 'quarantined', 'failed', 'overflow'].some((key) => detail.extraction[key].length)" class="mt-2 text-sm">No new publication or preprint to extract.</p>
            </template>
          </section>

          <section :class="card" aria-labelledby="relations-heading">
            <h2 id="relations-heading" class="font-serif text-2xl">How new findings relate to stored findings</h2>
            <p :class="['mt-1', muted]">
              A deterministic comparison of structured fields: same intervention, endpoint domain and evidence basis, then the reported significance.
              "Challenges" marks a candidate contradiction, not a confirmed conflict.
            </p>
            <p v-if="detail.relations === null" class="mt-2 text-sm">The comparison step did not complete this week.</p>
            <p v-else-if="!relationGroups.length" class="mt-2 text-sm">No new accepted finding with an intervention, endpoint domain and evidence basis to compare.</p>
            <Disclosure v-for="group in relationGroups" :key="group.relation" v-slot="{ open }" as="div" class="mt-4" :default-open="group.relation === 'challenges'">
              <h3 class="font-semibold">
                <DisclosureButton class="text-left">{{ open ? '▾' : '▸' }} {{ group.title }} ({{ group.items.length }})</DisclosureButton>
              </h3>
              <DisclosurePanel as="ul" class="mt-2 space-y-2 text-sm">
                <li v-for="(item, index) in group.items" :key="index" class="rounded-lg border border-emerald-950/15 p-3 dark:border-emerald-100/20">
                  <p class="flex flex-wrap items-center gap-2">
                    <IdentifierLink :identifier="item.new.identifier" />
                    <span>{{ item.intervention }} / {{ humanize(item.endpoint_domain) }} / {{ humanize(item.evidence_basis) }}</span>
                  </p>
                  <p class="mt-1">Endpoint: {{ item.new.endpoint ?? 'not stated' }}. Reported significance: {{ item.new.significance ?? 'not stated' }}.</p>
                  <p v-if="item.existing.length" class="mt-1">
                    Stored:
                    <template v-for="(other, otherIndex) in item.existing" :key="`${other.identifier}-${other.ordinal}`">
                      <span v-if="otherIndex">; </span><IdentifierLink :identifier="other.identifier" /> ({{ other.significance ?? 'significance not stated' }})
                    </template>
                  </p>
                </li>
              </DisclosurePanel>
            </Disclosure>
          </section>

          <section :class="card" aria-labelledby="events-heading">
            <h2 id="events-heading" class="font-serif text-2xl">Rule matches and escalation</h2>
            <p :class="['mt-1 mb-3', muted]">Declarative rules matched against this week's structured facts. An escalation is a bounded research run; open it to see its evidence and report.</p>
            <p v-if="detail.events === null" class="text-sm">The rules were not evaluated this week.</p>
            <p v-else-if="!detail.events.length" class="text-sm">No materiality rule matched this week.</p>
            <WatchEvents v-else :events="detail.events" />
          </section>

          <section v-if="detail.watermarks" :class="card" aria-labelledby="watermarks-heading">
            <h2 id="watermarks-heading" class="font-serif text-2xl">Watermarks</h2>
            <p v-if="detail.watermarks.reason" class="mt-2 text-sm">Not advanced: {{ detail.watermarks.reason }}.</p>
            <ul class="mt-2 space-y-1 text-sm">
              <li v-for="(moment, source) in detail.watermarks.advanced" :key="source">{{ summary.sources[source]?.label ?? source }}: advanced to {{ formatDate(moment) }}</li>
              <li v-for="source in detail.watermarks.kept" :key="source" class="text-red-900 dark:text-red-200">{{ summary.sources[source]?.label ?? source }}: kept (the poll did not succeed)</li>
            </ul>
          </section>

          <section :class="card" aria-labelledby="digest-heading">
            <h2 id="digest-heading" class="font-serif text-2xl">Digest</h2>
            <p v-if="!detail.digest" class="mt-2 text-sm">No digest was written for this week yet.</p>
            <Disclosure v-else v-slot="{ open }">
              <p :class="['mt-1', muted]">
                The Markdown digest <code class="font-mono">weekly_reports/{{ detail.digest_name }}</code>, as written by the watch.
                Escalation reports inside it are model-written and labelled as such.
              </p>
              <DisclosureButton class="mt-3 text-sm font-semibold underline underline-offset-4">{{ open ? 'Hide the digest' : 'Show the digest' }}</DisclosureButton>
              <DisclosurePanel class="mt-4 border-t border-emerald-950/15 pt-4 dark:border-emerald-100/20">
                <MarkdownView :source="detail.digest" />
              </DisclosurePanel>
            </Disclosure>
          </section>
        </div>
      </template>
    </AsyncState>
  </main>
</template>
