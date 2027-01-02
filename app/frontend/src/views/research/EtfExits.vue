<script setup lang="ts">
import { computed, ref } from 'vue'
import AccountCurve from './AccountCurve.vue'
import { books, costs, differences, rules, type Book, type EtfBook, type Stress } from './etfReport'
import { drawdown, gain, money, pct } from './resultLibrary'

const props = defineProps<{ dates: string[]; book: Book; trials: EtfBook['trials'] }>()
const stress = ref<Stress>('standard')
const choice = ref(3)
const methods = {
  fixed: '买入日算第 1 日，第 20 日收盘退出。它是本页的比较基准。',
  weak: '第 2 日起，曾经收盘估卖盈利且不低于 10 日线，之后连续两个收盘低于 10 日线，就在下一开盘卖出。',
  trail: '含权益收盘价值相对买入价曾上涨至少 10%，后来从收盘高点回落至少 5%，就在下一开盘卖出。',
  extend: '第 19 日收盘仍涨至少 10% 且不低于 10 日线，继续持有。此后连续两个收盘低于 10 日线，下一开盘卖出。最迟第 40 日收盘退出。',
  combined: '先检查转弱退出。没有提前卖出的交易，第 19 日仍涨至少 10% 且不低于 10 日线时，按强势延长处理。',
}
const rows = computed(() => props.trials[stress.value])
const base = computed(() => rows.value[0].result)
const selected = computed(() => rows.value[choice.value])
const result = computed(() => selected.value.result)
const title = computed(() => rules[result.value.label])
const impact = computed(() => selected.value.impact)
const diff = computed(() => differences(props.dates, result.value.curve, base.value.curve))
const account = computed(() => {
  const { curve } = result.value, { dates } = props
  return { curve, start: dates[0], end: dates[dates.length - 1], ...drawdown(curve, dates) }
})
function download() {
  const rows = ['日期,所选方案净值（元）,固定20日净值（元）,累计差额（元）,所选方案回撤（%）,固定20日回撤（%）', '期初,300000.00,300000.00,0.00,0.0000,0.0000']
  let high = 300000, peak = high
  props.dates.forEach((day, i) => {
    const x = result.value.curve[i], y = base.value.curve[i]
    high = Math.max(high, x)
    peak = Math.max(peak, y)
    rows.push([day, x.toFixed(2), y.toFixed(2), (x - y).toFixed(2),
      (100 * (1 - x / high)).toFixed(4), (100 * (1 - y / peak)).toFixed(4)].join(','))
  })
  const link = document.createElement('a')
  link.href = URL.createObjectURL(new Blob(['\uFEFF' + rows.join('\r\n') + '\r\n'], { type: 'text/csv;charset=utf-8' }))
  link.download = '历史模拟-' + books[props.book] + '-' + title.value + '-' + costs[stress.value] + '.csv'
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}
</script>

<template>
  <section class="pub-panel scenarios" aria-label="账户退出对照">
    <div class="pub-row">
      <h2>卖出后重排资金，整本账赚了多少？</h2>
      <div class="pub-options" role="group" aria-label="交易压力">
        <button v-for="(name, id) in costs" :key="id" :aria-pressed="stress === id" @click="stress = id">{{ name }}</button>
      </div>
    </div>
    <p v-if="stress === 'slip'">ETF 买卖每侧滑点从 0.05% 加到 0.10%，按含费预算重新计算整手数量和成交。个股费用不变。</p>
    <p v-else-if="stress === 'delay'">确认后从次日开盘改到再下一个交易日开盘卖。原定第 20 日或第 40 日的最迟收盘不推迟。</p>
    <p v-else>按标准交易成本及个人开支计算，含未售持仓。每一行都用同样的信号和资金上限，点选可查看净值和差额来源。</p>
    <div class="choices" role="group" aria-label="选择卖出方案">
      <div class="line headings" aria-hidden="true"><span>卖出方案</span><span>全成本净盈亏</span><span>最大回撤</span><span>比固定 20 日</span></div>
      <button v-for="({ result: r }, i) in rows" :key="r.label" class="line" :aria-pressed="i === choice"
        aria-controls="exit-path" @click="choice = i">
        <b>{{ rules[r.label] }}</b>
        <span>{{ gain(r.net) }} 元<small>收益率 {{ pct(r.net / 300000) }}</small></span>
        <span>回撤 {{ pct(r.dd) }}<small>减少 {{ money(r.drop) }} 元</small></span>
        <b v-if="i" :class="r.net < base.net ? 'pub-loss' : 'pub-profit'"><em>差额 </em>{{ gain(r.net - base.net) }} 元</b>
        <span v-else>比较基准</span>
      </button>
    </div>
    <p class="rule" aria-live="polite"><b>{{ title }}</b> {{ methods[result.label] }}
      共买 {{ selected.info.buys }} 笔 ETF，已卖 {{ result.trades_etf }} 笔，其中按信号卖出 {{ selected.info.signals }} 笔。延长过 {{ selected.info.extended }} 笔。</p>
  </section>
  <div id="exit-path" class="pub-row">
    <h2>{{ title }} · {{ costs[stress] }}</h2>
    <button @click="download">下载两条净值 CSV</button>
  </div>
  <div class="pub-split">
    <AccountCurve :account="account" :dates="dates" :baseline="choice ? base.curve : undefined" />
    <section class="pub-panel">
      <h2>钱花在哪里</h2>
      <dl>
        <div><dt>毛盈亏</dt><dd>{{ gain(result.gross) }} 元</dd></div>
        <div><dt>交易费用、税费和滑点</dt><dd>−{{ money(result.frictions) }} 元</dd></div>
        <div><dt>现金支出和时间折价</dt><dd>−{{ money(result.overhead + result.time_cost) }} 元</dd></div>
        <div><dt>账户净盈亏</dt><dd>{{ gain(result.net) }} 元</dd></div>
      </dl>
      <p>如另预留期末卖出费，净盈亏为 {{ gain(selected.info.reserve) }} 元。</p>
      <p>最赚钱的五笔已卖 ETF 合计 {{ gain(selected.info.top) }} 元。原路径扣除这部分贡献，其余净盈亏为 {{ gain(result.net - selected.info.top) }} 元。</p>
    </section>
  </div>
  <div v-if="choice" class="pub-split">
    <section class="pub-panel">
      <h2>比固定 20 日多赚或少赚在哪里？</h2>
      <dl>
        <div><dt>都买到的 ETF 盈亏变化</dt><dd>{{ gain(impact.common) }} 元</dd></div>
        <div><dt>新增 {{ impact.added }} 笔 ETF</dt><dd>{{ gain(impact.added_net) }} 元</dd></div>
        <div><dt>少做 {{ impact.displaced }} 笔 ETF 的影响</dt><dd>{{ gain(-impact.displaced_net || 0) }} 元</dd></div>
        <div v-if="book === 'base'"><dt>个股成交变化</dt><dd>{{ gain(result.stock_gain - base.stock_gain) }} 元</dd></div>
        <div><dt>全账户差额</dt><dd>{{ gain(result.net - base.net) }} 元</dd></div>
      </dl>
      <p>提前或延后退出会改变现金和剩余席位，继而改变后续买入。少做一笔亏损交易会增加净收益。各项独立四舍五入。</p>
    </section>
    <section class="pub-panel">
      <h2>优势依赖某一个月吗？</h2>
      <dl>
        <div v-for="y in diff.years" :key="y.year"><dt>{{ y.year }} 年差额</dt><dd>{{ gain(y.value) }} 元</dd></div>
        <div><dt>扣掉最有利月份后</dt><dd>{{ gain(diff.without) }} 元</dd></div>
      </dl>
      <p>相对固定 20 日，{{ diff.best }} 的贡献最多，为 {{ gain(diff.contribution) }} 元。沿用原成交，只扣除这一个月的净值变化差。首尾年份和月份按实际样本天数计算。</p>
    </section>
  </div>
</template>

<style scoped>
.choices { display:grid; gap:5px }
.line { display:grid; align-items:center; text-align:right; grid-template-columns:1.1fr repeat(3,1fr); gap:5px 12px }
.line > :first-child { text-align:left }
.line small { display:block; font-size:13px }
.line em { display:none; font-style:normal }
.headings { padding:0 15px 5px; font-size:13px; color:var(--muted) }
button.line { padding:10px 14px; border-color:#d9e4e9 }
button.line:hover { border-color:#80bcb1 }
button.line[aria-pressed=true] { background:#ecf8f5; box-shadow:inset 3px 0 var(--accent); border-color:#32968a }
.rule { padding:10px 12px; background:#f2f6f9; border-radius:7px }
.rule b { color:var(--ink); margin-right:5px }
@media(max-width:830px) {
  .line { grid-template-columns:repeat(2,minmax(0,1fr)); gap:4px 6px }
  .line > :nth-child(3) { text-align:left }
  .headings { display:none }
  .line em { display:inline }
  button.line { font-size:14px; padding:9px 11px }
}
@media(max-width:480px) {
  .scenarios { padding:12px }
  .pub-options button { font-size:13px; padding:5px 7px; flex:auto }
  button.line { font-size:13px; padding:8px }
  .line small { font-size:12px }
}
</style>
