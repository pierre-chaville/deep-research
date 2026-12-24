<script setup>
// Renders untrusted Markdown (model-written reports). Raw HTML is escaped (html: false) and
// markdown-it's link validation drops javascript: and similar URLs. Evidence markers such as
// [E12] or [E12, E13] become buttons that emit `cite`.
import { computed } from 'vue'
import MarkdownIt from 'markdown-it'

const props = defineProps({ source: { type: String, required: true } })
const emit = defineEmits(['cite'])
const markdown = new MarkdownIt({ html: false, linkify: true })
const defaultLink = markdown.renderer.rules.link_open ?? ((tokens, index, options, env, self) => self.renderToken(tokens, index, options))
markdown.renderer.rules.link_open = (tokens, index, options, env, self) => {
  tokens[index].attrSet('target', '_blank')
  tokens[index].attrSet('rel', 'noopener noreferrer')
  return defaultLink(tokens, index, options, env, self)
}

// Markers come single ([E3]) or grouped ([E3, E4]); the IDs match /E\d+/, so they are safe in HTML.
const cite = (id) => `<button type="button" class="cite" data-entry="${id}" aria-label="Show evidence ${id}">${id}</button>`
const html = computed(() =>
  markdown.render(props.source).replace(
    /\[(E\d+(?:\s*,\s*E\d+)*)\]/g,
    (_, ids) => `[${ids.split(/\s*,\s*/).map(cite).join(', ')}]`,
  ),
)

function onClick(event) {
  const target = event.target.closest('[data-entry]')
  if (target) emit('cite', target.dataset.entry)
}
</script>

<template>
  <!-- eslint-disable-next-line vue/no-v-html: escaped by markdown-it (html: false) -->
  <div class="markdown" @click="onClick" v-html="html" />
</template>
