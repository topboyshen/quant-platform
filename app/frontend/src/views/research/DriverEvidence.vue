<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import AccountCurve from './AccountCurve.vue'
import { books, type Book } from './etfReport'
import { drawdown, gain, money, pct } from './resultLibrary'
import { bookKeys } from './seatReport'
import {
  comparisons, contributions, difference, efficiency, environments, modes, months, points, title,
  type DriverReport, type Environment,
} from './driverReport'

const props = defineProps<{ report: DriverReport; book: Book; mode: Environment; mask: number }>()
defineEmits<{ choose: [id: number] }>()
const views = { time: '收益分布', rules: '16 种组合', tests: '12 组对照', parts: '四项贡献', costs: '资金与费用' }
const { query } = useRoute()
const view = ref<keyof typeof views>((Object.keys(views) as (keyof typeof views)[]).find(k => query.view === k) ?? 'time')
const dates = props.report.dates
const sessions = dates.length - dates.indexOf(props.report.eligible)
const rows = computed(() => props.report.books[props.book][props.mode])
const selected = computed(() => rows.value[props.mask])
const info = computed(() => selected.value.info)
const result = computed(() => selected.value.result)
const original = computed(() => rows.value[0])
const account = computed(() => ({ ...result.value, ...drawdown(result.value.curve, dates), start: dates[0], end: dates[dates.length - 1] }))
const time = computed(() => months(dates, result.value, original.value.result))
const bars = computed(() => time.value.values.filter(p => p.month >= props.report.eligible.slice(0, 7)))
const scale = computed(() => Math.max(1, ...bars.value.map(p => Math.abs(p.value))))
const month = ref(0)
watch(bars, values => {
  month.value = Math.max(0, values.findIndex(p => p.month === time.value.largest.month))
}, { immediate: true })
const paths = computed(() => rows.value.map((p, id) => ({
  id, name: title(id), result: p.result, change: difference(p, original.value),
  count: comparisons(props.report, id).filter(d => d.both).length,
})))
const tests = computed(() => bookKeys.map(book => ({
  book, cases: modes.map(mode => {
    const set = props.report.books[book][mode]
    return { mode, ...difference(set[props.mask], set[0]), other: months(dates, set[props.mask].result, set[0].result).excluding }
  }),
})))
const parts = computed(() => contributions(rows.value))
const cap = computed(() => props.book === 'etf30' ? 300000 : 210000)
const used = computed(() => [selected.value, original.value].map(p => {
  const v = efficiency(p)
  return { rate: pct(p.info.capital_days / (cap.value * sessions)), earned: v === null ? '无持仓' : gain(v) + ' 元' }
}))
</script>

<template>
  <div class="pub-options views" role="group" aria-label="研究明细">
    <button v-for="(label, id) in views" :key="id" :aria-pressed="view === id" @click="view = id">{{ label }}</button>
  </div>
  <section v-if="view === 'time'" class="pub-panel distribution">
    <template v-if="mask">
      <h2>每月比原规则多赚或少赚多少？</h2>
      <div class="pub-row">
        <span>2025 年 {{ gain(time.a) }} 元</span>
        <span>2026 年截至样本末 {{ gain(time.b) }} 元</span>
        <span>共 {{ time.behind }} 个月落后</span>
      </div>
      <div class="bars" role="group" aria-label="每月增量">
        <button v-for="(p, i) in bars" :key="p.month" :title="p.month + ' ' + gain(p.value) + ' 元'" :aria-label="p.month + ' ' + gain(p.value) + ' 元'"
          :aria-pressed="month === i" @click="month = i" @focus="month = i">
          <i :class="{ loss: p.value < 0 }" :style="{ height: 47 * Math.abs(p.value) / scale + '%' }" />
        </button>
      </div>
      <div class="pub-row reset">
        <small>{{ bars[0].month }}</small>
        <output :class="bars[month].value < 0 ? 'pub-loss' : 'pub-profit'">{{ bars[month].month }} {{ gain(bars[month].value) }} 元</output>
        <small>{{ bars[bars.length - 1].month }}</small>
      </div>
      <p>点击柱子看当月。零线上方表示多赚，下方表示少赚。按两条曲线当月净值变化之差计算，含浮盈浮亏。扣掉最大贡献月只减去当月差额，保留所有交易。</p>
    </template>
    <AccountCurve :dates="dates" :account="account" :baseline="mask ? original.result.curve : undefined" baseline-label="原规则" />
    <p>从 {{ report.eligible }} 起可申请买入 ETF。此前也计个人开支。曲线按收盘估值，未扣尚未发生的卖出费。</p>
  </section>
  <section v-else-if="view === 'rules'" class="pub-panel all">
    <h2>{{ books[book] }} · {{ environments[mode] }}</h2>
    <p>点规则名称切换上方结果。最后一列统计 12 组同源对照中净盈亏增加且最大回撤率下降的次数。</p>
    <table aria-label="全部组合"><thead><tr><th>规则</th><th>净盈亏（元）</th><th class="wide">较原规则（元）</th><th>回撤率</th><th>同时改善</th></tr></thead>
      <tbody>
        <tr v-for="p in paths" :key="p.id" :class="{ chosen: mask === p.id }">
          <th scope="row"><button :aria-pressed="mask === p.id" @click="$emit('choose', p.id)">{{ p.name }}</button></th>
          <td>{{ gain(p.result.net) }}</td><td class="wide">{{ gain(p.change.net) }}</td>
          <td>{{ pct(p.result.dd) }}</td><td>{{ p.id ? p.count + '/12' : '基准' }}</td>
        </tr>
      </tbody>
    </table>
  </section>
  <section v-else-if="view === 'tests'" class="pub-panel conditions">
    <h2>{{ title(mask) }} · 执行条件变了会怎样？</h2>
    <p>每行都和同一账户、同一条件的原规则比较，金额单位为元。末列扣掉该行贡献最大的月份。晚一天只推迟 ETF 首次申请，个股申请和卖出指令按原时点执行。</p>
    <table aria-label="执行条件比较"><thead><tr><th>执行条件</th><th>盈亏差</th><th>回撤变化<br>（百分点）</th><th>其余月份</th></tr></thead>
      <tbody v-for="group in tests" :key="group.book">
        <tr><th scope="rowgroup" colspan="4">{{ books[group.book] }}</th></tr>
        <tr v-for="t in group.cases" :key="t.mode" :class="{ chosen: group.book === book && t.mode === mode }">
          <th scope="row">{{ environments[t.mode] }}</th>
          <td :class="t.net < 0 ? 'pub-loss' : 'pub-profit'">{{ gain(t.net) }}</td>
          <td>{{ points(t.dd) }}</td><td>{{ gain(t.other) }}</td>
        </tr>
      </tbody>
    </table>
  </section>
  <section v-else-if="view === 'parts'" class="pub-panel parts">
    <h2>四项全开时，各自贡献多少？</h2>
    <p>按{{ books[book] }}、{{ environments[mode] }}计算。单独增加一项与四项合用时的效果不同。平均贡献把四项按 24 种顺序依次加入，取每一项带来的平均变化。</p>
    <table aria-label="规则贡献"><thead><tr><th>规则</th><th>单独加入</th><th>平均贡献</th><th class="wide">其中 ETF</th><th class="wide">其中个股</th><th>同时改善</th></tr></thead>
      <tbody>
        <tr v-for="p in parts" :key="p.bit">
          <th scope="row">{{ p.title }}</th><td>{{ gain(p.single.net) }}</td>
          <td>{{ gain(p.net) }}</td><td class="wide">{{ gain(p.etf) }}</td><td class="wide">{{ gain(p.stock) }}</td><td>{{ p.paired }}/8</td>
        </tr>
      </tbody>
    </table>
    <p>金额单位为元。四项平均贡献合计 {{ gain(difference(rows[15], original).net) }} 元。每次保持另三项不变，比较开关前后，末列统计 8 对里同时多赚且回撤率下降的次数。</p>
  </section>
  <div v-else class="take-costs">
    <section class="pub-panel">
      <h2>资金使用效率</h2>
      <dl>
        <div><dt>ETF 额度</dt><dd>{{ money(cap) }} 元</dd></div>
        <div><dt>首次申请 / 过期 / 待定</dt><dd>{{ info.attempts }} / {{ info.expired }} / {{ info.pending }}</dd></div>
        <div><dt>其中等待突破后才申请</dt><dd>{{ info.deferred }} 笔</dd></div>
        <div><dt>重试成交 / 登记</dt><dd>{{ info.retry_buys }} / {{ info.retries }}</dd></div>
        <div><dt>买入 / 已卖 / 其中保护退出</dt><dd>{{ info.buys }} / {{ result.trades_etf }} / {{ info.protected }}</dd></div>
        <div><dt>ETF 额度平均占用率</dt><dd>{{ used[0].rate }}</dd></div>
        <div><dt>每万元占用 20 日</dt><dd>{{ used[0].earned }}</dd></div>
      </dl>
      <p>原规则占用 {{ used[1].rate }}，每万元占用 20 日盈亏 {{ used[1].earned }}。平均占用按 {{ sessions }} 个可申请日计算，含买卖两日。以 ETF 交易净贡献除以成本占用的元日数，按一万元 × 20 日换算，未分摊个人开支。</p>
    </section>
    <section class="pub-panel">
      <h2>全期账单（元）</h2>
      <dl>
        <div><dt>扣费前盈亏</dt><dd>{{ gain(result.gross) }}</dd></div>
        <div><dt>ETF 佣金</dt><dd>{{ money(-info.commission) }}</dd></div>
        <div><dt>ETF 滑点</dt><dd>{{ money(-info.slippage) }}</dd></div>
        <div><dt>个股交易费税及滑点</dt><dd>{{ money(-info.stock_cost) }}</dd></div>
        <div><dt>个人开支和时间折价</dt><dd>{{ money(-result.overhead - result.time_cost) }}</dd></div>
        <div><dt>全期净盈亏</dt><dd>{{ gain(result.net) }}</dd></div>
      </dl>
      <p>如再预留期末卖出费，净盈亏 {{ gain(info.reserve) }} 元。<template v-if="book === 'base'">期末 {{ info.stock_open }} 笔个股未卖，其中 {{ info.stock_locked }} 笔退出受阻，受阻部分按估值计入 {{ gain(info.locked_gain) }} 元。预留费用不能保证可以卖出。</template></p>
      <p>假设期初 600 元，32 个整月每月现金 150 元、时间 150 元。分项独立四舍五入，合计可能有分位差。</p>
    </section>
  </div>
  <details class="rules-note">
    <summary>交易顺序、价格和费用怎么算？</summary>
    <p>同一笔 30 万元，混合账户 ETF 最多 3 笔、每笔含费最多 7 万元，个股各 3 万元。ETF 先申请，保留个股额度，卖出款和空位次日才可用。纯 ETF 账户也最多 3 笔。默认按代码和来源周排队，收盘后发出申请，次日开盘买入，买入算第 1 日，第 20 日收盘卖出。</p>
    <p>等突破从信号收盘起最多看 5 个收盘，须严格高于前 20 日复权收盘高点。强者先买按申请前一收盘的 20 日复权涨幅排序。等空位只给未持有、20 日涨幅为正且不低于 10 日均线的最强候选一次机会，在原定到期后的开盘重试。保护利润在前 19 日内，含权益毛收益曾达 10% 后从收盘峰值回落至少 5%，下一开盘卖出，可能跳空。</p>
    <p>按原始价记账并处理分红和拆分。ETF 每侧滑点 0.05%（加倍时为 0.10%），佣金按滑点后金额的 0.03%，最低 5 元。个股每侧滑点 0.10%，佣金 0.03% 且最低 5 元，另计过户费 0.001%、卖出印花税 0.05% 和估算红利税。</p>
  </details>
</template>

<style scoped>
.views { border-bottom:1px solid var(--line); padding-bottom:10px }
.views button { flex:1 0 auto }
.bars { position:relative; display:flex; height:156px; gap:3px; background:linear-gradient(transparent calc(50% - 1px),#a4bcca calc(50% - 1px),#a4bcca 50%,transparent 50%) }
.bars button { flex:1; position:relative; padding:0; background:transparent; border:0; border-radius:3px }
.bars button[aria-pressed=true],.bars button:hover { background:#19516d12 }
.bars i { position:absolute; bottom:50%; left:12%; right:12%; background:var(--accent); border-radius:3px 3px 0 0 }
.bars i.loss { top:50%; bottom:auto; background:#c46a43; border-radius:0 0 3px 3px }
.reset { gap:6px; font-weight:600 }
.take-costs { display:grid; gap:14px; grid-template-columns:repeat(2,minmax(0,1fr)) }
.take-costs dl div { gap:4px; flex-wrap:wrap }
.take-costs dd { margin-left:auto }
.rules-note { font-size:14px; color:var(--muted) }
.rules-note p { padding:8px 0 }
.all th:first-child { width:36% }
.all th:last-child,.parts th:last-child { width:11% }
.conditions th:first-child { width:32% }
@media(max-width:800px){
  .take-costs { grid-template-columns:1fr }
  .wide { display:none }
  .all th:first-child { width:35% }
  .all th:nth-child(2) { width:29% }
  .all th:last-child,.parts th:last-child { width:16% }
  .parts th:first-child { width:22% }
  .conditions th:first-child,.conditions th:nth-child(3) { width:21% }
}
@media(max-width:510px){
  .reset { font-size:13px }
  .reset small { font-size:11px }
  .take-costs dl div:last-child { font-size:14px }
  .pub-panel table,.pub-panel th button { font-size:12px; overflow-wrap:anywhere }
  .pub-panel td { padding-inline:0; letter-spacing:-.3px }
  .bars { gap:1px }
}
@media(max-width:375px){
  .pub-panel td { font-size:11px }
}
</style>
