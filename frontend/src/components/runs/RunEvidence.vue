<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import Badge from '../ui/Badge.vue'
import EvidenceBadges from '../ui/EvidenceBadges.vue'
import IdentifierLink from '../ui/IdentifierLink.vue'
import NotReported from '../ui/NotReported.vue'
import QuoteBlock from '../ui/QuoteBlock.vue'
import { basisLabels, formatDate, humanize } from '../../labels.js'

const props = defineProps({
  detail: { type: Object, required: true },
  selected: { type: String, default: null },
})

const subQuestion = ref('all')
const basis = ref('all')
const direction = ref('all')
const text = ref('')
const options = (key) => [...new Set(props.detail.ledger.map((entry) => entry[key]).filter(Boolean))].sort()
const directionTone = { positive: 'good', negative: 'caution', null: 'caution', mixed: 'neutral', descriptive: 'neutral' }

const entries = computed(() => {
  const needle = text.value.trim().toLowerCase()
  return props.detail.ledger.filter((entry) =>
    entry.id === props.selected || (
      (subQuestion.value === 'all' || entry.sub_question_ids.includes(subQuestion.value))
      && (basis.value === 'all' || entry.evidence_basis === basis.value)
      && (direction.value === 'all' || entry.direction === direction.value)
      && (!needle || [entry.quote, entry.title, entry.subject, entry.identifier].some((field) => field?.toLowerCase().includes(needle)))
    ))
})

let first = true
watch(() => props.selected, async (id) => {
  const instant = first
  first = false
  if (!id) return
  await nextTick()
  requestAnimationFrame(() => {
    const element = document.getElementById(`entry-${id}`)
    element?.scrollIntoView({ behavior: instant ? 'auto' : 'smooth', block: 'center' })
    element?.focus({ preventScroll: true })
  })
}, { immediate: true })
</script>

<template>
  <p class="max-w-3xl text-sm text-emerald-950/70 dark:text-emerald-100/70">
    The evidence ledger: each entry is a verbatim excerpt that code verified against the stored source text before it was recorded.
    The labels (subject, direction, endpoint) are the recording sub-agent's classification of that quote.
  </p>
  <form class="mt-4 flex flex-wrap items-end gap-4" @submit.prevent>
    <div>
      <label for="ev-sq" class="block text-sm font-semibold">Sub-question</label>
      <select id="ev-sq" v-model="subQuestion" class="mt-1 rounded-lg border border-emerald-950/30 bg-white px-3 py-2 dark:border-emerald-100/35 dark:bg-[#101a16]">
        <option value="all">All</option>
        <option v-for="item in detail.plan?.sub_questions ?? []" :key="item.id" :value="item.id">{{ item.id }}</option>
      </select>
    </div>
    <div>
      <label for="ev-basis" class="block text-sm font-semibold">Evidence basis</label>
      <select id="ev-basis" v-model="basis" class="mt-1 rounded-lg border border-emerald-950/30 bg-white px-3 py-2 dark:border-emerald-100/35 dark:bg-[#101a16]">
        <option value="all">All</option>
        <option v-for="value in options('evidence_basis')" :key="value" :value="value">{{ basisLabels[value] ?? value }}</option>
      </select>
    </div>
    <div>
      <label for="ev-dir" class="block text-sm font-semibold">Direction</label>
      <select id="ev-dir" v-model="direction" class="mt-1 rounded-lg border border-emerald-950/30 bg-white px-3 py-2 dark:border-emerald-100/35 dark:bg-[#101a16]">
        <option value="all">All</option>
        <option v-for="value in options('direction')" :key="value" :value="value">{{ value }}</option>
      </select>
    </div>
    <div class="grow">
      <label for="ev-text" class="block text-sm font-semibold">Text</label>
      <input id="ev-text" v-model="text" type="search" placeholder="Quote, title, subject or identifier"
        class="mt-1 w-full rounded-lg border border-emerald-950/30 px-3 py-2 dark:border-emerald-100/35 dark:bg-[#101a16]">
    </div>
  </form>
  <p class="mt-4 text-sm" aria-live="polite">{{ entries.length }} of {{ detail.ledger.length }} entries</p>
  <p v-if="!detail.ledger.length" role="status" class="mt-2">No evidence was recorded in this run.</p>
  <ul class="mt-3 space-y-4">
    <li v-for="entry in entries" :id="`entry-${entry.id}`" :key="entry.id" tabindex="-1"
      class="scroll-mt-24 rounded-xl border bg-white p-5 dark:bg-[#182720]"
      :class="entry.id === selected ? 'border-[#245240] ring-2 ring-[#245240] dark:border-emerald-300 dark:ring-emerald-300' : 'border-emerald-950/15 dark:border-emerald-100/20'">
      <div class="flex flex-wrap items-center gap-2">
        <span class="font-mono font-semibold">{{ entry.id }}</span>
        <IdentifierLink :identifier="entry.identifier" :url="entry.url" />
        <EvidenceBadges :publication-status="entry.publication_status" :evidence-basis="entry.evidence_basis" :study-design="entry.study_design" />
      </div>
      <h3 class="mt-2 font-semibold">{{ entry.title }}</h3>
      <QuoteBlock class="mt-3" :quote="entry.quote" :locator="entry.locator" :verification="entry.verification" />
      <dl class="mt-3 grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
        <div><dt class="inline font-semibold">Subject:</dt> <dd class="inline">{{ entry.subject }}</dd></div>
        <div><dt class="inline font-semibold">Condition:</dt> <dd class="inline">{{ entry.condition }}</dd></div>
        <div><dt class="inline font-semibold">Endpoint domain:</dt> <dd class="inline"><template v-if="entry.endpoint_domain">{{ humanize(entry.endpoint_domain) }}</template><NotReported v-else /></dd></div>
        <div><dt class="inline font-semibold">Direction:</dt> <dd class="inline"><Badge :tone="directionTone[entry.direction]">{{ entry.direction }}</Badge></dd></div>
        <div><dt class="inline font-semibold">Sub-questions:</dt> <dd class="inline">{{ entry.sub_question_ids.join(', ') }}</dd></div>
        <div><dt class="inline font-semibold">Recorded by:</dt> <dd class="inline">{{ entry.recorded_by }}, round {{ entry.wave }}, {{ formatDate(entry.recorded_at) }}</dd></div>
      </dl>
    </li>
  </ul>
</template>
