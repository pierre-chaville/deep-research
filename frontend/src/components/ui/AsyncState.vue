<script setup>
// Loading, error and empty states for an async section; the slot shows the loaded content.
defineProps({
  loading: { type: Boolean, default: false },
  error: { type: String, default: '' },
  empty: { type: Boolean, default: false },
  loadingText: { type: String, default: 'Loading…' },
  emptyText: { type: String, default: 'Nothing to show.' },
})
</script>

<template>
  <p v-if="error" role="alert" class="rounded-lg bg-red-50 p-4 text-red-900 dark:bg-red-950 dark:text-red-200">{{ error }}</p>
  <p v-else-if="loading" role="status" class="py-4 text-emerald-950/75 dark:text-emerald-100/80">{{ loadingText }}</p>
  <p v-else-if="empty" role="status" class="py-4 text-emerald-950/75 dark:text-emerald-100/80">{{ emptyText }}</p>
  <slot v-else />
</template>
