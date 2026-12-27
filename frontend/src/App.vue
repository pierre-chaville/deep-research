<script setup>
import { ref } from 'vue'
import { RouterLink, RouterView, useRoute } from 'vue-router'

const route = useRoute()
// A section stays highlighted on its sub-pages (/kb/compare, /runs/<id>).
const isCurrent = (to) => (to === '/' ? route.path === '/' : route.path === to || route.path.startsWith(`${to}/`))
const darkMode = ref(document.documentElement.dataset.theme === 'dark')
const links = [
  { to: '/', label: 'Literature search' },
  { to: '/kb', label: 'Knowledge base' },
  { to: '/watch', label: 'Weekly watch' },
  { to: '/runs', label: 'Research runs' },
  { to: '/eval', label: 'Evaluation' },
]

function toggleTheme() {
  darkMode.value = !darkMode.value
  const theme = darkMode.value ? 'dark' : 'light'
  document.documentElement.dataset.theme = theme
  try {
    localStorage.setItem('gene-research-theme', theme)
  } catch {
    // Keep the theme active for this page when storage is unavailable.
  }
}
</script>

<template>
  <header class="border-b border-emerald-950/15 dark:border-emerald-100/20">
    <div class="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-6 py-4">
      <div class="flex flex-wrap items-center gap-x-6 gap-y-2">
        <RouterLink to="/" class="font-semibold">Genetic Disease Research Assistant</RouterLink>
        <nav aria-label="Main">
          <ul class="flex flex-wrap gap-1">
            <li v-for="link in links" :key="link.to">
              <RouterLink :to="link.to" custom v-slot="{ href, navigate }">
                <a :href="href" @click="navigate"
                  :aria-current="isCurrent(link.to) ? 'page' : undefined"
                  class="block rounded-lg px-3 py-2 text-sm font-semibold hover:bg-emerald-950/5 dark:hover:bg-emerald-100/10"
                  :class="isCurrent(link.to) ? 'bg-emerald-950/10 dark:bg-emerald-100/15' : 'text-emerald-950/75 dark:text-emerald-100/80'">
                  {{ link.label }}
                </a>
              </RouterLink>
            </li>
          </ul>
        </nav>
      </div>
      <button type="button"
        class="shrink-0 rounded-lg border border-emerald-950/25 px-3 py-2 text-sm font-semibold hover:bg-emerald-950/5 dark:border-emerald-100/30 dark:hover:bg-emerald-100/10"
        @click="toggleTheme">
        {{ darkMode ? 'Light theme' : 'Dark theme' }}
      </button>
    </div>
  </header>
  <RouterView />
  <footer class="mx-auto max-w-6xl px-6 pb-10 text-sm text-emerald-950/65 dark:text-emerald-100/65">
    Research assistance, not clinical advice. Model-written text is labelled as such.
  </footer>
</template>
