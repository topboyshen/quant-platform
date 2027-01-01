<script setup lang="ts">
import { computed, ref } from 'vue'
import AccountCurve from './AccountCurve.vue'
import { curveCsv, type AllocationReport } from './allocatedPortfolio'
import { drawdown, gain, money, pct } from './resultLibrary'

const props = defineProps<{ report: AllocationReport }>()
const selected = ref(0)
const scenario = ref(0)
const periods = computed(() => props.report.periods.map(({ label, dates, scenarios }) => ({
  label, dates, start: dates[0], end: dates[dates.length - 1], result: scenarios[scenario.value],
})))
const period = computed(() => periods.value[selected.value])
const result = computed(() => period.value.result)
const account = computed(() => {
  const { dates, start, end } = period.value
  const { curve } = result.value
  return { curve, start, end, ...drawdown(curve, dates) }
})

function download() {
  const csv = curveCsv(period.value.dates, result.value.curve)
  const link = document.createElement('a')
  link.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }))
  link.download = `组合净值-${period.value.start}-${period.value.end}-情景${scenario.value + 1}.csv`
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}
</script>

<template>
  <main class="qp-publication allocation">
    <div class="pub-row">
      <h1>30 万元组合测算</h1>
      <div class="pub-links">
        <router-link to="/research/decision">交易决策</router-link>
        <router-link to="/research/ledger">看当前模拟账户 →</router-link>
      </div>
    </div>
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
    <div id="period-detail" class="pub-row">
      <h2>{{ period.label }} · {{ result.label }}</h2>
      <span class="pub-caption">{{ period.dates.length }} 个交易日 · 选择上方时段可切换明细</span>
    </div>
    <div class="pub-split">
      <AccountCurve :account="account" :dates="period.dates" />
      <section class="pub-panel" aria-label="成本与盈亏">
        <h2>费用扣在哪里 <small>人民币元</small></h2>
        <dl>
          <div><dt>扣费前毛收益</dt><dd>{{ gain(result.gross) }}</dd></div>
          <div><dt>减交易费用、税费与滑点</dt><dd>{{ money(result.frictions) }}</dd></div>
          <div><dt>减个人现金开支</dt><dd>{{ money(result.overhead) }}</dd></div>
          <div><dt>减时间折价</dt><dd>{{ money(result.time_cost) }}</dd></div>
          <div><dt>扣费后净盈亏</dt><dd :class="result.net < 0 ? 'pub-loss' : 'pub-profit'">{{ gain(result.net) }}</dd></div>
        </dl>
        <p>期末经济净值 <b>{{ money(report.capital + result.net) }} 元</b>，全期收益率 {{ pct(result.net / report.capital) }}。</p>
        <p>仅扣交易成本后，ETF 盈亏 {{ gain(result.etf_gain) }} 元，个股盈亏 {{ gain(result.stock_gain) }} 元。已平仓 ETF {{ result.trades_etf }} 笔、个股 {{ result.trades_stock }} 笔。</p>
      </section>
    </div>
    <section class="pub-panel">
      <div class="pub-row">
        <h2>数据来源与费用假设</h2>
        <button @click="download">下载本期逐日净值 CSV</button>
      </div>
      <p>{{ report.source }}</p>
      <p>{{ report.assumptions }}</p>
      <p>个人开支为情景假设，时间折价只用于衡量经济收益。历史盈利不能保证未来盈利，历史最大回撤也不能限定未来亏损。</p>
      <div class="pub-links">
        <router-link to="/research/ledger#expenses">试算个人开支</router-link>
        <router-link to="/research/combined?plan=legacy">旧版等额组合与提款测算</router-link>
      </div>
    </section>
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
.pub-panel dl div { gap:6px }
.pub-panel dd { white-space:nowrap }
@media(max-width:760px) {
  .intervals { grid-template-columns:1fr; gap:8px }
  .intervals button { gap:4px; padding:10px; font-size:13px }
  .pub-options button { flex:auto }
}
</style>
