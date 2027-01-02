<script setup lang="ts">
import { computed } from 'vue'
import AccountCurve from './AccountCurve.vue'
import { curveCsv, type AllocationReport, type CostCase } from './allocatedPortfolio'
import { drawdown, gain, money, pct } from './resultLibrary'

const props = defineProps<{
  report: AllocationReport; period: { label: string; dates: string[] }
  result: CostCase; title: string; filename: string
}>()
const account = computed(() => {
  const { dates } = props.period
  const { curve } = props.result
  return { curve, start: dates[0], end: dates[dates.length - 1], ...drawdown(curve, dates) }
})
function download() {
  const csv = curveCsv(props.period.dates, props.result.curve)
  const link = document.createElement('a')
  link.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }))
  link.download = `组合净值-${account.value.start}-${account.value.end}-${props.filename}.csv`
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}
</script>

<template>
  <div id="period-detail" class="pub-row">
    <h2>{{ period.label }} · {{ title }}</h2>
    <span class="pub-caption">{{ period.dates.length }} 个交易日 · 已选方案明细</span>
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
    <details>
      <summary>查看数据范围、费用和估值假设</summary>
      <p v-if="report.version === 2">{{ report.limitations }}</p>
      <p>{{ report.source }}</p>
      <p>{{ report.assumptions }}</p>
      <p v-if="report.version === 2">手续费和盈亏按原始精度汇总，显示到分，分项之和可能相差一分。期末包含未售持仓估值。预留情景只另扣最后一天的估算卖出费用。</p>
      <p>个人开支为情景假设，时间折价只用于衡量经济收益。历史盈利不能保证未来盈利，历史最大回撤也不能限定未来亏损。</p>
    </details>
    <div class="pub-links">
      <router-link to="/research/ledger#expenses">试算个人开支</router-link>
      <router-link to="/research/combined?plan=legacy">旧版等额组合与提款测算</router-link>
    </div>
  </section>
</template>

<style scoped>
.pub-panel dl div { gap:6px }
.pub-panel dd { white-space:nowrap }
.pub-panel details p { margin-top:8px }
</style>
