<script setup>
import { computed } from 'vue'
import { identifierUrl } from '../../labels.js'

const props = defineProps({
  identifier: { type: String, required: true },
  url: { type: String, default: '' },
})
const href = computed(() => props.url || identifierUrl(props.identifier))
</script>

<template>
  <a v-if="href" :href="href" target="_blank" rel="noopener noreferrer"
    class="font-mono text-sm underline decoration-emerald-900/35 underline-offset-4 hover:decoration-current dark:decoration-emerald-200/50">{{ identifier }}</a>
  <span v-else class="font-mono text-sm">{{ identifier }}</span>
</template>
