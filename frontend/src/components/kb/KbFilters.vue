<script setup>
// One select per extraction vocabulary. The model is an object {dimension: value}; an empty
// value means no filter on that dimension.
import { dimensionLabels, vocabularyLabel } from '../../labels.js'
import { useVocabularies } from './vocabularies.js'

const props = defineProps({
  modelValue: { type: Object, required: true },
  idPrefix: { type: String, default: 'kb' },
})
const emit = defineEmits(['update:modelValue'])
const { vocabularies, error } = useVocabularies()

function update(name, value) {
  emit('update:modelValue', { ...props.modelValue, [name]: value })
}
</script>

<template>
  <fieldset>
    <legend class="text-sm font-semibold">Filters on the current extraction</legend>
    <p v-if="error" role="alert" class="mt-2 text-sm text-red-900 dark:text-red-200">{{ error }}</p>
    <div v-else-if="vocabularies" class="mt-2 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
      <div v-for="(values, name) in vocabularies" :key="name">
        <label :for="`${idPrefix}-${name}`" class="block text-sm">{{ dimensionLabels[name] ?? name }}</label>
        <select :id="`${idPrefix}-${name}`" :value="modelValue[name] ?? ''" @change="update(name, $event.target.value)"
          class="mt-1 w-full rounded-lg border border-emerald-950/30 bg-white px-3 py-2 dark:border-emerald-100/35 dark:bg-[#101a16]">
          <option value="">Any</option>
          <option v-for="value in values" :key="value" :value="value">{{ vocabularyLabel(name, value) }}</option>
        </select>
      </div>
    </div>
    <p v-else role="status" class="mt-2 text-sm">Loading filter values…</p>
  </fieldset>
</template>
