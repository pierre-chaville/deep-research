import { createRouter, createWebHistory } from 'vue-router'
import SearchView from './views/SearchView.vue'

const routes = [
  { path: '/', name: 'search', component: SearchView, meta: { title: 'Literature search' } },
  {
    path: '/runs',
    name: 'runs',
    component: () => import('./views/RunsView.vue'),
    meta: { title: 'Research runs' },
  },
  {
    path: '/runs/:runId',
    name: 'run',
    component: () => import('./views/RunView.vue'),
    props: true,
    meta: { title: 'Research run' },
  },
  { path: '/:unknown(.*)*', name: 'not-found', component: () => import('./views/NotFoundView.vue') },
]

const router = createRouter({ history: createWebHistory(), routes })

router.afterEach((to) => {
  document.title = to.meta.title ? `${to.meta.title} · Rett Research Assistant` : 'Rett Research Assistant'
})

export default router
