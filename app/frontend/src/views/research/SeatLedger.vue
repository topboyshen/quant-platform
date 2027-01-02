<script setup lang="ts">
import { computed } from 'vue'
import AccountCurve from './AccountCurve.vue'
import { books, differences, type Book } from './etfReport'
import { drawdown, gain, money, pct } from './resultLibrary'
import { conditions, methods, seatCsv, type Condition, type SeatTrial } from './seatReport'

const props = defineProps<{ dates: string[]; trial: SeatTrial; refTrial: SeatTrial; book: Book; cost: Condition }>()
const r = computed(() => props.trial.result)
const info = computed(() => props.trial.info)
const ref = computed(() => props.refTrial.result)
const detail = computed(() => differences(props.dates, r.value.curve, ref.value.curve))
const account = computed(() => {
  const { dates } = props, { curve } = r.value
  return { curve, start: dates[0], end: dates[dates.length - 1], ...drawdown(curve, dates) }
})
function download() {
  const csv = seatCsv(props.dates, r.value, ref.value)
  const link = document.createElement('a')
  link.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }))
  link.download = ['历史模拟', books[props.book], methods[r.value.label], '对比' + methods[ref.value.label], conditions[props.cost]].join('-') + '.csv'
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}
</script>

<template>
  <div class="pub-split">
    <section class="pub-panel">
      <h2>{{ methods[r.label] }} · 从毛收益算到净盈亏</h2>
      <dl>
        <div><dt>扣费前毛盈亏，含权益</dt><dd>{{ gain(r.gross) }}</dd></div>
        <div><dt>ETF 佣金</dt><dd>{{ money(info.commission) }}</dd></div>
        <div><dt>ETF 滑点</dt><dd>{{ money(info.slippage) }}</dd></div>
        <div><dt>个股交易成本及估税</dt><dd>{{ money(info.stock_cost) }}</dd></div>
        <div><dt>交易成本合计</dt><dd>{{ money(r.frictions) }}</dd></div>
        <div><dt>项目现金开支</dt><dd>{{ money(r.overhead) }}</dd></div>
        <div><dt>个人时间折价</dt><dd>{{ money(r.time_cost) }}</dd></div>
        <div><dt>全期净盈亏（元）</dt><dd>{{ gain(r.net) }}</dd></div>
      </dl>
      <p>含 ETF 交易后 {{ gain(r.etf_gain) }} 元与个股交易后 {{ gain(r.stock_gain) }} 元，再扣个人成本。与期初 30 万元相比，全期回报 {{ pct(r.net / 300000) }}。</p>
      <p>如另预留所有未售仓位的卖出成本，净盈亏为 {{ gain(info.reserve) }} 元。该敏感性测算不保证期末可成交。回撤沿用每日收盘估值，未假设强行清仓。</p>
    </section>
    <section class="pub-panel">
      <h2>优势集中在哪段时间？</h2>
      <p>与{{ methods[ref.label] }}的净盈亏差额，按年拆分。首尾年份只含样本覆盖的交易日。</p>
      <dl>
        <div v-for="x in detail.years" :key="x.year"><dt>{{ x.year }} 年</dt><dd>{{ gain(x.value) }}</dd></div>
        <div><dt>贡献最高月 {{ detail.best }}</dt><dd>{{ gain(detail.contribution) }}</dd></div>
        <div><dt>扣掉该月贡献（元）</dt><dd>{{ gain(detail.without) }}</dd></div>
      </dl>
      <p>在原有净值路径上分解贡献，未重新交易。ETF 双边成交额 {{ money(info.volume) }} 元，ETF 已结束 {{ r.trades_etf }} 笔，个股已结束 {{ r.trades_stock }} 笔。</p>
      <details>
        <summary>成本假设及预留规则</summary>
        <p>每侧 ETF 滑点 {{ cost === 'both' || cost === 'slip' ? '0.10%' : '0.05%' }}，滑点后佣金 0.03%，最低 5 元。个股单边滑点 0.10%、佣金 0.03% 且最低 5 元、过户费 0.001%、卖出印花税 0.05%，按项目口径估扣 20% 红利税。分红记应收，不循环使用。</p>
        <p>现金开支包括期初 600 元和 32 个完整月每月 150 元，时间每月另计 150 元。未给换仓额外增加固定工时。费用以情景估计，分项取整可能有尾差。</p>
        <p>ETF 最多 3 笔，含费每笔{{ book === 'etf30' ? ' 10 万' : ' 7 万' }}元。{{ book === 'base' ? '个股上限 9 万元，每笔 3 万元，成交须有足额现金。' : book === 'etf21' ? '其余 9 万保留为现金。' : '30 万全部用于 ETF 对照。' }}</p>
      </details>
    </section>
  </div>
  <AccountCurve :account="account" :dates="dates" :baseline="ref.curve" :baseline-label="methods[ref.label]" />
  <div class="pub-row">
    <p>最大回撤区间 {{ account.peak }} 至 {{ account.trough }}，{{ account.recovery ? account.recovery + ' 恢复前高' : '期末尚未恢复前高' }}。</p>
    <button @click="download">下载 {{ dates.length }} 日净值对照 CSV</button>
  </div>
</template>
