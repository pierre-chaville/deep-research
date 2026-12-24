<script setup>
import { ref, watch } from 'vue'
import { getJson } from '../../api.js'
import AsyncState from '../ui/AsyncState.vue'
import MarkdownView from '../ui/MarkdownView.vue'

const props = defineProps({
  runId: { type: String, required: true },
  version: { type: Number, default: 0 }, // last write time: reload when the run changes
})
defineEmits(['show-entry'])
const markdown = ref(null)
const loading = ref(false)
const error = ref('')
const loaded = ref(false)

async function load() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  try {
    markdown.value = (await getJson(`/api/runs/${encodeURIComponent(props.runId)}/report`, 'Could not load the report.')).markdown
    loaded.value = true
  } catch (failure) {
    error.value = failure.message
  } finally {
    loading.value = false
  }
}
watch(() => [props.runId, props.version], load, { immediate: true })
</script>

<template>
  <AsyncState :loading="loading && !loaded" :error="error" :empty="loaded && !markdown"
    loading-text="Loading the report…" empty-text="This run has not written its report yet.">
    <div class="rounded-lg bg-amber-50 p-4 text-sm text-amber-950 dark:bg-amber-950/60 dark:text-amber-100">
      <p class="font-semibold">Model-written research report</p>
      <p class="mt-1">The prose is the orchestrator's synthesis and interpretation. Markers such as [E12] link to the verified quotes in the evidence ledger.
        Code rendered the References, What was searched and Run sections from the stored records. Not clinical advice.</p>
    </div>
    <article class="mt-6 rounded-xl border border-emerald-950/15 bg-white p-5 sm:p-8 dark:border-emerald-100/20 dark:bg-[#182720]">
      <MarkdownView :source="markdown" @cite="$emit('show-entry', $event)" />
    </article>
  </AsyncState>
</template>
