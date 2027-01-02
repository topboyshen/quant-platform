<script setup lang="ts">
import { computed, ref } from 'vue'
import type { Catalog } from './resultLibrary'

const props = defineProps<{ data: Catalog }>()
const groups = ['全部阶段', '市场与选股', '趋势与接力', '退出与配置']
const group = ref(0)
const windows = computed(() => props.data.highlights.reduce((n, h) => n + h.windows, 0))
const covered = computed(() => props.data.highlights.reduce((n, h) => n + h.covered, 0))
const cards = computed(() => props.data.stages.map((s, i) => ({
  ...s, number: String(i + 1).padStart(2, '0'), group: i < 3 ? 1 : i < 8 ? 2 : 3,
})).filter(s => group.value === 0 || group.value === s.group))
</script>

<template>
  <main class="qp-publication">
    <div class="pub-row">
      <h1>研究成果</h1>
      <router-link to="/research/decision">查看交易决策 →</router-link>
      <span class="pub-status">历史模拟 · 与前瞻账户分开统计</span>
    </div>
    <section class="pub-banner">
      <div class="pub-row">
        <h2>30 万元组合 · 加入个股后赚得更多吗？</h2>
        <router-link class="pub-action" to="/research/combined">比较全成本收益和最大回撤 →</router-link>
      </div>
      <p>对照 ETF 21 万＋个股 9 万、只买 21 万 ETF 和只买 30 万 ETF，查看除权或跌停影响了哪些收益。</p>
      <router-link v-if="data.etf" class="etf-entry" to="/research/combined?plan=etf">ETF 大行情能抓到多少，转弱后要不要提前卖？ →</router-link>
      <router-link v-if="data.drivers" class="etf-entry" to="/research/combined?plan=drivers">ETF 收益拆解 · 等突破、选强者、保护利润、等空位，哪一步有用？ →</router-link>
      <router-link v-if="data.durability" class="etf-entry" to="/research/combined?plan=durability">ETF 收益持续性 · 去掉贡献最大的月和交易后，还能多赚、少回撤吗？ →</router-link>
      <router-link v-if="data.seats" class="etf-entry" to="/research/combined?plan=seats">ETF 满仓时，等空位和换仓谁赚得多、回撤小？ →</router-link>
    </section>
    <details class="legacy">
      <summary>旧版等额组合与每月提取 3 万元的缺口</summary>
      <section class="pub-banner">
        <div class="pub-row">
          <h2>旧版等额组合 · 资金分开计算</h2>
          <router-link class="pub-action" to="/research/combined?plan=legacy">查看旧版情景 →</router-link>
        </div>
        <p>旧方案按两份独立资金计算，交易规则和预算与当前模拟账户不同。历史明细、核算表和 PDF 保留在旧版情景中。</p>
      </section>
      <section class="pub-panel">
        <h2>能每个月取 3 万元吗？</h2>
        <p>按不同月份开始，做了 {{ windows }} 次为期一年的提款测试。即使可以动用本金，也只有 <b>{{ covered }} 次</b>取满 36 万元。别把这笔钱当固定收入。</p>
        <p>这些年度窗口相互重叠。提款结果仅适用于旧版情景。</p>
      </section>
    </details>
    <div class="pub-links">
      <router-link to="/research/ledger">看模拟账户、持仓回撤和退出提醒 →</router-link>
      <router-link to="/research/next">看最新信号与单笔成本 →</router-link>
    </div>
    <div class="pub-row">
      <h2>十三项研究，各记一句话</h2>
      <div class="pub-options" aria-label="按主题筛选">
        <button v-for="(label, i) in groups" :key="label" :aria-pressed="group === i" @click="group = i">{{ label }}</button>
      </div>
    </div>
    <p class="pub-caption">第 01 阶段覆盖 {{ data.highlights[1].start }} 至 {{ data.highlights[0].end }}，其他阶段下列数字取近期。金额为相对各自对照的差额，按原研究口径计算，不能相加。点击任一阶段可查完整账目和早期结果。</p>
    <div class="pub-grid">
      <router-link v-for="s in cards" :key="s.slug" :to="'/research/' + s.slug" class="pub-card">
        <h3><span>{{ s.number }}</span>{{ s.title }}</h3>
        <div class="pub-difference">
          <strong :class="s.value.startsWith('−') ? 'pub-loss' : s.value.startsWith('+') ? 'pub-profit' : ''">{{ s.value }}</strong>
          <p>{{ s.metric }}</p>
        </div>
        <p>{{ s.action }}</p>
        <span class="pub-open">查看研究 →</span>
      </router-link>
    </div>
    <p class="pub-caption">各阶段均使用已有历史资料。个人实际开支、交易条件与可承受亏损仍待确认。</p>
  </main>
</template>
<style scoped>
.qp-publication .etf-entry { color:#b8f0de; width:fit-content }
.legacy section { margin-top:12px }
</style>
