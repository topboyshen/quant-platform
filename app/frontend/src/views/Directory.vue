<script setup lang="ts">
import { computed, ref } from 'vue'
import { mainLinks, tools } from '../navigation'
import { sections } from './research/pages'
import './research/publication.css'

type Page = { name: string; label: string; source?: string }
type Group = { label: string; pages: Page[] }

// Keep the original section names searchable when a tab moves to a new group.
function tabs(group: Group) {
  return group.pages.map(page => ({ ...page, source: group.label }))
}
const [accounts, studies, researchTools] = sections.map(section => section.pages.map(page => ({
  name: 'research-' + page.key, label: page.label,
  source: [section.label, 'title' in page ? page.title : ''].join(' '),
})))
const ops = tabs(tools.ops)
const signals = tabs(tools.signals)
const shadow = (p: Page) => p.name.endsWith('-shadow')
const groups: Group[] = [
  { label: '行情与数据', pages: [
    ...tabs(tools.market), ...ops.filter(p => p.name === 'ops-coverage'),
  ] },
  { label: '信号与归因', pages: [
    ...signals.filter(p => !shadow(p)),
    { name: 'research-next', label: '下一交易日 · ETF 费用试算', source: '账户与成本' },
  ] },
  { label: '研究与实验', pages: [
    ...signals.filter(shadow), ...researchTools.filter(p => p.name === 'research-etf-score'),
    { name: 'research-combined', label: '30 万元组合测算', source: '研究工具' },
    ...accounts,
  ] },
  { label: '历史档案', pages: [
    ...researchTools.filter(p => p.name !== 'research-etf-score'), ...tabs(tools.reports),
  ] },
  { label: '运行与通知', pages: [
    { name: 'overview', label: '系统总览' },
    ...ops.filter(p => p.name !== 'ops-coverage' && p.name !== 'ops-tokens'),
  ] },
  { label: '设置与权限', pages: [
    { name: 'settings', label: '设置' }, ...ops.filter(p => p.name === 'ops-tokens'),
  ] },
]
const searchable: Group[] = [...groups,
  { label: '常用', pages: mainLinks.filter(p => p.name !== 'more') },
  { label: '趋势研究', pages: studies },
]
const aliases: Record<string, string> = {
  overview: '平台与归档 数据质量 状态 故障', settings: '平台与归档',
  'research-ledger': '信号账本 持仓 盈亏 回撤 退出 交割单 个人开支',
  'research-decision': '决策中心 今日 个股 强势 预留', 'research-results': '研究成果 总览 十三阶段 13',
  'reports-center': '平台与归档', 'reports-deliveries': '平台与归档 通知',
  'signals-runs': '收盘 批次', 'signals-outcomes': '模拟成交 归因',
  'research-combined': '30万元 历史组合 提款', 'ops-alerts': '报警', 'ops-tokens': '令牌',
}
const query = ref('')
const search = ref<HTMLInputElement>()
const keywords = computed(() => query.value.trim().toLowerCase().split(/\s+/).filter(Boolean))
const searching = computed(() => keywords.value.length > 0)
const visible = computed(() => {
  if (!searching.value) return groups
  return searchable.map(group => ({
    ...group,
    pages: group.pages.filter(page => {
      const text = [group.label, page.label, page.source, page.name, aliases[page.name]].join(' ').toLowerCase()
      return keywords.value.every(word => text.includes(word))
    }),
  })).filter(group => group.pages.length)
})
function clearSearch() {
  query.value = ''
  search.value?.focus()
}
</script>

<template>
  <main class="directory qp-publication">
    <header class="pub-row">
      <h1>更多功能</h1>
      <div class="search">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
          <circle cx="10" cy="10" r="7" /><path d="m15 15 6 6"/>
        </svg>
        <input ref="search" type="search" v-model="query" placeholder="搜索功能、工具或研究阶段" aria-label="搜索功能" />
      </div>
    </header>
    <p v-if="!visible.length" class="pub-state" role="status">
      没有找到匹配的功能。
      <button type="button" @click="clearSearch">清除搜索</button>
    </p>
    <div v-else class="groups">
      <component v-for="group in visible" :key="group.label" :is="searching ? 'section' : 'details'" :aria-label="group.label">
        <h2 v-if="searching">{{ group.label }}</h2>
        <summary v-else>
          <span>{{ group.label }}</span>
          <small>{{ group.pages.length }} 项</small>
          <svg width="18" height="18" viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
            <path d="m4 7 5 5 5-5"/>
          </svg>
        </summary>
        <div class="links">
          <router-link v-for="page in group.pages" :key="page.name" :to="{ name: page.name }">{{ page.label }}</router-link>
        </div>
      </component>
    </div>
  </main>
</template>

<style scoped>
.directory { padding-top:8px; gap:24px }
.search { flex:0 1 360px; position:relative; color:var(--muted) }
.search svg { position:absolute; left:12px; top:12px; pointer-events:none }
.search input { width:100%; height:44px; padding:0 12px 0 42px; border:1px solid #adc5cc; border-radius:9px; color:var(--ink); font:inherit; font-size:16px }
.groups { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:16px 20px; align-items:start }
.groups details { border:1px solid var(--line); border-radius:12px }
.groups summary { display:flex; gap:12px; align-items:center; min-height:68px; padding:10px 18px; list-style:none; font-size:17px; color:var(--ink); border-radius:inherit }
.groups summary::-webkit-details-marker { display:none }
.groups summary:hover,.groups details[open] summary { color:var(--accent); background:#f1f8f6 }
.groups summary small { margin-left:auto }
.groups summary svg { color:var(--accent) }
.groups details[open] svg { transform:rotate(180deg) }
.groups details .links { padding:6px 18px 10px }
.groups section { padding-top:15px; border-top:1px solid var(--line) }
.groups h2 { font-size:17px; margin-bottom:7px }
.links { display:flex; flex-wrap:wrap; gap:2px 16px }
.links a { display:flex; align-items:center; min-height:44px; font-weight:500; text-underline-offset:4px }
@media(max-width:720px) {
  .groups { grid-template-columns:1fr; gap:10px }
  .groups summary { min-height:57px; padding:8px 14px; font-size:16px }
  .groups details .links { padding-inline:14px }
  .search { flex-basis:100% }
  .directory { gap:16px }
}
</style>
