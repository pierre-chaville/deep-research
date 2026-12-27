<script setup>
import { useDiseases } from './useDiseases.js'

defineProps({
  id: { type: String, required: true },
  allowAll: { type: Boolean, default: false }, // offers "All diseases", as ''
  label: { type: String, default: 'Disease' },
})
const model = defineModel({ type: String, required: true })
const { diseases, error } = useDiseases()
</script>

<template>
  <div>
    <label :for="id" class="block font-semibold">{{ label }}</label>
    <select :id="id" v-model="model" :disabled="!diseases.length"
      class="mt-1 max-w-full rounded-lg border border-emerald-950/30 bg-white px-3 py-2 dark:border-emerald-100/35 dark:bg-[#101a16]">
      <option v-if="allowAll" value="">All diseases</option>
      <option v-for="item in diseases" :key="item.id" :value="item.id">{{ item.name }}</option>
    </select>
    <p v-if="error" role="alert" class="mt-1 text-sm text-red-900 dark:text-red-200">{{ error }}</p>
  </div>
</template>
