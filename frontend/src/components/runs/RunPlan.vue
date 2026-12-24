<script setup>
import { computed } from 'vue'
import Badge from '../ui/Badge.vue'
import ModelText from '../ui/ModelText.vue'
import NotReported from '../ui/NotReported.vue'
import EntryChips from './EntryChips.vue'
import { formatDate, humanize } from '../../labels.js'

const props = defineProps({ detail: { type: Object, required: true } })
defineEmits(['show-entry'])

const statusTone = { answered: 'good', evidence_gap: 'caution', pruned: 'neutral', open: 'neutral' }
const subQuestions = computed(() =>
  (props.detail.plan?.sub_questions ?? []).map((item) => ({
    ...item,
    entries: props.detail.ledger.filter((entry) => entry.sub_question_ids.includes(item.id)).map((entry) => entry.id),
    checks: props.detail.checks.filter((check) => check.sub_question_id === item.id),
  })),
)
const revisions = computed(() => [...(props.detail.plan?.revisions ?? [])].reverse())
</script>

<template>
  <p v-if="!detail.plan" role="status">This run has no plan yet.</p>
  <div v-else class="grid gap-8 lg:grid-cols-[2fr_1fr]">
    <section aria-labelledby="plan-heading">
      <h2 id="plan-heading" class="font-serif text-2xl">Sub-questions <span class="text-base font-normal">(plan version {{ detail.plan.version }})</span></h2>
      <p class="mt-1 text-sm text-emerald-950/70 dark:text-emerald-100/70">The orchestrator splits the question into sub-questions and revises them between rounds. Status and confidence are the orchestrator's judgment.</p>
      <ul class="mt-4 space-y-4">
        <li v-for="item in subQuestions" :key="item.id" class="rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]">
          <div class="flex flex-wrap items-center gap-2 text-sm">
            <span class="font-mono font-semibold">{{ item.id }}</span>
            <Badge :tone="statusTone[item.status]">{{ humanize(item.status) }}</Badge>
            <Badge>priority {{ item.priority }}</Badge>
            <span>Confidence: <template v-if="item.confidence">{{ item.confidence }}</template><NotReported v-else text="not assessed" /></span>
          </div>
          <h3 class="mt-2 text-lg font-semibold">{{ item.question }}</h3>
          <div class="mt-3 space-y-3 text-sm">
            <EntryChips :ids="item.entries" label="Evidence entries" @show-entry="$emit('show-entry', $event)" />
            <p v-if="!item.entries.length"><NotReported text="No verified evidence recorded for this sub-question." /></p>
            <p v-if="item.checks.length"><span class="font-semibold">Critic checks:</span> {{ item.checks.map((check) => `${check.id} (${humanize(check.verdict)})`).join(', ') }}</p>
            <ModelText v-if="item.hypotheses.length" label="Hypotheses (model-written, not evidence)">
              <ul class="list-disc pl-5"><li v-for="text in item.hypotheses" :key="text">{{ text }}</li></ul>
            </ModelText>
            <ModelText v-if="item.strategies.length" label="Planned searches and hops">
              <ul class="list-disc pl-5"><li v-for="text in item.strategies" :key="text">{{ text }}</li></ul>
            </ModelText>
            <ModelText v-if="item.gaps.length" label="Known gaps">
              <ul class="list-disc pl-5"><li v-for="text in item.gaps" :key="text">{{ text }}</li></ul>
              <p v-if="item.gap_search_ids.length" class="mt-2">Searches behind the gaps: <span class="font-mono">{{ item.gap_search_ids.join(', ') }}</span></p>
            </ModelText>
          </div>
        </li>
      </ul>
    </section>

    <section aria-labelledby="revisions-heading">
      <h2 id="revisions-heading" class="font-serif text-2xl">Revisions</h2>
      <ol class="mt-4 space-y-4 border-l-2 border-emerald-950/15 pl-5 dark:border-emerald-100/20">
        <li v-for="revision in revisions" :key="revision.version" class="relative">
          <span class="absolute -left-[1.72rem] top-1 h-3 w-3 rounded-full bg-[#245240] dark:bg-emerald-300" aria-hidden="true" />
          <p class="text-sm font-semibold">Version {{ revision.version }} · {{ formatDate(revision.at) }}</p>
          <ModelText label="Reason given" class="mt-2 text-sm">{{ revision.reason }}</ModelText>
          <ul v-if="revision.changes.length" class="mt-2 list-disc pl-5 text-sm">
            <li v-for="change in revision.changes" :key="change">{{ change }}</li>
          </ul>
        </li>
      </ol>
    </section>
  </div>
</template>
