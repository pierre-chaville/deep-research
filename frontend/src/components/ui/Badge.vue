<script setup>
defineProps({ tone: { type: String, default: 'neutral' } })
const tones = {
  neutral: 'border-emerald-950/20 bg-emerald-950/5 dark:border-emerald-100/25 dark:bg-emerald-100/10',
  good: 'border-emerald-700/40 bg-emerald-100 text-emerald-950 dark:border-emerald-300/40 dark:bg-emerald-900/60 dark:text-emerald-50',
  caution: 'border-amber-700/40 bg-amber-50 text-amber-950 dark:border-amber-300/40 dark:bg-amber-950/60 dark:text-amber-100',
  bad: 'border-red-700/40 bg-red-50 text-red-950 dark:border-red-300/40 dark:bg-red-950/60 dark:text-red-100',
}
</script>

<template>
  <span class="inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-semibold" :class="tones[tone] ?? tones.neutral"><slot /></span>
</template>
