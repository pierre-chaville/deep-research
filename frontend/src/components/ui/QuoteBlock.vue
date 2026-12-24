<script setup>
// A verbatim excerpt verified against the stored source text.
defineProps({
  quote: { type: String, required: true },
  locator: { type: String, default: '' },
  verification: { type: String, default: '' },
})
</script>

<template>
  <figure class="rounded-r-lg border-l-4 border-[#245240] bg-emerald-50 px-4 py-3 dark:border-emerald-300 dark:bg-emerald-950/50">
    <blockquote class="font-serif leading-7">“{{ quote }}”</blockquote>
    <figcaption class="mt-2 text-xs text-emerald-950/70 dark:text-emerald-100/70">
      Verbatim excerpt<span v-if="locator">, {{ locator }}</span><span v-if="verification">; quote match: {{ verification }}</span>
    </figcaption>
  </figure>
</template>
