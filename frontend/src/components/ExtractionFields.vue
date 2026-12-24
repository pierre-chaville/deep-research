<script setup>
defineProps({
  fields: { type: Array, required: true },
  // Shown for empty fields, e.g. "Not found in abstract": absence in what was read only.
  missingLabel: { type: String, required: true },
})

const basisLabels = { classified: 'Model label', structured: 'Registry field' }
</script>

<template>
  <dl class="mt-2 overflow-hidden rounded-lg border border-emerald-950/15 divide-y divide-emerald-950/10 dark:border-emerald-100/20 dark:divide-emerald-100/15">
    <div v-for="field in fields" :key="field.label"
      class="grid grid-cols-[minmax(6rem,1fr)_minmax(0,2fr)] items-baseline gap-x-3 px-3 py-2 even:bg-emerald-950/[0.03] sm:grid-cols-[10rem_minmax(0,1fr)] dark:even:bg-emerald-100/5">
      <dt class="font-semibold">{{ field.label }}:</dt>
      <dd class="min-w-0 break-words">
        <span v-if="field.value != null">{{ field.value }}</span>
        <span v-else class="text-emerald-950/65 dark:text-emerald-100/70">{{ missingLabel }}</span>
        <span v-if="field.value != null && basisLabels[field.reference?.basis]"
          class="ml-2 rounded bg-emerald-950/10 px-1.5 py-0.5 text-xs dark:bg-emerald-100/15"
          :title="field.reference.basis === 'classified' ? 'Vocabulary label chosen by the model for the quoted text' : 'Copied from a structured registry field'">
          {{ basisLabels[field.reference.basis] }}
        </span>
        <a v-if="field.reference" :href="field.reference.url"
          :title="field.reference.basis === 'structured' ? field.reference.locator : `${field.reference.locator}: “${field.reference.quote}”`"
          :aria-label="`Source for ${field.label}, ${field.reference.identifier}, ${field.reference.locator}`"
          class="ml-2 inline-block text-xs text-emerald-800 underline underline-offset-2 dark:text-emerald-300">
          Source
        </a>
      </dd>
    </div>
  </dl>
</template>
