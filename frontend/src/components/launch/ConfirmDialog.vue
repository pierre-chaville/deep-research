<script setup>
// A confirmation step before an action with outside consequences (spending, stopping a job).
import { Dialog, DialogPanel, DialogTitle } from '@headlessui/vue'

defineProps({
  open: { type: Boolean, required: true },
  title: { type: String, required: true },
  confirmLabel: { type: String, required: true },
  busy: { type: Boolean, default: false },
  error: { type: String, default: '' },
  danger: { type: Boolean, default: false },
})
const emit = defineEmits(['confirm', 'close'])
</script>

<template>
  <Dialog :open="open" class="relative z-50" @close="busy || emit('close')">
    <div class="fixed inset-0 bg-black/40" aria-hidden="true" />
    <div class="fixed inset-0 flex items-center justify-center overflow-y-auto p-4">
      <DialogPanel class="w-full max-w-xl rounded-xl border border-emerald-950/15 bg-white p-6 shadow-xl dark:border-emerald-100/20 dark:bg-[#182720]">
        <DialogTitle class="font-serif text-2xl">{{ title }}</DialogTitle>
        <div class="mt-3 text-sm leading-6"><slot /></div>
        <p v-if="error" role="alert" class="mt-4 rounded-lg bg-red-50 p-3 text-sm text-red-900 dark:bg-red-950 dark:text-red-200">{{ error }}</p>
        <div class="mt-6 flex flex-wrap justify-end gap-3">
          <button type="button" class="rounded-lg border border-emerald-950/25 px-4 py-2 text-sm font-semibold dark:border-emerald-100/25" :disabled="busy" @click="emit('close')">Cancel</button>
          <button type="button" class="rounded-lg px-4 py-2 text-sm font-semibold text-white disabled:opacity-60"
            :class="danger ? 'bg-red-800 hover:bg-red-900' : 'bg-[#245240] hover:bg-[#1b3f31]'" :disabled="busy" @click="emit('confirm')">
            {{ busy ? 'Working…' : confirmLabel }}
          </button>
        </div>
      </DialogPanel>
    </div>
  </Dialog>
</template>
