<script setup>
// Score a finished run against a scenario: local and deterministic, no model call.
import { onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { getJson, postJson } from '../../api.js'

const props = defineProps({ runId: { type: String, required: true }, disease: { type: String, required: true } })
const emit = defineEmits(['scored'])
const scenarios = ref([])
const scenario = ref('')
const loaded = ref(false)
const busy = ref(false)
const error = ref('')
const scored = ref(null)

onMounted(async () => {
  try {
    const { scenarios: all } = await getJson('/api/eval', 'Could not load the scenarios.')
    scenarios.value = all.filter((item) => item.disease === props.disease)
    scenario.value = scenarios.value[0]?.name ?? ''
    loaded.value = true
  } catch (failure) {
    error.value = failure.message
  }
})

async function score() {
  if (busy.value || !scenario.value) return
  busy.value = true
  error.value = ''
  try {
    scored.value = await postJson('/api/eval/score', { run_id: props.runId, scenario: scenario.value }, 'Could not score the run.')
    emit('scored')
  } catch (failure) {
    error.value = failure.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <form class="mt-4 flex flex-wrap items-end gap-3 text-sm" @submit.prevent="score">
    <div>
      <label :for="`scenario-${runId}`" class="block font-semibold">Score against</label>
      <select :id="`scenario-${runId}`" v-model="scenario" class="mt-1 rounded-lg border border-emerald-950/25 bg-white px-3 py-2 dark:border-emerald-100/25 dark:bg-[#10201a]">
        <option v-for="item in scenarios" :key="item.name" :value="item.name">{{ item.name }}</option>
      </select>
    </div>
    <button type="submit" class="rounded-lg border border-emerald-950/25 px-4 py-2 font-semibold disabled:opacity-60 dark:border-emerald-100/25" :disabled="busy || !scenario">
      {{ busy ? 'Scoring…' : 'Score this run' }}
    </button>
    <p class="w-full text-emerald-950/70 dark:text-emerald-100/70">Re-verifies the quotes and citations locally; no model call, no cost. Scoring again replaces the saved score for that scenario.</p>
    <p v-if="loaded && !scenarios.length" class="w-full">No scenario for this disease in <code class="font-mono">eval/scenarios/</code>.</p>
    <p v-if="error" role="alert" class="w-full text-red-900 dark:text-red-200">{{ error }}</p>
    <p v-if="scored" role="status" class="w-full">
      Scored: {{ scored.passed ? 'passed' : 'failed' }}.
      <RouterLink :to="`/eval/${runId}/${scored.scenario}`" class="underline underline-offset-4">Open the score</RouterLink>
    </p>
  </form>
</template>
