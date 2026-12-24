<script setup>
// Evidence type labels: publication status (peer review is not implied by indexing), evidence
// basis (human, animal, cell) and design. Missing values say so instead of being guessed.
import Badge from './Badge.vue'
import { basisLabels, humanize, publicationLabels } from '../../labels.js'

defineProps({
  publicationStatus: { type: String, default: null },
  evidenceBasis: { type: String, default: null },
  studyDesign: { type: String, default: null },
})
</script>

<template>
  <span class="inline-flex flex-wrap gap-1.5">
    <Badge :tone="publicationStatus === 'preprint' ? 'caution' : 'neutral'">
      {{ publicationStatus ? (publicationLabels[publicationStatus] ?? humanize(publicationStatus)) : 'Publication status not reported' }}
    </Badge>
    <Badge v-if="evidenceBasis">{{ basisLabels[evidenceBasis] ?? humanize(evidenceBasis) }}</Badge>
    <Badge v-if="studyDesign">{{ humanize(studyDesign) }}</Badge>
  </span>
</template>
