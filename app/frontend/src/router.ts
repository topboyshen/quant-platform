import { nextTick, ref } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'
import { auth } from './api/client'
import Layout from './views/Layout.vue'
import Login from './views/Login.vue'
import { researchRoutes } from './views/research/pages'

const tools = () => import('./views/ToolLayout.vue')

export const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    { path: '/login', name: 'login', component: Login, meta: { public: true } },
    {
      path: '/', component: Layout, children: [
        { path: '', redirect: { name: 'research-decision' } },
        { path: 'overview', name: 'overview', component: () => import('./views/Overview.vue') },
        { path: 'more', name: 'more', component: () => import('./views/Directory.vue') },
        {
          path: 'market', component: tools, props: { section: 'market' }, children: [
            { path: '', name: 'market', props: r => ({ job: r.query.job }), component: () => import('./views/market/Health.vue') },
            { path: 'instruments', name: 'market-instruments', component: () => import('./views/market/Instruments.vue') },
            { path: 'calendar', name: 'market-calendar', component: () => import('./views/market/Calendar.vue') },
            { path: 'index-close', name: 'market-indexclose', component: () => import('./views/market/IndexClose.vue') },
            { path: 'coverage', name: 'market-coverage', component: () => import('./views/market/MarketCoverage.vue') },
            { path: 'imports', name: 'market-imports', component: () => import('./views/market/Imports.vue') },
          ],
        },
        {
          path: 'research', component: () => import('./views/research/ResearchLayout.vue'), children: researchRoutes,
        },
        {
          path: 'signals', component: tools, props: { section: 'signals' }, children: [
            { path: '', name: 'signals-runs', props: r => ({ evidenceRun: r.query.run }), component: () => import('./views/signals/Runs.vue') },
            { path: 'pool', name: 'signals-pool', component: () => import('./views/signals/EtfPool.vue') },
            { path: 'trends', name: 'signals-trends', component: () => import('./views/signals/Trends.vue') },
            { path: 'outcomes', name: 'signals-outcomes', component: () => import('./views/signals/Outcomes.vue') },
            { path: 'shadow', name: 'signals-shadow', component: () => import('./views/signals/Shadow.vue') },
            { path: 'rule-shadow', name: 'signals-rule-shadow', component: () => import('./views/signals/RuleShadow.vue') },
            { path: 'rotation-shadow', name: 'signals-rotation-shadow', component: () => import('./views/signals/RotationShadow.vue') },
            { path: 'strategy', name: 'signals-strategy', component: () => import('./views/signals/StrategyCompare.vue') },
          ],
        },
        {
          path: 'reports', component: tools, props: { section: 'reports' }, children: [
            { path: '', name: 'reports-center', component: () => import('./views/reports/Center.vue') },
            { path: 'deliveries', name: 'reports-deliveries', component: () => import('./views/reports/Deliveries.vue') },
          ],
        },
        { path: 'settings', name: 'settings', component: () => import('./views/Settings.vue') },
        {
          path: 'ops', component: tools, props: { section: 'ops' }, children: [
            { path: '', name: 'ops', component: () => import('./views/Ops.vue') },
            { path: 'monitors', name: 'ops-monitors', component: () => import('./views/Monitors.vue') },
            { path: 'tasks', name: 'ops-tasks', component: () => import('./views/Tasks.vue') },
            { path: 'alerts', name: 'ops-alerts', component: () => import('./views/Alerts.vue') },
            { path: 'compare', name: 'ops-compare', component: () => import('./views/Compare.vue') },
            { path: 'services', name: 'ops-services', component: () => import('./views/Services.vue') },
            { path: 'coverage', name: 'ops-coverage', component: () => import('./views/Coverage.vue') },
            { path: 'tokens', name: 'ops-tokens', component: () => import('./views/Tokens.vue') },
          ],
        },
      ],
    },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})

let authed: boolean | null = null
export const sessionName = ref('')
export function setAuthed(v: boolean | null, name = '') {
  authed = v
  sessionName.value = v ? name : ''
}

// Phone tab strips scroll horizontally (styles.css); keep the active tab in view
// on every route change, including direct links into a later tab.
router.afterEach(() => {
  nextTick(() => requestAnimationFrame(() => {
    document.querySelector('.n-tabs-tab--active')
      ?.scrollIntoView({ inline: 'center', block: 'nearest' })
  }))
})

router.beforeEach(async (to) => {
  if (to.meta.public) return true
  if (authed === null) {
    try { setAuthed(true, (await auth.me()).name) } catch { setAuthed(false) }
  }
  return authed ? true : { name: 'login', query: { redirect: to.fullPath } }
})
