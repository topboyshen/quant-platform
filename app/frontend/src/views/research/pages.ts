import type { Component } from 'vue'
import type { RouteRecordRaw } from 'vue-router'
import reports from './reportPages.json'

const dailyPages = [
  { key: 'decision', label: '决策中心', component: () => import('./DecisionCenter.vue') },
  { key: 'next', label: '下一交易日', component: () => import('./NextSession.vue') },
  { key: 'ledger', label: '信号账本', component: () => import('./SignalLedger.vue') },
]
export const shortcuts = [
  { key: 'results', label: '成果总览', component: () => import('./ResultsOverview.vue') },
  { key: 'combined', label: '30 万元组合', component: () => import('./PortfolioReport.vue') },
]

const viewers = import.meta.glob<Component>(
  ['./*Study.vue', './PersonalAccount.vue', './ReturnSources.vue', './FullCost.vue'],
  { import: 'default' },
)
function reportPages(group: typeof reports.accounts | typeof reports.studies) {
  return Object.entries(group).map(([prefix, report]) => ({
    // The original local filename prefix predates the /research/account URL.
    key: prefix === 'personal' ? 'account' : prefix,
    label: report.label,
    title: report.title,
    component: viewers[`./${report.component}.vue`],
  }))
}

export const sections = [
  { label: '账户与成本', pages: reportPages(reports.accounts) },
  { label: '趋势研究', pages: reportPages(reports.studies) },
  { label: '研究工具', pages: [
    { key: 'backtests', label: '回测', component: () => import('./Backtests.vue') },
    { key: 'ai', label: 'AI 分析', component: () => import('./Ai.vue') },
    { key: 'projects', label: '研究项目', component: () => import('./Projects.vue') },
    { key: 'etf-score', label: 'ETF 评分', component: () => import('./EtfScore.vue') },
  ] },
]

const pages = [...dailyPages, ...shortcuts, ...sections.map(section => section.pages).flat()]
export const researchRoutes: RouteRecordRaw[] = pages.map(({ key, component }) => ({
  path: key === 'backtests' ? '' : key,
  name: 'research-' + key,
  component,
  props: key === 'etf-score' ? ({ query }) => ({
    job: query.job, initialHorizon: query.horizon === '5' ? 5 : 20,
    snapshot: query.snapshot, missingFor: query.missingFor, noCompare: query.noCompare,
  }) : false,
}))
