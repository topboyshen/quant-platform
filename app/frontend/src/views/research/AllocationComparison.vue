<script setup lang="ts">
import { computed, ref } from 'vue'
import { costLabels, type AllocationPeriod, type CostCase } from './allocatedPortfolio'
import { gain, money, pct } from './resultLibrary'

const props = defineProps<{ periods: AllocationPeriod[] }>()
const selected = ref(0)
const choice = ref(0)
const scope = ref<'funds' | 'exit' | 'more'>('funds')
const cost = ref(0)
const period = computed(() => props.periods[selected.value])
const comparison = computed(() => period.value.comparison!)
const impact = computed(() => comparison.value.impact)
const mixed = (label: string) => period.value.scenarios.find(s => s.label === label)!
const row = (label: string, detail: string, data: CostCase) => ({ label, detail, data })
const rows = computed(() => {
  const c = comparison.value
  if (scope.value === 'more') {
    return period.value.scenarios.map(s => row(s.label, 'ETF 21 万＋个股 9 万', s))
  }
  const current = row('现行组合', 'ETF 21 万＋个股 9 万', mixed('全成本'))
  return scope.value === 'exit'
    ? [
      current, row('只核清除权', '第 20 日收盘尝试卖出', mixed('除权核清假设')),
      row('只顺延跌停', '等待可卖的收盘', c.retry),
      row('两项都处理', '核清权益＋顺延', c.both),
    ] : [
      { ...current, data: mixed(costLabels[cost.value]) },
      row('只买 ETF · 21 万', '每笔 7 万，留 9 万现金', c.etf21[cost.value]),
      row('只买 ETF · 30 万', '每笔 10 万，不预留现金', c.etf30[cost.value]),
    ]
})
const base = computed(() => rows.value[0].data)
const difference = computed(() => base.value.net - rows.value[1].data.net)
const hasActivity = (s: CostCase) => !!(s.trades_etf || s.trades_stock || s.gross || s.frictions)
const active = computed(() => rows.value.some(r => hasActivity(r.data)))
const options = [
  ['funds', '资金分配'], ['exit', '退出受阻'], ['more', '组合其他情景'],
] as const
function choose(view: typeof scope.value) {
  scope.value = view
  choice.value = 0
}
const current = computed(() => rows.value[choice.value])
const title = computed(() => scope.value === 'funds'
  ? current.value.label + ' · ' + costLabels[cost.value] : current.value.label)
defineSlots<{ default(props: { interval: AllocationPeriod; data: CostCase; title: string; filename: string }): unknown }>()
</script>

<template>
  <section class="pub-banner comparison" aria-label="三十万元历史对照">
    <div class="pub-row">
      <div class="pub-options tabs" role="group" aria-label="对比内容">
        <button v-for="[id, label] in options" :key="id" :aria-pressed="scope === id" @click="choose(id)">{{ label }}</button>
      </div>
      <div class="pub-options range" role="group" aria-label="历史时段">
        <button v-for="(p, i) in periods" :key="p.label" :aria-pressed="selected === i" @click="selected = i">{{ p.label }}</button>
      </div>
    </div>
    <div class="pub-row">
      <span>{{ period.dates[0] }} 至 {{ period.dates[period.dates.length - 1] }} <span class="keep">· {{ period.dates.length }} 个交易日</span></span>
      <label v-if="scope === 'funds'">测算假设
        <select v-model="cost" aria-label="测算假设">
          <option v-for="(label, i) in costLabels" :key="label" :value="i">{{ label }}</option>
        </select>
      </label>
      <span v-else-if="scope === 'exit'">现行资金分配 · 全成本</span>
    </div>
    <div role="group" aria-label="选择一行看净值和成本" class="rows">
      <div class="columns headings" aria-hidden="true">
        <span>方案</span><span>净盈亏 / 总收益率</span><span>最大回撤 / 峰谷损失</span><span>{{ scope === 'more' ? '比全成本' : '比现行组合' }}</span>
      </div>
      <button v-for="({ label, detail, data }, i) in rows" :key="label" class="columns"
        :aria-pressed="choice === i" aria-controls="period-detail" @click="choice = i">
        <span><b>{{ label }}</b><small>{{ detail }}</small></span>
        <span><b :class="data.net < 0 ? 'pub-minus' : 'pub-plus'">{{ gain(data.net) }} 元</b><small>收益率 {{ pct(data.net / 300000) }}</small></span>
        <span><b>回撤 {{ pct(data.dd) }}</b><small>减少 {{ money(data.drop) }} 元</small></span>
        <span class="delta">{{ i === 0 ? '比较基准' : '差额 ' + gain(data.net - base.net) + ' 元' }}</span>
      </button>
    </div>
    <div aria-live="polite" class="finding">
      <p v-if="!active">本期未满足全池行情条件，全程空仓。负数仅为假设开支，无法比较赚钱能力。</p>
      <p v-else-if="!hasActivity(current.data)">这行没有成交，只计假设开支。子池放宽了行情齐备要求，只供参考。</p>
      <template v-else-if="scope === 'funds'">
        <p>与留 9 万元现金相比，加入个股后账户期末<b>{{ difference === 0 ? '持平' : (difference > 0 ? '多了 ' : '少了 ') + money(Math.abs(difference)) + ' 元' }}</b>。
          个股贡献 {{ gain(base.stock_gain) }} 元，ETF 成交变化带来 {{ gain(base.etf_gain - rows[1].data.etf_gain) }} 元。</p>
        <p>三组均从 30 万元空仓起算，逐笔扣费，ETF 最多 3 笔。30 万元纯 ETF 仅作对照。</p>
      </template>
      <template v-else-if="scope === 'exit' && impact.actions + impact.limits">
        <p>受阻的 {{ impact.actions + impact.limits }} 笔中，{{ impact.actions }} 笔除权，{{ impact.limits }} 笔到期跌停。两项都处理后，这些交易从期末估值盈亏 {{ gain(impact.marked) }} 元变为卖出盈亏 {{ gain(impact.sold) }} 元，变化 <b>{{ gain(impact.sold - impact.marked) }} 元</b>。</p>
        <p>资金释放后新增 {{ impact.added }} 笔，合计 {{ gain(impact.added_net) }} 元。原有 {{ impact.displaced }} 笔未再买入，原盈亏 {{ gain(impact.displaced_net) }} 元。个股合计变化 <b>{{ gain(comparison.both.stock_gain - base.stock_gain) }} 元</b>。</p>
        <p>除权情景核清已登记的分红和股数变化。跌停顺延从次日起逐日检查，首次收盘符合条件时模拟卖出。无法从日线确认真实成交。</p>
      </template>
      <p v-else>各情景只用于检查结果对数据和规则假设的敏感程度。子池放宽了行情齐备要求。</p>
    </div>
  </section>
  <slot :interval="period" :data="current.data" :title="title"
    :filename="`${scope}-${choice + 1}-${scope === 'funds' ? cost + 1 : 1}`" />
</template>

<style scoped>
.comparison { gap:14px; font-size:14px; font-variant-numeric:tabular-nums }
.comparison button { color:#f1f8fa; border-color:#608594; background:transparent }
.comparison .pub-options button[aria-pressed=true] { color:#0d423f; background:#b4efdf; border-color:#b4efdf; font-weight:650 }
.comparison button:hover { background:#234d60 }
.rows { display:grid; gap:6px }
.columns { display:grid; grid-template-columns:1.42fr 1.2fr 1.15fr 1.12fr; gap:6px 12px; text-align:right; align-items:center }
.columns > span:first-child { text-align:left }
.columns small { color:#cae0e9; display:block; font-size:13px }
.columns b { font-size:clamp(15px,1.3vw,18px) }
.comparison .columns { padding:11px 15px; border-color:#416476; border-radius:9px }
.comparison .headings { font-size:13px; padding-block:0; color:#bedbe3 }
.comparison .columns[aria-pressed=true] { border-color:#83e7cc; background:#204a58; box-shadow:inset 3px 0 #83e7cc }
.finding { display:grid; gap:4px }
.finding b { color:white }
.keep, .finding b { white-space:nowrap }
@media (max-width:900px) {
  .columns { grid-template-columns:1fr 1fr; gap:6px 8px }
  .columns > span:nth-child(3) { text-align:left }
  .headings { display:none }
  .delta { font-size:13px }
  .comparison .columns { padding:9px 10px }
  .comparison .pub-options button { padding:6px 9px; font-size:13px }
}
@media (max-width:405px) {
  .comparison { padding:12px }
  .comparison .pub-options button { padding:6px; font-size:12px }
  .columns b { font-size:14px }
  .columns small { text-wrap:pretty }
  .columns small,.delta { font-size:12px }
}
</style>
