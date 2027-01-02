<script setup lang="ts">
import { computed, ref } from 'vue'
import AllocationComparison from './AllocationComparison.vue'
import AllocationDetail from './AllocationDetail.vue'
import type { AllocationReport } from './allocatedPortfolio'
import { gain, money, pct } from './resultLibrary'

const props = defineProps<{ report: AllocationReport; hasEtf?: boolean; hasSeats?: boolean; hasDrivers?: boolean; hasDurability?: boolean }>()
const selected = ref(0)
const scenario = ref(0)
const periods = computed(() => props.report.periods.map(({ label, dates, scenarios }) => ({
  label, dates, start: dates[0], end: dates[dates.length - 1], result: scenarios[scenario.value],
})))
const period = computed(() => periods.value[selected.value])
</script>

<template>
  <main class="qp-publication allocation">
    <div class="pub-row">
      <h1>30 万元组合测算</h1>
      <div class="pub-links">
        <router-link v-if="hasDrivers" to="/research/combined?plan=drivers">拆开看 ETF 收益 →</router-link>
        <router-link v-if="hasDurability" to="/research/combined?plan=durability">ETF 收益持续性 →</router-link>
        <router-link v-if="hasEtf" to="/research/combined?plan=etf">ETF 大行情与利润回吐 →</router-link>
        <router-link v-if="hasSeats" to="/research/combined?plan=seats">ETF 满仓等还是换？ →</router-link>
        <router-link to="/research/decision">交易决策</router-link>
        <router-link to="/research/ledger">看当前模拟账户 →</router-link>
      </div>
    </div>
    <template v-if="report.version === 2">
      <p class="pub-caption">历史模拟 · 含浮动盈亏，个人开支为假设。各时段独立起算，不计入前瞻模拟账户。点选方案查看净值与费用。</p>
      <AllocationComparison v-slot="{ interval, data, title, filename }" :periods="report.periods">
        <AllocationDetail :report="report" :period="interval" :result="data" :title="title" :filename="filename" />
      </AllocationComparison>
    </template>
    <template v-else>
      <section class="pub-banner">
        <div class="pub-row">
          <h2>ETF 上限 21 万 · 个股预留 9 万</h2>
          <span class="pub-status">历史模拟 · 不计入当前账户</span>
        </div>
        <p>两段历史各从 30 万元独立起算。ETF 每笔最多 7 万元，最多 3 笔。个股每笔最多 3 万元。先安排 ETF，再按可用资金安排个股。</p>
        <div class="pub-options" role="group" aria-label="测算情景">
          <button v-for="(s, i) in report.periods[0].scenarios" :key="s.label" :aria-pressed="i === scenario" @click="scenario = i">{{ s.label }}</button>
        </div>
        <div class="intervals" role="group" aria-label="选择历史时段查看明细" aria-live="polite">
          <button v-for="(p, i) in periods" :key="p.label" :aria-pressed="i === selected" aria-controls="period-detail" @click="selected = i">
            <span class="pub-row"><b>{{ p.label }}</b><span>{{ p.start }} 至 {{ p.end }}</span></span>
            <span class="figure">净盈亏 <strong :class="p.result.net < 0 ? 'pub-minus' : 'pub-plus'">{{ gain(p.result.net) }}</strong> 元</span>
            <span>最大回撤 <b>{{ pct(p.result.dd) }}</b> · 峰谷减少 {{ money(p.result.drop) }} 元</span>
            <span v-if="!p.result.trades_etf && !p.result.trades_stock && !p.result.etf_gain && !p.result.stock_gain && !p.result.gross && !p.result.frictions" class="idle">
              本情景没有成交，仅计成本，无法评价策略表现
            </span>
          </button>
        </div>
        <p>{{ report.limitations }}</p>
      </section>
      <AllocationDetail :report="report" :period="period" :result="period.result" :title="period.result.label" :filename="`情景${scenario + 1}`" />
    </template>
  </main>
</template>

<style scoped>
.allocation { grid-template-columns:minmax(0,1fr); overflow-wrap:anywhere }
.pub-banner { gap:14px }
.pub-options button[aria-pressed=true] { background:#b4efdf; color:#0d423f; border-color:#b4efdf; font-weight:650 }
.intervals { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:12px }
.intervals button { display:grid; gap:6px; padding:14px 16px; font-size:14px; text-align:left; color:#ebf4fa; background:transparent; border-color:#658695 }
.intervals button[aria-pressed=true] { border-color:#88e7ce; background:#214858; box-shadow:inset 0 0 0 1px #88e7ce }
.intervals button[aria-pressed=true] .pub-row > b::before { content:'✓ '; color:#88e7ce }
.intervals .pub-row { font-size:13px; gap:2px 8px }
.figure strong { margin-left:6px }
.idle { font-size:13px; color:#ffdfac }
@media(max-width:760px) {
  .intervals { grid-template-columns:1fr; gap:8px }
  .intervals button { gap:4px; padding:10px; font-size:13px }
  .pub-options button { flex:auto }
}
</style>
