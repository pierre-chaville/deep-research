<script setup>
// A sub-agent's structured report. Its shape depends on the role (reader, explorer, critic,
// analogist), so fields are rendered generically; IDs of ledger entries become buttons.
import { computed } from 'vue'
import IdentifierLink from '../ui/IdentifierLink.vue'
import ModelText from '../ui/ModelText.vue'
import EntryChips from './EntryChips.vue'
import { humanize } from '../../labels.js'

const props = defineProps({ report: { type: Object, required: true } })
defineEmits(['show-entry'])
const ID_LISTS = new Set(['sub_question_ids', 'check_ids', 'search_ids', 'entry_ids'])
// Keys whose value reads on its own next to the ID it describes.
const PLAIN = new Set(['statement', 'reason', 'text', 'summary'])
const fields = computed(() => Object.entries(props.report).filter(([key, value]) => !ID_LISTS.has(key) && value != null && !(Array.isArray(value) && !value.length)))
const isIdentifier = (value) => typeof value === 'string' && /^(PMID|DOI|PMCID|OPENALEX|EU-CT):|^NCT\d{8}$/.test(value)
</script>

<template>
  <div class="space-y-3 text-sm">
    <div class="flex flex-wrap gap-x-5 gap-y-1">
      <p v-if="report.sub_question_ids?.length"><span class="font-semibold">Sub-questions:</span> {{ report.sub_question_ids.join(', ') }}</p>
      <p v-if="report.check_ids?.length"><span class="font-semibold">Checks:</span> <span class="font-mono">{{ report.check_ids.join(', ') }}</span></p>
      <p v-if="report.search_ids?.length"><span class="font-semibold">Searches:</span> <span class="font-mono">{{ report.search_ids.join(', ') }}</span></p>
    </div>
    <EntryChips :ids="report.entry_ids ?? []" label="Evidence entries" @show-entry="$emit('show-entry', $event)" />
    <ModelText label="Sub-agent report (model-written)">
      <dl class="space-y-3">
        <div v-for="[key, value] in fields" :key="key">
          <dt class="font-semibold">{{ humanize(key) }}</dt>
          <dd class="mt-1">
            <ul v-if="Array.isArray(value)" class="list-disc space-y-1 pl-5">
              <li v-for="(item, index) in value" :key="index">
                <template v-if="item && typeof item === 'object'">
                  <template v-for="(inner, innerKey) in item" :key="innerKey">
                    <button v-if="innerKey === 'entry_id'" type="button" class="mr-2 rounded border border-emerald-950/20 px-1 font-mono text-xs dark:border-emerald-100/25" :aria-label="`Show evidence ${inner}`" @click="$emit('show-entry', inner)">{{ inner }}</button>
                    <IdentifierLink v-else-if="isIdentifier(inner)" :identifier="inner" class="mr-2" />
                    <span v-else-if="PLAIN.has(innerKey)" class="mr-2">{{ inner }}</span>
                    <span v-else class="mr-2"><span class="opacity-70">{{ humanize(innerKey) }}:</span> {{ inner }}</span>
                  </template>
                </template>
                <IdentifierLink v-else-if="isIdentifier(item)" :identifier="item" />
                <span v-else>{{ item }}</span>
              </li>
            </ul>
            <span v-else class="whitespace-pre-line">{{ value }}</span>
          </dd>
        </div>
      </dl>
    </ModelText>
  </div>
</template>
