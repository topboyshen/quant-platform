<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'
import { books, type Book } from './etfReport'
import { drawdown, gain, money, pct } from './resultLibrary'
import { bookKeys, cashFall, compare, conditions, conditionKeys, methodKeys, methods, outcomes, type Condition, type Method, type SeatReport } from './seatReport'
import SeatEvidence from './SeatEvidence.vue'
import SeatLedger from './SeatLedger.vue'

const props = defineProps<{ report: SeatReport }>()
const { query } = useRoute()
const tabs = { comparison: '收益与回撤', seats: '席位与换仓', costs: '费用与净值' }
const pick = <T extends string>(key: string, keys: T[], initial: T) => keys.find(x => x === query[key]) ?? initial
const tab = ref<keyof typeof tabs>(pick('view', ['comparison', 'seats', 'costs'], 'comparison'))
const book = ref<Book>(pick('book', bookKeys, 'base'))
const cost = ref<Condition>(pick('cost', conditionKeys, 'standard'))
const method = ref<Method>(pick('rule', methodKeys, 'switch'))
const against = ref<'fixed' | 'rank'>(query.against === 'rank' ? 'rank' : 'fixed')
const rows = computed(() => props.report.books[book.value][cost.value])
const baseline = computed(() => rows.value[methodKeys.indexOf(against.value)])
const selected = computed(() => rows.value[methodKeys.indexOf(method.value)])
const result = computed(() => selected.value.result)
const change = computed(() => compare(result.value, baseline.value.result))
const rate = computed(() => drawdown(result.value.curve, props.report.dates))
const cash = computed(() => cashFall(result.value.curve))
const refCash = computed(() => cashFall(baseline.value.result.curve))
const comparison = computed(() => rows.value.map(x => ({ ...x.result, diff: compare(x.result, baseline.value.result) })))
const tested = computed(() => outcomes(props.report, method.value, against.value))
const count = computed(() => tested.value.filter(x => x.both).length)
const cashCount = computed(() => tested.value.filter(x => x.both && x.lessCashLoss).length)
const primary = computed(() => comparison.value[4])
const wait = computed(() => comparison.value[2])
const vsRank = computed(() => compare(wait.value, rows.value[1].result))
const vsFixed = computed(() => compare(wait.value, rows.value[0].result))
const points = (x: number) => (x > 0 ? '+' : '') + x.toFixed(2).replace('-', '−')
const verdict = computed(() => {
  const { net, dd, both } = change.value
  if (method.value === against.value) return '当前比较基准'
  if (both) return '多赚且回撤更小'
  if (net < 0 && dd > 0) return '少赚且回撤更大'
  return net > 0 ? '收益增加，回撤未降' : dd < 0 ? '回撤减小，收益未增' : '未同时改善'
})
</script>

<template>
  <main class="qp-publication seat-study">
    <header>
      <div class="pub-row">
        <h1>ETF 满仓时，<span class="question">等空位还是换仓？</span></h1>
        <div class="pub-links"><router-link to="/research/combined">30 万组合</router-link>
          <router-link to="/research/combined?plan=etf">大行情与利润回吐</router-link>
          <router-link to="/research/decision">交易决策 →</router-link></div>
      </div>
      <p class="pub-caption">{{ report.dates[0] }} 至 {{ report.dates[report.dates.length - 1] }} · 30 万元历史模拟 · 含浮动盈亏与个人成本 · 未提款</p>
    </header>
    <div class="pub-row controls">
      <div class="pub-options accounts" role="group" aria-label="模拟资金分配">
        <button v-for="id in bookKeys" :key="id" :aria-label="books[id]" :aria-pressed="book === id" @click="book = id"><template v-for="(part, i) in books[id].split('＋')" :key="part"><span class="part">{{ i ? '＋' : '' }}{{ part }}</span></template></button>
      </div>
      <label>执行情景<select v-model="cost" aria-label="执行情景"><option v-for="id in conditionKeys" :key="id" :value="id">{{ conditions[id] }}</option></select></label>
    </div>
    <section class="pub-banner seat-hero" aria-live="polite" aria-label="当前情景">
      <div class="pub-row">
        <h2>{{ methods[method] }} · {{ verdict }}</h2>
        <span class="seat-ref">对照为{{ methods[against] }}</span>
      </div>
      <div class="pub-summary">
        <div>全期净盈亏（元）<strong>{{ gain(result.net) }}</strong></div>
        <div>最大回撤<strong>{{ pct(result.dd) }}</strong></div>
        <div>净盈亏差额（元）<strong :class="change.net < 0 ? 'pub-minus' : 'pub-plus'">{{ gain(change.net) }}</strong></div>
        <div>回撤变化（百分点）<strong :class="change.dd > 0 ? 'pub-minus' : 'pub-plus'">{{ points(change.dd) }}</strong></div>
      </div>
      <div class="seat-risk">
        <p v-if="rate.trough">最大跌幅发生在 {{ rate.peak }} 至 {{ rate.trough }}，从高点回落 <b>{{ money(result.drop) }} 元</b>。</p>
        <p v-if="cash.amount > result.drop">按金额看，{{ report.dates[cash.peak] ?? '期初' }} 至 {{ report.dates[cash.low] }} 回落最多，达 <b>{{ money(cash.amount) }} 元</b>。</p>
        <p>对照净盈亏 {{ gain(baseline.result.net) }} 元，最大回撤 {{ pct(baseline.result.dd) }}，对应 {{ money(baseline.result.drop) }} 元。<template v-if="refCash.amount > baseline.result.drop">按金额最多回落 {{ money(refCash.amount) }} 元。</template></p>
      </div>
    </section>
    <div class="pub-row controls">
      <label>查看方案<select v-model="method" aria-label="查看方案"><option v-for="id in methodKeys" :key="id" :value="id">{{ methods[id] }}</option></select></label>
      <div class="pub-options" role="group" aria-label="选择比较基准">
        <span>对照</span>
        <button :aria-pressed="against === 'fixed'" @click="against = 'fixed'">原顺序持有</button>
        <button :aria-pressed="against === 'rank'" @click="against = 'rank'">只排序</button>
      </div>
    </div>
    <div class="pub-options seat-tabs" role="group" aria-label="研究明细">
      <button v-for="(v, id) in tabs" :key="id" :aria-pressed="tab === id" aria-controls="seat-detail" @click="tab = id">{{ v }}</button>
    </div>
    <div id="seat-detail">
      <template v-if="tab === 'comparison'">
        <section class="pub-panel seat-note">
          <h2>模拟账户维持原规则</h2>
          <p>排序择弱换仓比{{ methods[against] }}{{ primary.diff.net >= 0 ? '多赚' : '少赚' }} <b>{{ money(Math.abs(primary.diff.net)) }} 元</b>，回撤变化 {{ points(primary.diff.dd) }} 个百分点。暂不把提前卖出用于账户。</p>
          <p>等原持仓到期，净赚 <b>{{ money(wait.net) }} 元</b>，回撤 {{ pct(wait.dd) }}。比只排序{{ vsRank.net >= 0 ? '多赚' : '少赚' }} {{ money(Math.abs(vsRank.net)) }} 元，比原顺序{{ vsFixed.net >= 0 ? '多赚' : '少赚' }} {{ money(Math.abs(vsFixed.net)) }} 元。</p>
          <p v-if="book === 'base'">与原顺序相比，等空位方案中 ETF 盈亏变化 {{ gain(wait.etf_gain - rows[0].result.etf_gain) }} 元，个股盈亏变化 {{ gain(wait.stock_gain - rows[0].result.stock_gain) }} 元。共用现金会改变个股成交，分项取整可能有尾差。</p>
        </section>
        <section class="pub-panel">
          <div class="pub-row"><h2>七种做法，哪种能同时改善？</h2><small>点方案名查看详情 · 金额为元</small></div>
          <table class="seat-table" aria-label="全成本方案对比">
            <thead><tr><th>处理方式</th><th>净盈亏</th><th>最大回撤</th><th>盈亏差额</th><th>回撤差<br>百分点</th><th>同时改善</th></tr></thead>
            <tbody>
              <tr v-for="x in comparison" :key="x.label" :class="{ chosen: x.label === method }">
                <th scope="row"><button :aria-pressed="method === x.label" @click="method = x.label">{{ methods[x.label] }}</button></th>
                <td>{{ money(x.net) }}</td><td>{{ pct(x.dd) }}</td>
                <td>{{ gain(x.diff.net) }}</td><td>{{ points(x.diff.dd) }}</td>
                <td :class="{ 'pub-profit': x.diff.both }">{{ x.label === against ? '对照' : x.diff.both ? '是' : '否' }}</td>
              </tr>
            </tbody>
          </table>
          <p>相对{{ methods[against] }}，净盈亏严格增加且最大回撤率严格降低，才算同时改善。每笔原计划持有 20 个交易日。原顺序为代码升序，排序按前一收盘可知的 20 日复权涨幅从高到低。</p>
        </section>
        <section class="pub-panel">
          <h2>{{ methods[method] }}对比{{ methods[against] }} · {{ count }} / {{ tested.length }} 组同时改善</h2>
          <p>其中 {{ cashCount }} 组按人民币计算的最大回落也变小。盈亏和回撤的差额均使用同一行的资金与成本。12 组共享同一段行情，有些基准不受延迟影响，不能当作独立胜率。</p>
          <div class="stress-grid">
            <div v-for="key in bookKeys" :key="key">
              <h3>{{ books[key] }}</h3>
              <p>净盈亏差额（元） / 回撤差（百分点）</p>
              <button v-for="x in tested.filter(v => v.book === key)" :key="x.cost"
                      :class="{ good: x.both }" :aria-pressed="x.book === book && x.cost === cost"
                      @click="book = x.book; cost = x.cost">
                <span>{{ conditions[x.cost] }}</span><b>{{ gain(x.net) }} / {{ points(x.dd) }}</b><span class="badge">{{ x.both ? '同时改善' : '未同时改善' }}</span>
              </button>
            </div>
          </div>
          <p>滑点加倍只涉及 ETF。晚买一天只延后满仓后保留的候选，不改原始买单和卖出日。点情景切换上方结果。</p>
        </section>
      </template>
      <SeatEvidence v-else-if="tab === 'seats'" :report="report" :trial="selected" :ref-trial="baseline" />
      <SeatLedger v-else :dates="report.dates" :trial="selected" :ref-trial="baseline" :book="book" :cost="cost" />
    </div>
    <aside class="pub-panel limits">
      <h2>这些数字能说明什么？</h2>
      <p>账户共 {{ report.dates.length }} 个收盘，40 只 ETF 从 {{ report.eligible }} 才具备原始全池申请条件。早期样本没有合格日。本轮用已知结果的历史样本做对照，存在固定标的池、事后修订和行情集中影响，未证明以后也能获利。</p>
      <p>没有完整的逐日原始风控档案，假设当时信息及时且风控允许。成本采用项目情景，个人实际开支待确认。策略、个股规则、运行账本均未改动。</p>
    </aside>
  </main>
</template>

<style scoped>
.seat-study, #seat-detail { display:grid; grid-template-columns:minmax(0,1fr); gap:15px; overflow-wrap:anywhere }
.seat-study label,.controls { display:flex; align-items:center; flex-wrap:wrap; gap:8px }
.seat-study select { margin:0 }
.question,.part { white-space:nowrap }
.seat-ref { color:#b2eadd }
.seat-hero strong { white-space:nowrap; font-size:clamp(17px,2vw,26px) }
.seat-note { background:#f0f8f6; border-left:4px solid #05756b; gap:7px }
.seat-note p { font-size:15px; color:#214b4c }
.seat-tabs { border-bottom:1px solid var(--line); padding-bottom:10px }
.seat-tabs button { flex:1; padding:8px 3px }
.seat-study :deep(dl div) { gap:10px }
.seat-study :deep(dd) { text-align:right; white-space:nowrap }
.stress-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,290px),1fr)); gap:15px }
.stress-grid button { display:grid; width:100%; grid-template-columns:1fr auto; margin-top:6px; text-align:left; padding:8px; font-size:13px; align-items:center; gap:2px 6px }
.stress-grid h3 { font-size:15px }
.stress-grid p, .badge { font-size:12px }
.stress-grid b { grid-row:span 2; white-space:nowrap }
.stress-grid .good { color:var(--accent) }
.stress-grid [aria-pressed=true] { background:#eef5fa; border-color:#426581; box-shadow:inset 3px 0 #426581 }
.limits { background:#f6f9fb }
@media(max-width:760px) {
  .controls { justify-content:flex-start }
  .accounts { display:grid; width:100%; grid-template-columns:repeat(3,1fr); align-items:stretch }
  .accounts button { font-size:13px; padding:6px 3px; line-height:1.45 }
  .seat-table thead { display:none }
  .seat-table tr { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); border-bottom:1px solid var(--line); padding:7px 5px }
  .seat-table th,.seat-table td { border:none; padding:2px; text-align:left; font-size:13px }
  .seat-table th { grid-column:1; grid-row:1 }
  .seat-table th button { font-size:14px; padding:0 }
  .seat-table td:last-child { grid-column:2; grid-row:1; text-align:right }
  .seat-table td::before { display:block; color:var(--muted); font-size:12px }
  .seat-table td:nth-child(2)::before { content:"净盈亏（元）" }
  .seat-table td:nth-child(3)::before { content:"最大回撤" }
  .seat-table td:nth-child(4)::before { content:"差额（元）" }
  .seat-table td:nth-child(5)::before { content:"回撤差（百分点）" }
  .seat-table td:last-child::before { display:inline; content:"同时改善 " }
}
@media(max-width:450px) {
  .part { display:block }
  .question { display:block }
  .seat-tabs button { font-size:12px }
  .seat-hero { padding:15px; gap:12px }
  .seat-hero .pub-summary { gap:10px 5px; font-size:12px }
  .seat-hero strong { font-size:16px }
  .seat-study :deep(dl div:last-child) { font-size:15px }
}
</style>
