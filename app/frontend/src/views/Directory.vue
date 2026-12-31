<script setup lang="ts">
import { computed, ref } from 'vue'
import { mainLinks, tools } from '../navigation'
import { sections } from './research/pages'
import './research/publication.css'

const query = ref('')
const keywords = computed(() => query.value.trim().toLowerCase().split(/\s+/).filter(Boolean))
const [accounts, studies, researchTools] = sections.map(section => ({
  label: section.label,
  pages: section.pages.map(page => ({
    name: 'research-' + page.key, label: page.label, title: 'title' in page ? page.title : '',
  })),
}))
const groups = [
  { label: '平台与归档', pages: [
    { name: 'overview', label: '系统总览' }, { name: 'settings', label: '设置' },
    ...tools.reports.pages,
  ] },
  tools.market, tools.signals, tools.ops,
  { label: accounts.label, pages: [
    { name: 'research-next', label: '下一交易日 · ETF 费用试算' },
    ...accounts.pages,
  ] },
  { label: researchTools.label, pages: [
    { name: 'research-combined', label: '30 万元组合测算' },
    ...researchTools.pages,
  ] },
]
// The primary links and individual studies are already one click away in
// their own navigation. Include them in search without repeating the lists.
const searchable = [...groups,
  { label: '常用', pages: mainLinks.filter(p => p.name !== 'more') },
  studies,
]
const aliases: Record<string, string> = {
  overview: '总览 数据质量 状态 故障', 'research-ledger': '信号账本 持仓 盈亏 回撤 退出 交割单',
  'research-decision': '决策中心 今日 个股 强势 预留', 'research-results': '研究成果 总览 十三阶段 13',
  'reports-center': '历史报告 归档', 'reports-deliveries': '历史报告 通知',
  'signals-runs': '收盘 批次', 'signals-outcomes': '模拟成交 归因',
  'research-combined': '30万元 历史组合 提款', 'ops-alerts': '报警', 'ops-tokens': '令牌',
}
const visible = computed(() => {
  if (!keywords.value.length) return groups
  return searchable.map(group => ({
    ...group,
    pages: group.pages.filter(page => {
      const text = [group.label, page.label, 'title' in page ? page.title : '', page.name, aliases[page.name]].join(' ').toLowerCase()
      return keywords.value.every(word => text.includes(word))
    }),
  })).filter(group => group.pages.length)
})
</script>

<template>
  <main class="directory qp-publication">
    <header class="pub-row">
      <h1>更多功能</h1>
      <div class="search">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
          <circle cx="10" cy="10" r="7" /><path d="m15 15 6 6"/>
        </svg>
        <input type="search" v-model="query" placeholder="搜索功能、工具或研究阶段" aria-label="搜索功能" />
      </div>
    </header>
    <p v-if="!visible.length" class="pub-state" role="status">
      没有找到匹配的功能。
      <button type="button" @click="query = ''">清除搜索</button>
    </p>
    <div v-else class="groups">
      <section v-for="group in visible" :key="group.label" :aria-label="group.label">
        <h2>{{ group.label }}</h2>
        <div class="links">
          <router-link v-for="page in group.pages" :key="page.name" :to="{ name: page.name }">{{ page.label }}</router-link>
        </div>
      </section>
    </div>
  </main>
</template>

<style scoped>
.directory { padding-top:8px; gap:24px }
.search { flex:0 1 360px; position:relative; color:var(--muted) }
.search svg { position:absolute; left:12px; top:12px; pointer-events:none }
.search input { width:100%; height:44px; padding:0 12px 0 42px; border:1px solid #adc5cc; border-radius:9px; color:var(--ink); font:inherit; font-size:16px }
.groups { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:20px 40px; align-items:start }
.groups section { padding-top:15px; border-top:1px solid var(--line) }
.groups h2 { font-size:17px; margin-bottom:7px }
.links { display:flex; flex-wrap:wrap; gap:2px 16px }
.links a { display:flex; align-items:center; min-height:42px; font-weight:500; text-underline-offset:4px }
@media(max-width:720px) {
  .groups { grid-template-columns:1fr; gap:14px }
  .search { flex-basis:100% }
  .directory { gap:16px }
}
</style>
