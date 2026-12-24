<script setup>
import { RouterLink } from 'vue-router'
import Badge from '../ui/Badge.vue'
import EvidenceBadges from '../ui/EvidenceBadges.vue'
import IdentifierLink from '../ui/IdentifierLink.vue'
import { humanize } from '../../labels.js'

defineProps({ hit: { type: Object, required: true } })
// Stored abstracts can carry inline markup (<h4>, <i>); show the snippet as plain text.
const plain = (text) =>
  text
    .replace(/<\/?(?:i|b|em|strong|sup|sub|u)>/gi, '')
    .replace(/<\/?[a-z][a-z0-9]*>/gi, ' ')
    .replace(/\s+/g, ' ')
    .trim()
const prefixes = { pmid: 'PMID:', doi: 'DOI:', trial_id: '' }
</script>

<template>
  <li class="rounded-xl border border-emerald-950/15 bg-white p-5 dark:border-emerald-100/20 dark:bg-[#182720]">
    <div class="flex flex-wrap items-center gap-2 text-sm">
      <IdentifierLink v-for="(value, scheme) in hit.identifiers" :key="scheme" :identifier="`${prefixes[scheme] ?? ''}${value}`" />
      <template v-if="Object.keys(hit.labels).length">
        <EvidenceBadges :publication-status="hit.labels.publication_status" :evidence-basis="hit.labels.evidence_basis" :study-design="hit.labels.study_design" />
        <Badge v-if="hit.labels.age_group">{{ humanize(hit.labels.age_group) }}</Badge>
      </template>
      <Badge v-else tone="caution">Not extracted yet</Badge>
      <Badge v-for="method in hit.matched_by" :key="method">matched by {{ method === 'text' ? 'text' : 'meaning' }}</Badge>
    </div>
    <h3 class="mt-2 text-lg font-semibold">
      <RouterLink :to="`/kb/studies/${hit.study_id}`" class="underline decoration-emerald-900/35 underline-offset-4 hover:decoration-current dark:decoration-emerald-200/50">
        {{ hit.title ?? 'Title not stored' }}
      </RouterLink>
    </h3>
    <p v-if="hit.snippet" class="mt-2 text-sm leading-6">
      <span class="font-semibold">Best-matching stored text<span v-if="hit.locator"> ({{ hit.locator }})</span>:</span> {{ plain(hit.snippet) }}
    </p>
  </li>
</template>
