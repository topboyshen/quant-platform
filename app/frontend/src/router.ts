import { nextTick } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'
import { auth } from './api/client'
import Layout from './views/Layout.vue'
import Login from './views/Login.vue'

// Route-level code splitting: every page (and ECharts) is a lazy chunk.

export const NAV = [
  { path: '/', name: 'overview', label: '总览' },
  { path: '/market', name: 'market', label: '行情' },
  { path: '/research', name: 'research', label: '研究' },
  { path: '/signals', name: 'signals', label: '信号' },
  { path: '/reports', name: 'reports', label: '报告' },
  { path: '/ops', name: 'ops', label: '运维' },
  { path: '/settings', name: 'settings', label: '设置' },
]

export const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    { path: '/login', name: 'login', component: Login, meta: { public: true } },
    {
      path: '/', component: Layout, children: [
        { path: '', name: 'overview', component: () => import('./views/Overview.vue') },
        {
          path: 'market', component: () => import('./views/market/MarketLayout.vue'), children: [
            { path: '', name: 'market', props: r => ({ job: r.query.job }), component: () => import('./views/market/Health.vue') },
            { path: 'instruments', name: 'market-instruments', component: () => import('./views/market/Instruments.vue') },
            { path: 'calendar', name: 'market-calendar', component: () => import('./views/market/Calendar.vue') },
            { path: 'index-close', name: 'market-indexclose', component: () => import('./views/market/IndexClose.vue') },
            { path: 'coverage', name: 'market-coverage', component: () => import('./views/market/MarketCoverage.vue') },
            { path: 'imports', name: 'market-imports', component: () => import('./views/market/Imports.vue') },
          ],
        },
        {
          path: 'research', component: () => import('./views/research/ResearchLayout.vue'), children: [
            { path: '', name: 'research-backtests', component: () => import('./views/research/Backtests.vue') },
            { path: 'next', name: 'research-next', component: () => import('./views/research/NextSession.vue') },
            { path: 'ledger', name: 'research-ledger', component: () => import('./views/research/SignalLedger.vue') },
            { path: 'results', name: 'research-results', component: () => import('./views/research/ResultsOverview.vue') },
            { path: 'combined', name: 'research-combined', component: () => import('./views/research/CombinedPlan.vue') },
            { path: 'account', name: 'research-account', component: () => import('./views/research/PersonalAccount.vue') },
            { path: 'sources', name: 'research-sources', component: () => import('./views/research/ReturnSources.vue') },
            { path: 'costs', name: 'research-costs', component: () => import('./views/research/FullCost.vue') },
            { path: 'trend', name: 'research-trend', component: () => import('./views/research/TrendStudy.vue') },
            { path: 'industry', name: 'research-industry', component: () => import('./views/research/IndustryStudy.vue') },
            { path: 'leaders', name: 'research-leaders', component: () => import('./views/research/LeadersStudy.vue') },
            { path: 'persistence', name: 'research-persistence', component: () => import('./views/research/PersistenceStudy.vue') },
            { path: 'rotation', name: 'research-rotation', component: () => import('./views/research/RotationStudy.vue') },
            { path: 'restart', name: 'research-restart', component: () => import('./views/research/RestartStudy.vue') },
            { path: 'precursor', name: 'research-precursor', component: () => import('./views/research/PrecursorStudy.vue') },
            { path: 'relay', name: 'research-relay', component: () => import('./views/research/RelayStudy.vue') },
            { path: 'horizon', name: 'research-horizon', component: () => import('./views/research/HorizonStudy.vue') },
            { path: 'capture', name: 'research-capture', component: () => import('./views/research/CaptureStudy.vue') },
            { path: 'rebound', name: 'research-rebound', component: () => import('./views/research/ReboundStudy.vue') },
            { path: 'patience', name: 'research-patience', component: () => import('./views/research/PatienceStudy.vue') },
            { path: 'competition', name: 'research-competition', component: () => import('./views/research/CompetitionStudy.vue') },
            { path: 'ai', name: 'research-ai', component: () => import('./views/research/Ai.vue') },
            { path: 'projects', name: 'research-projects', component: () => import('./views/research/Projects.vue') },
            { path: 'etf-score', name: 'research-etf-score',
              props: r => ({ job: r.query.job, initialHorizon: r.query.horizon === '5' ? 5 : 20, snapshot: r.query.snapshot,
                missingFor: r.query.missingFor, noCompare: r.query.noCompare }),
              component: () => import('./views/research/EtfScore.vue') },
          ],
        },
        {
          path: 'signals', component: () => import('./views/signals/SignalsLayout.vue'), children: [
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
          path: 'reports', component: () => import('./views/reports/ReportsLayout.vue'), children: [
            { path: '', name: 'reports-center', component: () => import('./views/reports/Center.vue') },
            { path: 'deliveries', name: 'reports-deliveries', component: () => import('./views/reports/Deliveries.vue') },
          ],
        },
        { path: 'settings', name: 'settings', component: () => import('./views/Settings.vue') },
        {
          path: 'ops', component: () => import('./views/OpsLayout.vue'), children: [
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
export function setAuthed(v: boolean | null) { authed = v }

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
    try { await auth.me(); authed = true } catch { authed = false }
  }
  return authed ? true : { name: 'login', query: { redirect: to.fullPath } }
})
