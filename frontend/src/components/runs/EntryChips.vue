<script setup>
// Evidence-ledger IDs as buttons that open the entry in the Evidence tab.
defineProps({
  ids: { type: Array, default: () => [] },
  label: { type: String, default: 'Evidence' },
})
defineEmits(['show-entry'])
</script>

<template>
  <div v-if="ids.length" class="flex flex-wrap items-center gap-1.5 text-sm">
    <span class="font-semibold">{{ label }}:</span>
    <button v-for="id in ids" :key="id" type="button"
      class="rounded border border-emerald-950/20 px-1.5 font-mono text-xs hover:bg-emerald-950/5 dark:border-emerald-100/25 dark:hover:bg-emerald-100/10"
      :aria-label="`Show evidence ${id}`" @click="$emit('show-entry', id)">{{ id }}</button>
  </div>
</template>
