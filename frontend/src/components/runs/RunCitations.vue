<script setup>
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import cytoscape from 'cytoscape'
import { getJson } from '../../api.js'
import AsyncState from '../ui/AsyncState.vue'
import Badge from '../ui/Badge.vue'
import IdentifierLink from '../ui/IdentifierLink.vue'
import EntryChips from './EntryChips.vue'

const props = defineProps({
  runId: { type: String, required: true },
  detail: { type: Object, required: true },
})
defineEmits(['show-entry'])

const graph = ref(null)
const loading = ref(false)
const error = ref('')
const mode = ref('explored')
const selectedKey = ref(null)
const container = ref(null)
const cy = shallowRef(null)
let observer = null

const entriesByIdentifier = computed(() => {
  const map = {}
  for (const entry of props.detail.ledger) (map[entry.identifier.toUpperCase()] ??= []).push(entry.id)
  return map
})

const model = computed(() => {
  if (!graph.value) return null
  const nodes = new Map(graph.value.nodes.map((node) => [node.key, { ...node, cites: 0, citedBy: 0 }]))
  for (const [citing, cited] of graph.value.edges) {
    for (const key of [citing, cited]) if (!nodes.has(key)) nodes.set(key, { key, cites: 0, citedBy: 0 })
    nodes.get(citing).cites += 1
    nodes.get(cited).citedBy += 1
  }
  for (const node of nodes.values()) {
    node.explored = Boolean(node.read || node.expanded?.length) // seeds are search results only
    node.entries = entriesByIdentifier.value[node.key.toUpperCase()] ?? []
  }
  return { nodes, edges: graph.value.edges }
})

// The full graph is mostly unexplored frontier. By default show the explored nodes and the
// works linked to at least two of them (shared references), which carry the structure.
const visible = computed(() => {
  if (!model.value) return null
  const { nodes, edges } = model.value
  let keep
  if (mode.value === 'all') {
    keep = new Set(nodes.keys())
  } else {
    keep = new Set([...nodes.values()].filter((node) => node.explored).map((node) => node.key))
    const links = {}
    for (const [citing, cited] of edges) {
      if (keep.has(citing) && !keep.has(cited)) links[cited] = (links[cited] ?? 0) + 1
      if (keep.has(cited) && !keep.has(citing)) links[citing] = (links[citing] ?? 0) + 1
    }
    for (const [key, count] of Object.entries(links)) if (count >= 2) keep.add(key)
  }
  return {
    nodes: [...keep].map((key) => nodes.get(key)),
    edges: edges.filter(([citing, cited]) => keep.has(citing) && keep.has(cited)),
  }
})
const selected = computed(() => (selectedKey.value ? model.value?.nodes.get(selectedKey.value) : null))
const ranked = computed(() =>
  model.value ? [...model.value.nodes.values()].sort((a, b) => b.citedBy + b.cites - (a.citedBy + a.cites)).slice(0, 15) : [],
)

function colors() {
  const dark = document.documentElement.dataset.theme === 'dark'
  return dark
    ? { read: '#6ee7b7', explored: '#059669', seed: '#2f6b55', other: '#4b5f56', edge: '#3d5249', text: '#e5f1e9', evidence: '#fbbf24' }
    : { read: '#245240', explored: '#10b981', seed: '#a7f3d0', other: '#c3cbc6', edge: '#d5ddd8', text: '#21372e', evidence: '#b45309' }
}

function style() {
  const c = colors()
  return [
    { selector: 'node', style: { 'background-color': c.other, width: 8, height: 8, label: '', 'font-size': 9, color: c.text } },
    { selector: 'node[?seed]', style: { 'background-color': c.seed, width: 11, height: 11 } },
    { selector: 'node[?explored]', style: { 'background-color': c.explored, width: 16, height: 16 } },
    { selector: 'node[?read]', style: { 'background-color': c.read, width: 22, height: 22, label: 'data(key)' } },
    { selector: 'node[?evidence]', style: { 'border-width': 3, 'border-color': c.evidence } },
    { selector: 'node:selected', style: { label: 'data(key)', 'border-width': 3, 'border-color': c.text } },
    { selector: 'edge', style: { width: 1, 'line-color': c.edge, 'target-arrow-color': c.edge, 'target-arrow-shape': 'triangle', 'arrow-scale': 0.6, 'curve-style': 'haystack' } },
  ]
}

function draw() {
  cy.value?.destroy()
  if (!visible.value || !container.value) return
  const elements = [
    ...visible.value.nodes.map((node) => ({
      data: { id: node.key, key: node.key, seed: Boolean(node.seed), read: Boolean(node.read), explored: node.explored, evidence: node.entries.length > 0 },
    })),
    ...visible.value.edges.map(([citing, cited], index) => ({ data: { id: `e${index}`, source: citing, target: cited } })),
  ]
  cy.value = cytoscape({
    container: container.value,
    elements,
    style: style(),
    layout: visible.value.nodes.length > 500
      ? { name: 'concentric', concentric: (node) => (node.data('read') ? 3 : node.data('explored') ? 2 : 1), levelWidth: () => 1, animate: false }
      : { name: 'cose', animate: false, nodeRepulsion: () => 8000, idealEdgeLength: () => 40 },
    wheelSensitivity: 0.3,
  })
  cy.value.on('tap', 'node', (event) => { selectedKey.value = event.target.id() })
}

async function load() {
  if (loading.value || graph.value) return
  loading.value = true
  error.value = ''
  try {
    graph.value = await getJson(`/api/runs/${encodeURIComponent(props.runId)}/graph`, 'Could not load the citation graph.')
  } catch (failure) {
    error.value = failure.message
  } finally {
    loading.value = false
  }
}

watch([visible, container], async () => { await nextTick(); draw() })
load()
observer = new MutationObserver(() => cy.value?.style(style()))
observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
onBeforeUnmount(() => { observer.disconnect(); cy.value?.destroy() })
</script>

<template>
  <p class="max-w-3xl text-sm text-emerald-950/70 dark:text-emerald-100/70">
    The citation graph the explorer built from OpenAlex and Europe PMC references and citations. Arrows point from the citing work to the cited one.
    Edges are only those fetched during the run (at most 50 per node and direction), so missing links are not evidence that a paper does not cite another.
  </p>
  <AsyncState :loading="loading" :error="error" :empty="!!graph && !graph.nodes.length" loading-text="Loading the citation graph…" empty-text="This run did not build a citation graph.">
    <div v-if="model" class="mt-4 flex flex-wrap items-center gap-4 text-sm">
      <fieldset class="flex flex-wrap gap-3">
        <legend class="sr-only">Nodes to show</legend>
        <label class="flex items-center gap-1.5"><input v-model="mode" type="radio" value="explored"> Read or expanded works, and works linked to two or more of them</label>
        <label class="flex items-center gap-1.5"><input v-model="mode" type="radio" value="all"> Everything ({{ model.nodes.size }} works)</label>
      </fieldset>
      <span aria-live="polite">{{ visible.nodes.length }} works, {{ visible.edges.length }} links shown</span>
    </div>
    <ul v-if="model" class="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs" aria-label="Legend">
      <li class="flex items-center gap-1.5"><span class="h-3 w-3 rounded-full bg-[#245240] dark:bg-emerald-300" />read by a sub-agent</li>
      <li class="flex items-center gap-1.5"><span class="h-3 w-3 rounded-full bg-emerald-500 dark:bg-emerald-600" />citations expanded</li>
      <li class="flex items-center gap-1.5"><span class="h-3 w-3 rounded-full bg-emerald-200 dark:bg-[#2f6b55]" />found by a search, not explored</li>
      <li class="flex items-center gap-1.5"><span class="h-3 w-3 rounded-full bg-[#c3cbc6] dark:bg-[#4b5f56]" />reached through citations only</li>
      <li class="flex items-center gap-1.5"><span class="h-3 w-3 rounded-full border-2 border-amber-700 dark:border-amber-400" />has verified evidence</li>
    </ul>
    <div class="mt-3 grid gap-4 lg:grid-cols-[1fr_20rem]">
      <div ref="container" class="h-[560px] rounded-xl border border-emerald-950/15 bg-white dark:border-emerald-100/20 dark:bg-[#182720]"
        role="img" aria-label="Citation graph. The table below lists the most connected works." />
      <aside class="rounded-xl border border-emerald-950/15 bg-white p-4 text-sm dark:border-emerald-100/20 dark:bg-[#182720]" aria-live="polite">
        <template v-if="selected">
          <IdentifierLink :identifier="selected.key" />
          <p class="mt-2 font-semibold">{{ selected.title ?? 'Title not retrieved' }}</p>
          <p class="mt-2 flex flex-wrap gap-1.5">
            <Badge v-if="selected.seed">found by a search</Badge>
            <Badge v-if="selected.read" tone="good">read</Badge>
            <Badge v-for="direction in selected.expanded ?? []" :key="direction">{{ direction }} expanded</Badge>
            <Badge v-if="!selected.explored">not explored</Badge>
          </p>
          <p class="mt-2">Cites {{ selected.cites }} · cited by {{ selected.citedBy }} (within this graph)</p>
          <p v-if="selected.depth != null" class="mt-1">Citation hops from a search result: {{ selected.depth }}</p>
          <EntryChips class="mt-3" :ids="selected.entries" label="Verified evidence" @show-entry="$emit('show-entry', $event)" />
        </template>
        <p v-else>Select a node to see the work, its links and any verified evidence from it.</p>
      </aside>
    </div>
    <section v-if="ranked.length" class="mt-6" aria-labelledby="ranked-heading">
      <h2 id="ranked-heading" class="font-serif text-2xl">Most connected works</h2>
      <div class="mt-3 overflow-x-auto rounded-xl border border-emerald-950/15 bg-white dark:border-emerald-100/20 dark:bg-[#182720]">
        <table class="w-full text-sm">
          <thead class="border-b border-emerald-950/15 text-left dark:border-emerald-100/20"><tr><th class="px-3 py-2">Work</th><th class="px-3 py-2">Cited by</th><th class="px-3 py-2">Cites</th><th class="px-3 py-2">Status</th></tr></thead>
          <tbody>
            <tr v-for="node in ranked" :key="node.key" class="border-b border-emerald-950/10 align-top last:border-0 dark:border-emerald-100/10">
              <td class="px-3 py-2"><IdentifierLink :identifier="node.key" /><p v-if="node.title" class="mt-1">{{ node.title }}</p></td>
              <td class="px-3 py-2">{{ node.citedBy }}</td>
              <td class="px-3 py-2">{{ node.cites }}</td>
              <td class="px-3 py-2">{{ node.read ? 'read' : node.explored ? 'expanded' : node.seed ? 'search result' : 'citation only' }}<span v-if="node.entries.length">, {{ node.entries.length }} evidence entries</span></td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </AsyncState>
</template>
