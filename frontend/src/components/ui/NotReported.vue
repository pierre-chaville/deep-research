<script setup>
defineProps({ text: { type: String, default: 'Not reported' } })
</script>

<template>
  <span class="italic text-emerald-950/60 dark:text-emerald-100/60">{{ text }}</span>
</template>
