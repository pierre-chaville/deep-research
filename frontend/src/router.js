import { createRouter, createWebHistory } from 'vue-router'
import SearchView from './views/SearchView.vue'

const routes = [
  { path: '/', name: 'search', component: SearchView, meta: { title: 'Literature search' } },
  {
    path: '/kb',
    name: 'kb',
    component: () => import('./views/KbView.vue'),
    meta: { title: 'Knowledge base' },
  },
  {
    path: '/kb/compare',
    name: 'kb-compare',
    component: () => import('./views/KbCompareView.vue'),
    meta: { title: 'Compare studies' },
  },
  {
    path: '/kb/studies/:studyId(\\d+)',
    name: 'study',
    component: () => import('./views/StudyView.vue'),
    props: true,
    meta: { title: 'Study' },
  },
  {
    path: '/watch',
    name: 'watch',
    component: () => import('./views/WatchView.vue'),
    meta: { title: 'Weekly watch' },
  },
  {
    path: '/watch/:week(\\d{4}-W\\d{2})',
    name: 'watch-week',
    component: () => import('./views/WatchWeekView.vue'),
    props: true,
    meta: { title: 'Watch week' },
  },
  {
    path: '/eval',
    name: 'eval',
    component: () => import('./views/EvalView.vue'),
    meta: { title: 'Evaluation' },
  },
  {
    path: '/eval/:runId/:scenario([a-z0-9-]+)',
    name: 'eval-result',
    component: () => import('./views/EvalResultView.vue'),
    props: true,
    meta: { title: 'Evaluation' },
  },
  {
    path: '/runs',
    name: 'runs',
    component: () => import('./views/RunsView.vue'),
    meta: { title: 'Research runs' },
  },
  {
    path: '/runs/new',
    name: 'run-new',
    component: () => import('./views/LaunchRunView.vue'),
    meta: { title: 'Start a research run' },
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
  document.title = to.meta.title ? `${to.meta.title} · Genetic Disease Research Assistant` : 'Genetic Disease Research Assistant'
})

export default router
