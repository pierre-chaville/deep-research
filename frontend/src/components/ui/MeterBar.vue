<script setup>
import { computed } from 'vue'

const props = defineProps({
  label: { type: String, required: true },
  fraction: { type: Number, default: null },
  detail: { type: String, default: '' },
})
const width = computed(() => `${Math.min(100, Math.max(0, (props.fraction ?? 0) * 100))}%`)
const tone = computed(() => {
  if (props.fraction == null) return 'bg-emerald-950/20 dark:bg-emerald-100/20'
  if (props.fraction >= 1) return 'bg-red-700 dark:bg-red-400'
  if (props.fraction >= 0.8) return 'bg-amber-600 dark:bg-amber-400'
  return 'bg-[#245240] dark:bg-emerald-300'
})
</script>

<template>
  <div>
    <div class="flex justify-between gap-2 text-sm">
      <span class="font-semibold">{{ label }}</span>
      <span>{{ fraction == null ? 'Not recorded' : `${Math.round(fraction * 100)} %` }}<span v-if="detail" class="text-emerald-950/65 dark:text-emerald-100/65"> · {{ detail }}</span></span>
    </div>
    <div class="mt-1 h-2 overflow-hidden rounded-full bg-emerald-950/10 dark:bg-emerald-100/15" role="meter"
      :aria-label="label" aria-valuemin="0" aria-valuemax="100" :aria-valuenow="fraction == null ? undefined : Math.round(fraction * 100)">
      <div class="h-full rounded-full" :class="tone" :style="{ width }" />
    </div>
  </div>
</template>
