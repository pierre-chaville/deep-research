<script setup>
import { computed, defineAsyncComponent, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Tab, TabGroup, TabList, TabPanel, TabPanels } from '@headlessui/vue'
import { getJson } from '../api.js'
import AsyncState from '../components/ui/AsyncState.vue'
import Badge from '../components/ui/Badge.vue'
import RunOverview from '../components/runs/RunOverview.vue'
import RunControls from '../components/launch/RunControls.vue'
import RunPlan from '../components/runs/RunPlan.vue'
import RunRounds from '../components/runs/RunRounds.vue'
import RunSubagents from '../components/runs/RunSubagents.vue'
import RunEvidence from '../components/runs/RunEvidence.vue'
import RunChecks from '../components/runs/RunChecks.vue'
import RunSearches from '../components/runs/RunSearches.vue'
import RunReport from '../components/runs/RunReport.vue'
import { useDiseases } from '../components/disease/useDiseases.js'
import { formatDate, statusLabels } from '../labels.js'

// The graph library is large: load it only when the Citations tab opens.
const RunCitations = defineAsyncComponent(() => import('../components/runs/RunCitations.vue'))

const props = defineProps({ runId: { type: String, required: true } })
const route = useRoute()
const router = useRouter()
const { diseaseName } = useDiseases()
const POLL_MS = 5000

const detail = ref(null)
const loading = ref(false)
const error = ref('')
let timer = null

const tabs = computed(() => {
  const d = detail.value
  return [
    { key: 'overview', label: 'Overview' },
    { key: 'plan', label: 'Plan', count: d?.plan?.sub_questions.length },
    { key: 'rounds', label: 'Rounds', count: d?.waves.length },
    { key: 'subagents', label: 'Sub-agents', count: d?.spawns.length || d?.notes.length },
    { key: 'evidence', label: 'Evidence', count: d?.ledger.length },
    { key: 'checks', label: 'Critic checks', count: d?.checks.length },
    { key: 'searches', label: 'Searches', count: d?.searches.length },
    { key: 'citations', label: 'Citations', count: d?.graph_size.nodes },
    { key: 'report', label: 'Report' },
  ]
})
const selectedIndex = computed(() => Math.max(0, tabs.value.findIndex((tab) => tab.key === route.query.tab)))
const selectedEntry = computed(() => (typeof route.query.entry === 'string' ? route.query.entry : null))

function selectTab(index) {
  router.replace({ query: { ...route.query, tab: tabs.value[index].key, entry: undefined } })
}

function showEntry(entryId) {
  router.replace({ query: { ...route.query, tab: 'evidence', entry: entryId } })
}

async function load({ quiet = false } = {}) {
  if (loading.value) return
  loading.value = true
  if (!quiet) error.value = ''
  try {
    detail.value = await getJson(`/api/runs/${encodeURIComponent(props.runId)}`, 'Could not load the research run.')
    error.value = ''
  } catch (failure) {
    error.value = failure.message
  } finally {
    loading.value = false
    schedule()
  }
}

// A run in progress keeps writing its files: re-read them, so leaving and returning works.
function schedule() {
  clearTimeout(timer)
  if (detail.value?.summary.status === 'active') timer = setTimeout(() => load({ quiet: true }), POLL_MS)
}

watch(() => props.runId, () => {
  detail.value = null
  load()
}, { immediate: true })
onBeforeUnmount(() => clearTimeout(timer))
</script>

<template>
  <main class="mx-auto max-w-6xl px-6 py-10">
    <p class="text-sm"><RouterLink to="/runs" class="underline underline-offset-4">All research runs</RouterLink></p>
    <AsyncState :loading="loading && !detail" :error="detail ? '' : error" loading-text="Loading the research run…">
      <template v-if="detail">
        <div class="mt-3 flex flex-wrap items-center gap-2 text-sm">
          <Badge :tone="detail.summary.status === 'finished' ? (detail.summary.report_accepted ? 'good' : 'caution') : 'neutral'">
            {{ statusLabels[detail.summary.status] ?? detail.summary.status }}
          </Badge>
          <Badge>{{ diseaseName(detail.summary.disease) }}</Badge>
          <span class="font-mono">{{ detail.summary.run_id }}</span>
          <span v-if="detail.summary.status === 'active'" role="status">Refreshing every {{ POLL_MS / 1000 }} s · last write {{ formatDate(detail.summary.last_activity) }}</span>
        </div>
        <h1 class="mt-3 font-serif text-4xl tracking-tight">{{ detail.summary.question || 'Question not recorded' }}</h1>
        <p v-if="error" role="alert" class="mt-3 text-sm text-red-900 dark:text-red-200">Refresh failed: {{ error }} The page shows the last loaded state.</p>
        <RunControls :detail="detail" @changed="load({ quiet: true })" />

        <TabGroup :selected-index="selectedIndex" @change="selectTab">
          <TabList class="mt-8 flex gap-1 overflow-x-auto border-b border-emerald-950/15 dark:border-emerald-100/20">
            <Tab v-for="tab in tabs" :key="tab.key" v-slot="{ selected }" as="template">
              <button type="button"
                class="-mb-px shrink-0 border-b-2 px-3 py-2 text-sm font-semibold"
                :class="selected ? 'border-[#245240] dark:border-emerald-300' : 'border-transparent text-emerald-950/70 hover:text-current dark:text-emerald-100/70'">
                {{ tab.label }}<span v-if="tab.count != null" class="ml-1 font-normal opacity-75">({{ tab.count }})</span>
              </button>
            </Tab>
          </TabList>
          <TabPanels class="mt-6">
            <TabPanel><RunOverview :detail="detail" @changed="load({ quiet: true })" /></TabPanel>
            <TabPanel><RunPlan :detail="detail" @show-entry="showEntry" /></TabPanel>
            <TabPanel><RunRounds :detail="detail" /></TabPanel>
            <TabPanel><RunSubagents :detail="detail" @show-entry="showEntry" /></TabPanel>
            <TabPanel><RunEvidence :detail="detail" :selected="selectedEntry" /></TabPanel>
            <TabPanel><RunChecks :detail="detail" @show-entry="showEntry" /></TabPanel>
            <TabPanel><RunSearches :detail="detail" /></TabPanel>
            <TabPanel><RunCitations :run-id="runId" :detail="detail" @show-entry="showEntry" /></TabPanel>
            <TabPanel><RunReport :run-id="runId" :version="detail.summary.last_activity" @show-entry="showEntry" /></TabPanel>
          </TabPanels>
        </TabGroup>
      </template>
    </AsyncState>
  </main>
</template>
