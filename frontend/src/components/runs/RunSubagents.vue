<script setup>
import { computed } from 'vue'
import { Disclosure, DisclosureButton, DisclosurePanel } from '@headlessui/vue'
import Badge from '../ui/Badge.vue'
import ModelText from '../ui/ModelText.vue'
import NoteReport from './NoteReport.vue'
import { formatDate, formatDuration, humanize } from '../../labels.js'

const props = defineProps({ detail: { type: Object, required: true } })
defineEmits(['show-entry'])

const roles = {
  'deep-reader': { label: 'Deep reader', bar: 'bg-[#245240] dark:bg-emerald-300', job: 'Searches and reads sources, records verified quotes.' },
  'citation-explorer': { label: 'Citation explorer', bar: 'bg-emerald-500 dark:bg-emerald-500', job: 'Walks the citation graph and proposes seminal papers.' },
  critic: { label: 'Critic', bar: 'bg-amber-600 dark:bg-amber-400', job: 'Looks for contradicting, null or non-replicating evidence.' },
  analogist: { label: 'Analogist', bar: 'bg-emerald-800 dark:bg-emerald-700', job: 'Looks for evidence in related conditions or models.' },
}
const role = (name) => roles[name] ?? { label: humanize(name), bar: 'bg-emerald-950/40 dark:bg-emerald-100/40', job: '' }
const statusTone = { accepted: 'good', rejected: 'bad', refused: 'caution', failed: 'bad' }
const notesByName = computed(() => Object.fromEntries(props.detail.notes.map((note) => [note.name, note])))
const seconds = (spawn) => (new Date(spawn.finished_at) - new Date(spawn.started_at)) / 1000

const timeline = computed(() => {
  const spawns = props.detail.spawns
  if (!spawns.length) return null
  const start = Math.min(...spawns.map((spawn) => new Date(spawn.started_at).getTime()))
  const end = Math.max(...spawns.map((spawn) => new Date(spawn.finished_at).getTime()))
  const span = Math.max(1, end - start)
  const rows = [...spawns]
    .sort((a, b) => new Date(a.started_at) - new Date(b.started_at))
    .map((spawn, index) => ({
      key: index,
      spawn,
      left: `${((new Date(spawn.started_at) - start) / span) * 100}%`,
      width: `${Math.max(0.6, ((new Date(spawn.finished_at) - new Date(spawn.started_at)) / span) * 100)}%`,
    }))
  return { rows, total: span / 1000 }
})
const cards = computed(() => {
  if (props.detail.spawns.length) {
    return props.detail.spawns.map((spawn, index) => ({ key: `s${index}`, spawn, note: notesByName.value[spawn.note] }))
  }
  return props.detail.notes.map((note) => ({ key: note.name, spawn: null, note }))
})
</script>

<template>
  <p class="max-w-3xl text-sm text-emerald-950/70 dark:text-emerald-100/70">
    The orchestrator launches each sub-agent with a task. Each one returns a structured report, which is checked by code: a report citing unknown evidence, checks or searches is rejected.
    A launch can also be refused before it starts, for example when the plan was not revised after a round, or the budget is spent.
  </p>
  <dl class="mt-4 grid gap-2 text-sm sm:grid-cols-2">
    <div v-for="(item, name) in roles" :key="name" class="flex items-start gap-2">
      <span class="mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full" :class="item.bar" aria-hidden="true" />
      <div><dt class="inline font-semibold">{{ item.label }}:</dt> <dd class="inline">{{ item.job }}</dd></div>
    </div>
  </dl>

  <section v-if="timeline" class="mt-6 rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]" aria-labelledby="timeline-heading">
    <h2 id="timeline-heading" class="font-serif text-2xl">Timeline</h2>
    <p class="mt-1 text-sm">{{ timeline.rows.length }} launches over {{ formatDuration(timeline.total) }}. Overlapping bars ran in parallel.</p>
    <ol class="mt-4 space-y-1.5">
      <li v-for="row in timeline.rows" :key="row.key" class="grid grid-cols-[9rem_1fr] items-center gap-3 text-xs sm:grid-cols-[12rem_1fr]">
        <span class="truncate">{{ role(row.spawn.subagent).label }} · round {{ row.spawn.wave }}</span>
        <span class="relative h-4 rounded bg-emerald-950/5 dark:bg-emerald-100/10">
          <span class="absolute top-0 h-4 rounded" :class="[role(row.spawn.subagent).bar, row.spawn.status === 'accepted' ? '' : 'opacity-50 outline-2 outline-dashed outline-red-700 dark:outline-red-300']"
            :style="{ left: row.left, width: row.width }" :title="`${row.spawn.status}, ${formatDuration(seconds(row.spawn))}`" />
          <span class="sr-only">{{ row.spawn.status }}, {{ formatDuration(seconds(row.spawn)) }}</span>
        </span>
      </li>
    </ol>
  </section>
  <p v-else class="mt-6 rounded-lg bg-amber-50 p-4 text-sm text-amber-950 dark:bg-amber-950/60 dark:text-amber-100" role="status">
    Launch times were not recorded for this run: it predates the launch log (<code class="font-mono">spawns.jsonl</code>). The reports the sub-agents returned are listed below.
  </p>

  <ul class="mt-6 space-y-4">
    <li v-for="card in cards" :key="card.key" class="rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]">
      <div class="flex flex-wrap items-center gap-2 text-sm">
        <span class="h-2.5 w-2.5 rounded-full" :class="role(card.spawn?.subagent ?? card.note.subagent).bar" aria-hidden="true" />
        <h3 class="text-lg font-semibold">{{ role(card.spawn?.subagent ?? card.note.subagent).label }}<span v-if="card.note"> #{{ card.note.number }}</span></h3>
        <template v-if="card.spawn">
          <Badge :tone="statusTone[card.spawn.status]">{{ card.spawn.status }}</Badge>
          <span>round {{ card.spawn.wave }} · {{ formatDate(card.spawn.started_at) }} · {{ formatDuration(seconds(card.spawn)) }}</span>
        </template>
      </div>
      <ModelText v-if="card.spawn?.description" label="Task given by the orchestrator" class="mt-3 text-sm">{{ card.spawn.description }}</ModelText>
      <p v-if="card.spawn?.reason" class="mt-3 text-sm text-red-900 dark:text-red-200"><span class="font-semibold">Why:</span> {{ card.spawn.reason }}</p>
      <Disclosure v-if="card.note" v-slot="{ open }" :default-open="!card.spawn">
        <DisclosureButton class="mt-3 text-sm font-semibold text-emerald-800 dark:text-emerald-300">{{ open ? 'Hide' : 'Show' }} the report it returned</DisclosureButton>
        <DisclosurePanel class="mt-3">
          <NoteReport v-if="card.note.report" :report="card.note.report" @show-entry="$emit('show-entry', $event)" />
          <ModelText v-else label="Report as stored (could not be read as JSON)"><pre class="whitespace-pre-wrap text-xs">{{ card.note.text }}</pre></ModelText>
        </DisclosurePanel>
      </Disclosure>
    </li>
  </ul>
</template>
