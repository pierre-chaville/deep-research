<script setup>
// Wraps text a model wrote (summaries, rationales, hypotheses, task descriptions) so it is
// never mistaken for quoted source evidence.
defineProps({
  label: { type: String, default: 'Model-written' },
  inline: { type: Boolean, default: false },
})
</script>

<template>
  <span v-if="inline" class="italic"><slot /></span>
  <div v-else class="rounded-lg border border-dashed border-emerald-950/30 px-4 py-3 dark:border-emerald-100/30">
    <p class="text-xs font-semibold uppercase tracking-wide text-emerald-950/60 dark:text-emerald-100/60">{{ label }}</p>
    <div class="mt-1 leading-6"><slot /></div>
  </div>
</template>
