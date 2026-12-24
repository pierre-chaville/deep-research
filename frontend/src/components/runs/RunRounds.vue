<script setup>
import { computed } from 'vue'
import Badge from '../ui/Badge.vue'
import ModelText from '../ui/ModelText.vue'
import { percent } from '../../labels.js'

const props = defineProps({ detail: { type: Object, required: true } })
const rounds = computed(() =>
  props.detail.waves.map((wave) => ({
    ...wave,
    launches: props.detail.spawns.filter((spawn) => spawn.wave === wave.wave),
  })),
)
const bar = (value) => ({ width: `${Math.round(Math.min(1, Math.max(0, value ?? 0)) * 100)}%` })
</script>

<template>
  <p v-if="!rounds.length" role="status">No round has ended yet.</p>
  <template v-else>
    <p class="max-w-3xl text-sm text-emerald-950/70 dark:text-emerald-100/70">
      A round ends when the orchestrator calls <code class="font-mono">end_wave</code>. Saturation is computed by code: the share of papers and claims not seen in earlier rounds.
      The run may stop once two consecutive rounds are saturated and every sub-question is covered.
    </p>
    <ol class="mt-5 space-y-4">
      <li v-for="round in rounds" :key="round.wave" class="rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]">
        <div class="flex flex-wrap items-center gap-2">
          <h2 class="font-serif text-2xl">Round {{ round.wave }}</h2>
          <Badge :tone="round.saturated ? 'caution' : 'neutral'">{{ round.saturated ? 'saturated' : 'still finding new material' }}</Badge>
          <Badge v-if="round.all_covered" tone="good">all sub-questions covered</Badge>
          <Badge v-if="round.stop_recommended" tone="caution">stop recommended</Badge>
        </div>
        <div class="mt-4 grid gap-4 sm:grid-cols-2">
          <div>
            <p class="text-sm"><span class="font-semibold">New papers:</span> {{ round.novel_papers ?? '?' }} of {{ round.papers_touched ?? '?' }} touched ({{ percent(round.novel_paper_ratio) ?? '?' }})</p>
            <div class="mt-1 h-2 rounded-full bg-emerald-950/10 dark:bg-emerald-100/15"><div class="h-full rounded-full bg-[#245240] dark:bg-emerald-300" :style="bar(round.novel_paper_ratio)" /></div>
          </div>
          <div>
            <p class="text-sm"><span class="font-semibold">New claims:</span> {{ round.new_claim_keys ?? '?' }} from {{ round.entries_added ?? '?' }} entries added ({{ percent(round.novel_claim_ratio) ?? '?' }})</p>
            <div class="mt-1 h-2 rounded-full bg-emerald-950/10 dark:bg-emerald-100/15"><div class="h-full rounded-full bg-[#245240] dark:bg-emerald-300" :style="bar(round.novel_claim_ratio)" /></div>
          </div>
        </div>
        <dl v-if="round.coverage" class="mt-4 flex flex-wrap gap-2 text-sm">
          <div v-for="(state, id) in round.coverage" :key="id"><dt class="inline font-mono">{{ id }}</dt> <dd class="inline"><Badge :tone="state === 'covered' ? 'good' : 'caution'">{{ state }}</Badge></dd></div>
        </dl>
        <ModelText v-if="round.summary" label="Orchestrator's round summary" class="mt-4 text-sm">{{ round.summary }}</ModelText>
        <p v-if="round.stop_basis" class="mt-3 text-sm"><span class="font-semibold">Stop basis:</span> {{ round.stop_basis }}</p>
        <p v-if="round.launches.length" class="mt-3 text-sm">
          <span class="font-semibold">Sub-agents in this round:</span> {{ round.launches.map((spawn) => spawn.subagent).join(', ') }}
        </p>
      </li>
    </ol>
  </template>
</template>
