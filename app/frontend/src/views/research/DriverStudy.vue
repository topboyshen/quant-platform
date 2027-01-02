<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'
import { books, type Book } from './etfReport'
import { drawdown, gain, money, pct } from './resultLibrary'
import { bookKeys, cashFall } from './seatReport'
import {
  actions, comparisons, difference, driverCsv, environments, modes, months, points, title,
  type DriverReport, type Environment,
} from './driverReport'
import DriverEvidence from './DriverEvidence.vue'

const props = defineProps<{ report: DriverReport; hasDurability?: boolean }>()
const { query } = useRoute()
const book = ref<Book>(bookKeys.find(k => query.book === k) ?? 'base')
const mode = ref<Environment>(modes.find(k => query.cost === k) ?? 'standard')
const mask = ref(typeof query.mask === 'string' && /^(?:[0-9]|1[0-5])$/.test(query.mask) ? Number(query.mask) : 12)
const presets = [{ id: 0, label: '原规则' }, { id: 15, label: '四项全开' }, { id: 12, label: '等空位＋保护利润' }]
const rows = computed(() => props.report.books[book.value][mode.value])
const base = computed(() => rows.value[0])
const current = computed(() => rows.value[mask.value])
const result = computed(() => current.value.result)
const diff = computed(() => difference(current.value, base.value))
const combined = computed(() => difference(rows.value[15], base.value))
const time = computed(() => months(props.report.dates, result.value, base.value.result))
const tests = computed(() => comparisons(props.report, mask.value))
const count = computed(() => tests.value.filter(d => d.both).length)
const fall = computed(() => drawdown(result.value.curve, props.report.dates))
const cash = computed(() => cashFall(result.value.curve))
const reference = computed(() => mask.value === 0 ? '原顺序买入，持有 20 日' :
  diff.value.both ? '多赚且回撤更小' : diff.value.net > 0 ? '多赚，回撤未降' :
    diff.value.dd < 0 ? '回撤减小，收益未增' : '收益与回撤未同时改善')
const heading = computed(() => presets.find(p => p.id === mask.value)?.label ?? title(mask.value))
const options = ref<HTMLElement>()
function choose(id: number) {
  mask.value = id
  options.value?.scrollIntoView?.({ block: 'start' })
  options.value?.focus({ preventScroll: true })
}
function download() {
  const a = document.createElement('a')
  a.href = URL.createObjectURL(new Blob([driverCsv(props.report)], { type: 'text/csv;charset=utf-8' }))
  a.download = 'ETF收益拆解-192组历史模拟.csv'
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 1000)
}
</script>

<template>
  <main class="qp-publication drivers">
    <header>
      <div class="pub-row">
        <h1>ETF 收益拆解<span>哪一步多赚了钱？</span></h1>
        <div class="pub-links">
          <router-link v-if="hasDurability" to="/research/combined?plan=durability">ETF 收益持续性 →</router-link>
          <router-link to="/research/combined">30 万组合</router-link>
          <router-link to="/research/combined?plan=seats">席位与换仓</router-link>
          <router-link to="/research/decision">交易决策 →</router-link>
        </div>
      </div>
      <p class="pub-caption">{{ report.dates[0] }} 至 {{ report.dates[report.dates.length - 1] }} · 30 万元历史模拟 · 含浮动盈亏、交易费和假设个人成本 · 未提款</p>
    </header>
    <div ref="options" tabindex="-1" class="driver-settings" aria-label="选择历史情景">
      <div class="pub-row">
        <div class="pub-options presets" role="group" aria-label="快速对比">
          <button v-for="p in presets" :key="p.id" :aria-pressed="mask === p.id" @click="mask = p.id">{{ p.label }}</button>
        </div>
        <div class="selectors">
          <select v-model="book" aria-label="模拟资金分配"><option v-for="key in bookKeys" :key="key" :value="key">{{ books[key] }}</option></select>
          <select v-model="mode" aria-label="执行情景"><option v-for="key in modes" :key="key" :value="key">{{ environments[key] }}</option></select>
        </div>
      </div>
      <div class="switches" role="group" aria-label="组合四项规则">
        <button v-for="a in actions" :key="a.bit" :aria-pressed="!!(mask & a.bit)" :aria-label="a.title" @click="mask ^= a.bit">
          <b><i aria-hidden="true">{{ mask & a.bit ? '✓' : '' }}</i>{{ a.title }}</b>
          <small>{{ a.note }}</small>
        </button>
      </div>
    </div>
    <section class="pub-banner" aria-label="所选结果" aria-live="polite">
      <div class="pub-row">
        <h2>{{ heading }}</h2>
        <b>{{ reference }}</b>
      </div>
      <div class="pub-summary">
        <div>全期净盈亏（元）<strong>{{ gain(result.net) }}</strong></div>
        <div>最大回撤率<strong>{{ pct(result.dd) }}</strong></div>
        <div>较原规则（元）<strong :class="diff.net < 0 ? 'pub-minus' : 'pub-plus'">{{ gain(diff.net) }}</strong></div>
        <div>回撤变化（百分点）<strong :class="diff.dd > 0 ? 'pub-minus' : 'pub-plus'">{{ points(diff.dd) }}</strong></div>
      </div>
      <p>同条件原规则净盈亏 {{ gain(base.result.net) }} 元，最大回撤率 {{ pct(base.result.dd) }}。变化按未取整的回撤率计算。
        <template v-if="fall.trough">所选方案从 {{ fall.peak }} 到 {{ fall.trough }} 回落 {{ money(result.drop) }} 元。</template>
        <template v-if="cash.amount > result.drop + .005">单看金额，最大回落为 {{ money(cash.amount) }} 元。</template>
      </p>
    </section>
    <div class="takeaways">
      <section class="pub-panel">
        <h2>{{ book === 'base' ? '账户盈亏来自哪里？' : 'ETF 交易赚了多少？' }}</h2>
        <dl>
          <div><dt>ETF 净贡献</dt><dd>{{ gain(result.etf_gain) }} 元</dd></div>
          <div v-if="book === 'base'"><dt>个股净贡献</dt><dd>{{ gain(result.stock_gain) }} 元</dd></div>
          <div><dt>个人开支和时间</dt><dd>{{ money(-result.overhead - result.time_cost) }} 元</dd></div>
          <div><dt>全期净盈亏</dt><dd>{{ gain(result.net) }} 元</dd></div>
        </dl>
        <p v-if="mask">相对原规则，ETF {{ gain(diff.etf) }} 元<template v-if="book === 'base'">，个股 {{ gain(diff.stock) }} 元</template>。<template v-if="book === 'base'">两类资产共用现金。<template v-if="current.info.stock_locked">期末 {{ current.info.stock_locked }} 笔个股卖出受阻，已按估值计入。</template></template></p>
        <p v-else>原规则按代码和来源周排队，满仓时放弃新单。第 20 个交易日收盘卖出。</p>
      </section>
      <section class="pub-panel check-month">
        <template v-if="mask">
          <h2>扣掉贡献最大的一个月呢？</h2>
          <p v-if="time.largest.value > 0">{{ time.largest.month }} 单月相对原规则多赚 <b>{{ money(time.largest.value) }} 元</b>。其余月份合计差额</p>
          <p v-else>没有跑赢原规则的月份。全期合计差额</p>
          <strong :class="time.excluding < 0 ? 'pub-loss' : 'pub-profit'">{{ gain(time.excluding) }} 元</strong>
          <p>同一段行情下，3 种资金分配 × 4 种成交条件中，<b>{{ count }} / 12</b> 组同时多赚、回撤更小。这些对照共享行情，不能当成未来胜率。</p>
        </template>
        <template v-else>
          <h2>怎么读这份报告？</h2>
          <p>打开上方任一选项，查看同样 30 万元在相同成本和执行条件下的变化。所有金额均为全期累计。</p>
          <p>默认展示从 16 种组合里事后找出的「等空位＋保护利润」。原先最想知道的是四项全开有没有帮助。</p>
        </template>
      </section>
    </div>
    <div class="driver-note">
      <b>四项全开能多赚吗？</b>
      按当前资金和执行条件，四项全开相对原规则 {{ gain(combined.net) }} 元，其中 ETF {{ gain(combined.etf) }} 元<template v-if="book === 'base'">，个股 {{ gain(combined.stock) }} 元</template>。默认的两项组合是看过 16 种结果后选出的例子。历史优势集中在少数月份，模拟账户沿用原规则。
    </div>
    <DriverEvidence :report="report" :book="book" :mode="mode" :mask="mask" @choose="choose" />
    <footer class="pub-row">
      <p class="pub-caption">使用同一批 {{ report.signals }} 条 ETF 信号。假设历史信号及时到达且风控放行，实际成交可能不同。</p>
      <button @click="download">下载 192 组对照 CSV</button>
    </footer>
  </main>
</template>

<style scoped>
h1 span { font-size:.7em; color:var(--muted); display:inline-block; margin-left:.65em }
.driver-settings { display:grid; gap:12px; scroll-margin-top:18px }
.selectors,.presets { display:flex; gap:6px; flex-wrap:wrap }
.selectors select { margin:0 }
.switches,.takeaways { display:grid; gap:10px; grid-template-columns:repeat(4,minmax(0,1fr)) }
.switches button { text-align:left; line-height:1.45; padding:11px; border-radius:10px }
.switches b { display:flex; gap:7px; align-items:center }
.switches i { display:grid; place-content:center; font-style:normal; width:17px; height:17px; border:1px solid #98aebd; border-radius:4px }
.switches button[aria-pressed=true] { border-color:var(--accent); background:#eff9f6; color:var(--accent) }
.switches button[aria-pressed=true] i { background:var(--accent); color:#fff; border-color:var(--accent) }
.switches small { display:block; margin-top:4px; font-size:13px }
.takeaways { grid-template-columns:repeat(2,minmax(0,1fr)); gap:16px }
.takeaways dl div { gap:6px; flex-wrap:wrap }
.takeaways dd { margin-left:auto }
.check-month { background:#f5f8fa }
.check-month strong { line-height:1.1 }
.driver-note { border-left:3px solid #c88b34; background:#fff8ec; padding:12px 16px; font-size:14px }
.driver-note b { display:block; color:#724e17 }
@media(max-width:860px){
  .switches { grid-template-columns:repeat(2,minmax(0,1fr)); gap:7px }
  .switches button { font-size:14px; padding:8px }
  .takeaways { grid-template-columns:1fr; gap:12px }
}
@media(max-width:540px){
  h1 span { display:block; margin:2px 0 }
  .selectors { width:100%; display:grid; grid-template-columns:1.1fr 1fr }
  .selectors select { font-size:12px; padding:7px 3px; width:100% }
  .presets { display:grid; width:100%; grid-template-columns:1fr 1.1fr 1.85fr }
  .presets button { padding:7px 1px; font-size:12px }
  .switches small { font-size:12px }
  .pub-banner .pub-row { gap:3px; align-items:start; flex-direction:column }
  .takeaways dl div:last-child { font-size:15px }
}
@media(max-width:375px){
  .selectors { grid-template-columns:1fr }
  .pub-summary strong { font-size:15px; overflow-wrap:anywhere }
}
</style>
