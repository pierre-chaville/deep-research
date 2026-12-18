<script setup>
defineProps({ fields: { type: Array, required: true } })
</script>

<template>
  <dl class="mt-2 overflow-hidden rounded-lg border border-emerald-950/15 divide-y divide-emerald-950/10 dark:border-emerald-100/20 dark:divide-emerald-100/15">
    <div v-for="field in fields" :key="field.label"
      class="grid grid-cols-[minmax(6rem,1fr)_minmax(0,2fr)] items-baseline gap-x-3 px-3 py-2 even:bg-emerald-950/[0.03] sm:grid-cols-[10rem_minmax(0,1fr)] dark:even:bg-emerald-100/5">
      <dt class="font-semibold">{{ field.label }}:</dt>
      <dd class="min-w-0 break-words">
        <span v-if="field.value != null">{{ field.value }}</span>
        <span v-else class="text-emerald-950/65 dark:text-emerald-100/70">Not reported</span>
        <a v-if="field.reference" :href="field.reference.url"
          :title="field.reference.locator"
          :aria-label="`Source for ${field.label}, ${field.reference.identifier}, ${field.reference.locator}`"
          class="ml-2 inline-block text-xs text-emerald-800 underline underline-offset-2 dark:text-emerald-300">
          Source
        </a>
      </dd>
    </div>
  </dl>
</template>
