<script setup>
// Records the watch listed (new, updated, extracted): identifier, class, title and source.
import { RouterLink } from 'vue-router'
import Badge from '../ui/Badge.vue'
import IdentifierLink from '../ui/IdentifierLink.vue'
import { publicationLabels } from '../../labels.js'

defineProps({
  items: { type: Array, required: true },
  emptyText: { type: String, default: 'None.' },
  detailKey: { type: String, default: '' }, // a reason or error to show under each record
})
</script>

<template>
  <p v-if="!items.length" class="text-sm">{{ emptyText }}</p>
  <ul v-else class="space-y-2">
    <li v-for="item in items" :key="`${item.identifier}-${item.snapshot_id ?? item.run_id ?? ''}`" class="text-sm">
      <p class="flex flex-wrap items-center gap-2">
        <IdentifierLink :identifier="item.identifier" />
        <Badge v-if="item.publication_status" :tone="item.publication_status === 'preprint' ? 'caution' : 'neutral'">
          {{ publicationLabels[item.publication_status] ?? item.publication_status }}
        </Badge>
        <Badge v-else-if="item.publication_status === null" tone="caution">Unclassified</Badge>
        <span class="text-emerald-950/70 dark:text-emerald-100/70">{{ item.source }}</span>
        <span v-if="item.run_id" class="font-mono text-xs">extraction run {{ item.run_id }}</span>
      </p>
      <p class="mt-0.5">
        <RouterLink v-if="item.study_id" :to="`/kb/studies/${item.study_id}`" class="underline decoration-emerald-900/35 underline-offset-4 hover:decoration-current dark:decoration-emerald-200/50">
          {{ item.title ?? 'Title not stored' }}
        </RouterLink>
        <a v-else-if="item.url" :href="item.url" target="_blank" rel="noopener noreferrer" class="underline underline-offset-4">{{ item.title ?? 'Title not stored' }}</a>
        <span v-else>{{ item.title ?? 'Title not stored' }}</span>
      </p>
      <p v-if="detailKey && item[detailKey]" class="mt-0.5 text-emerald-950/70 dark:text-emerald-100/70">{{ item[detailKey] }}</p>
    </li>
  </ul>
</template>
