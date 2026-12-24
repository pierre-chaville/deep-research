<script setup>
import { computed } from 'vue'
import Badge from '../ui/Badge.vue'
import ModelText from '../ui/ModelText.vue'
import EntryChips from './EntryChips.vue'
import { cautionVerdicts, formatDate, humanize, verdictLabels } from '../../labels.js'

const props = defineProps({ detail: { type: Object, required: true } })
defineEmits(['show-entry'])
const contradictionIds = computed(() => new Set(props.detail.contradictions.map((item) => item.id)))
const questions = computed(() => Object.fromEntries((props.detail.plan?.sub_questions ?? []).map((item) => [item.id, item.question])))
const byVerdict = computed(() => {
  const counts = {}
  for (const check of props.detail.checks) counts[check.verdict] = (counts[check.verdict] ?? 0) + 1
  return counts
})
</script>

<template>
  <p class="max-w-3xl text-sm text-emerald-950/70 dark:text-emerald-100/70">
    The critic searches for contradicting, null and non-replicating evidence and records a verdict on the ledger entries.
    A verdict is the critic's judgment: its rationale is model-written. It cites the entries and searches it rests on.
  </p>
  <p v-if="!detail.checks.length" role="status" class="mt-4">The critic recorded no check in this run.</p>
  <template v-else>
    <ul class="mt-4 flex flex-wrap gap-2" aria-label="Checks by verdict">
      <li v-for="(count, verdict) in byVerdict" :key="verdict"><Badge :tone="cautionVerdicts.has(verdict) ? 'caution' : 'good'">{{ verdictLabels[verdict] ?? humanize(verdict) }}: {{ count }}</Badge></li>
    </ul>
    <ul class="mt-5 space-y-4">
      <li v-for="check in detail.checks" :key="check.id" class="rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]">
        <div class="flex flex-wrap items-center gap-2 text-sm">
          <span class="font-mono font-semibold">{{ check.id }}</span>
          <Badge :tone="cautionVerdicts.has(check.verdict) ? 'caution' : 'good'">{{ verdictLabels[check.verdict] ?? humanize(check.verdict) }}</Badge>
          <Badge v-if="contradictionIds.has(check.id)" tone="caution">listed in the contradictions report</Badge>
          <span>round {{ check.wave }} · {{ formatDate(check.recorded_at) }}</span>
        </div>
        <p class="mt-2 text-sm"><span class="font-mono font-semibold">{{ check.sub_question_id }}</span> {{ questions[check.sub_question_id] }}</p>
        <ModelText label="Critic's rationale" class="mt-3 text-sm">{{ check.rationale }}</ModelText>
        <div class="mt-3 space-y-2">
          <EntryChips :ids="check.entry_ids" label="Entries judged" @show-entry="$emit('show-entry', $event)" />
          <p v-if="check.search_ids.length" class="text-sm"><span class="font-semibold">Searches:</span> <span class="font-mono">{{ check.search_ids.join(', ') }}</span></p>
        </div>
      </li>
    </ul>
  </template>
</template>
