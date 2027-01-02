<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'
import { books, type Book, type EtfReport } from './etfReport'
import { gain, pct } from './resultLibrary'
import EtfCoverage from './EtfCoverage.vue'
import EtfGiveback from './EtfGiveback.vue'
import EtfExits from './EtfExits.vue'

const props = defineProps<{ report: EtfReport; hasSeats?: boolean }>()
const route = useRoute()
const pages = { capture: '行情抓到了多少', profit: '利润回吐在哪', exit: '换个卖法会怎样' }
const tab = ref<keyof typeof pages>(route.query.view === 'exit' || route.query.view === 'profit' ? route.query.view : 'capture')
const selected = ref<Book>(route.query.book === 'etf21' || route.query.book === 'etf30' ? route.query.book : 'base')
const data = computed(() => props.report.books[selected.value])
const standard = computed(() => data.value.trials.standard)
const fixed = computed(() => standard.value[0].result)
const delayed = computed(() => data.value.trials.delay[3].result.net - data.value.trials.delay[0].result.net)
const change = (i: number) => standard.value[i].result.net - fixed.value.net
const grade = (n: number) => n < 0 ? 'pub-minus' : 'pub-plus'
</script>

<template>
  <main class="qp-publication etf-report">
    <header>
      <div class="pub-row">
        <h1>ETF 大行情与利润回吐</h1>
        <div class="pub-links">
          <router-link to="/research/combined">组合测算</router-link>
          <router-link v-if="hasSeats" to="/research/combined?plan=seats">满仓等还是换？</router-link>
          <router-link to="/research/decision">交易决策 →</router-link>
        </div>
      </div>
      <p class="pub-caption">{{ report.dates[0] }} 至 {{ report.dates[report.dates.length - 1] }} · 30 万元历史模拟，含浮动盈亏。运行账户仍按原规则执行。</p>
    </header>
    <div class="pub-options accounts" role="group" aria-label="模拟资金分配">
      <button v-for="(name, id) in books" :key="id" :aria-pressed="selected === id" @click="selected = id">
        {{ name }}<span v-if="id === 'base'"> · 现行</span>
      </button>
    </div>
    <section class="pub-banner summary" aria-label="标准费用下的退出对照" aria-live="polite">
      <h2>提前卖，能多留住利润吗？</h2>
      <div class="pub-summary">
        <div>固定 20 日净盈亏（元）<strong>{{ gain(fixed.net) }}</strong></div>
        <div>固定 20 日最大回撤<strong>{{ pct(fixed.dd) }}</strong></div>
        <div>转弱就卖的差额（元）<strong :class="grade(change(1))">{{ gain(change(1)) }}</strong></div>
        <div>强势延长的差额（元）<strong :class="grade(change(3))">{{ gain(change(3)) }}</strong></div>
      </div>
      <p>上方按标准费用，差额均与固定 20 日比较。强势延长只涉及 {{ standard[3].info.extended }} 笔 ETF，若信号卖出晚一天，差额变为
        <b :class="grade(delayed)">{{ gain(delayed) }} 元</b>。样本少，暂不能据此改卖出规则。</p>
    </section>
    <div class="pub-options views" role="group" aria-label="ETF 研究问题">
      <button v-for="(title, id) in pages" :key="id" :aria-pressed="tab === id" aria-controls="etf-detail" @click="tab = id">{{ title }}</button>
    </div>
    <div id="etf-detail" :key="selected">
      <EtfCoverage v-if="tab === 'capture'" :waves="data.waves" :dates="report.dates" :eligible="report.eligible" />
      <EtfGiveback v-else-if="tab === 'profit'" :profits="data.profits" />
      <EtfExits v-else :book="selected" :trials="data.trials" :dates="report.dates" />
    </div>
    <details class="pub-panel">
      <summary>样本范围、交易费用和局限</summary>
      <p>固定 40 只 ETF，收盘全部有价且各有至少 65 根日线后才接受信号。首个可买日 {{ report.eligible }}，此前只计个人开支。早期样本 2020-01 至 2022-10 没有全池齐备日，不能用来验证结果。标的选择和历史数据修订都会影响结论。</p>
      <p>按已封存的行情、分红和份额变动复算。缺少完整的当日风控和历史信号档案，假设当时允许交易且信息按时到达。周线金叉按来源周去重，次日开盘按整手模拟，ETF 优先、最多三笔，各用 ETF 额度的三分之一。买入日算第 1 日。开盘卖出释放的额度和现金最早下个交易日才能用于新买入。</p>
      <p>ETF 标准单边滑点 0.05%，按滑点后金额计佣金。个股单边滑点 0.10%，按原金额计佣金，另计过户费、卖出印花税和假设的红利税。两类每侧佣金 0.03%，最低 5 元。分配款计入净值，不重复投入。未卖持仓按收盘估值。日线不能证明委托可成交。</p>
      <p>全成本另扣期初 600 元及 32 个完整月各 300 元，每月现金支出和时间折价各 150 元，均为假设。未模拟提款。回撤按每日收盘扣费后净值计算。不同卖法会影响后续成交。历史情景无法保证未来收益。</p>
      <div class="pub-links">
        <router-link to="/research/capture">第十阶段 · 主线组合</router-link>
        <router-link to="/research/ledger">当前模拟账户</router-link>
      </div>
    </details>
  </main>
</template>

<style scoped>
.etf-report, #etf-detail { display:grid; grid-template-columns:minmax(0,1fr); gap:16px; overflow-wrap:anywhere }
header { display:grid; gap:6px }
.summary { gap:14px; background:linear-gradient(112deg,#123447,#104951) }
.summary .pub-summary { gap:12px }
.summary p { border-top:1px solid #3d6370; padding-top:12px }
.summary b { white-space:nowrap }
.views { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); padding:4px; background:#edf3f5; border-radius:10px }
.views button { border-color:transparent; padding:9px 3px; font-weight:600 }
.views button[aria-pressed=false] { background:transparent }
.views button[aria-pressed=true] { color:var(--accent); background:#fff; box-shadow:0 1px 5px #11374821 }
.etf-report :deep(dl div) { gap:12px }
.etf-report :deep(dd) { white-space:nowrap; text-align:right }
@media(max-width:740px) {
  .accounts button { font-size:13px; flex:auto; padding:7px }
  .accounts button:first-child { flex-basis:100% }
  .views { gap:2px }
  .views button { font-size:13px; text-wrap:balance; height:100% }
  .summary .pub-summary { font-size:13px; align-items:end }
  .summary strong { font-size:20px }
}
@media(max-width:410px) {
  .summary strong { font-size:17px }
  .summary .pub-summary, .views button { font-size:12px }
  .etf-report :deep(dl div) { font-size:14px }
}
</style>
