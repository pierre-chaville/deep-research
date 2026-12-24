<script setup>
// Registry versions stored by the weekly watch and the typed changes between them.
import { computed } from 'vue'
import Badge from '../ui/Badge.vue'
import { formatDate, humanize } from '../../labels.js'

const props = defineProps({ trial: { type: Object, required: true } })
const changesByVersion = computed(() => {
  const groups = {}
  for (const change of props.trial.changes) (groups[change.to_version] ??= []).push(change)
  return groups
})
const show = (value) => (value == null ? 'not stated' : typeof value === 'object' ? JSON.stringify(value) : String(value))
</script>

<template>
  <ol class="space-y-4 border-l-2 border-emerald-950/15 pl-5 dark:border-emerald-100/20">
    <li v-for="(version, index) in trial.versions" :key="version.id" class="relative">
      <span class="absolute -left-[1.72rem] top-1 h-3 w-3 rounded-full bg-[#245240] dark:bg-emerald-300" aria-hidden="true" />
      <p class="text-sm font-semibold">
        Version {{ version.id }} · first seen {{ formatDate(version.observed_at) }} (watch week {{ version.observed_week }})
      </p>
      <p class="text-sm text-emerald-950/70 dark:text-emerald-100/70">
        Status {{ humanize(version.fields.overall_status) ?? 'not stated' }} · phases {{ version.fields.phases?.join(', ') || 'not stated' }}
        · registry last updated {{ version.last_update_posted ?? 'not stated' }} · last seen {{ formatDate(version.last_observed_at) }}
      </p>
      <p v-if="index === 0" class="mt-1 text-sm">First stored version: nothing to compare.</p>
      <ul v-if="changesByVersion[version.id]" class="mt-2 space-y-2">
        <li v-for="change in changesByVersion[version.id]" :key="change.id" class="rounded-lg border border-emerald-950/15 p-3 text-sm dark:border-emerald-100/20">
          <p class="flex flex-wrap items-center gap-2"><Badge>{{ humanize(change.change_type) }}</Badge> <span>{{ change.summary }}</span></p>
          <p class="mt-1 text-xs text-emerald-950/70 dark:text-emerald-100/70">
            Registry field <code class="font-mono">{{ change.locator }}</code>: {{ show(change.old_value) }} → {{ show(change.new_value) }} · versions {{ change.from_version }} → {{ change.to_version }} · detected {{ change.detected_week }}
          </p>
        </li>
      </ul>
    </li>
  </ol>
</template>
