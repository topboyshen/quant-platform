<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'
import AccountCurve from './AccountCurve.vue'
import { environments, modes, points, type Environment } from './driverReport'
import { variants, type DurabilityReport, type Variant } from './durabilityReport'
import { compare, conditions, durabilityCsv, labels, minus, periods, rolling, rollingLength } from './durabilityView'
import { books, type Book } from './etfReport'
import { drawdown, gain, money, pct } from './resultLibrary'
import { bookKeys, cashFall } from './seatReport'

const props = defineProps<{ report: DurabilityReport }>()
const { query } = useRoute()
const book = ref<Book>(bookKeys.find(k => k === query.book) ?? 'base')
const mode = ref<Environment>(modes.find(k => k === query.cost) ?? 'standard')
const chosen = ref<Variant>(variants.find(k => k === query.case) ?? 'joint')
const settings = ref<HTMLElement>()
const group = computed(() => props.report.books[book.value][mode.value])
const pair = computed(() => group.value.paths[chosen.value])
const diff = computed(() => compare(pair.value))
const raw = computed(() => compare(group.value.paths.raw))
const verdict = computed(() => {
  const { net, dd } = diff.value
  const profit = net > 0 ? '净收益更高' : net < 0 ? '净收益更低' : '净收益相同'
  const loss = dd < 0 ? '最大回撤更小' : dd > 0 ? '最大回撤更大' : '最大回撤不变'
  return profit + '，' + loss
})
const options = computed(() => variants.map(id => ({
  id, ...compare(group.value.paths[id]),
  count: conditions(props.report, id).filter(row => row.both).length,
})))
const tests = computed(() => conditions(props.report, chosen.value))
const count = computed(() => tests.value.filter(row => row.both).length)
const years = computed(() => periods(props.report, pair.value))
const windows = computed(() => rolling(props.report, pair.value))
const winner = computed(() => chosen.value === 'winner' || chosen.value === 'bothWinner')
const event = computed(() => winner.value ? group.value.winner : group.value.trade)
const monthGain = computed(() => minus(raw.value.net, compare(group.value.paths.netMonth).net))
const account = computed(() => {
  const { dates } = props.report
  const { curve } = pair.value.plan
  return { curve, start: dates[0], end: dates[dates.length - 1], ...drawdown(curve, dates) }
})
const falls = computed(() => [pair.value.base, pair.value.plan].map((path, i) => ({
  name: i ? '等空位＋保护利润' : '原规则',
  ...drawdown(path.curve, props.report.dates), amount: cashFall(path.curve).amount,
})))
function select(id: Variant, nextBook = book.value, nextMode = mode.value) {
  chosen.value = id
  book.value = nextBook
  mode.value = nextMode
  settings.value?.scrollIntoView?.({ block: 'start' })
  settings.value?.focus({ preventScroll: true })
}
function download() {
  const a = document.createElement('a')
  a.href = URL.createObjectURL(new Blob([durabilityCsv(props.report)], { type: 'text/csv;charset=utf-8' }))
  a.download = 'ETF收益持续性-全部历史情景.csv'
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 1000)
}
</script>

<template>
  <main class="qp-publication durability">
    <header>
      <div class="pub-row">
        <h1>ETF 收益持续性</h1>
        <div class="pub-links">
          <router-link to="/research/combined?plan=drivers">收益拆解</router-link>
          <router-link to="/research/combined">30 万组合</router-link>
          <router-link to="/research/decision">交易决策 →</router-link>
        </div>
      </div>
      <p class="pub-caption">{{ account.start }} 至 {{ account.end }} · 30 万元历史模拟 · 含交易成本、假设个人成本和浮动盈亏 · 未提款</p>
    </header>
    <div ref="settings" class="settings" tabindex="-1" aria-label="选择历史情景">
      <label>资金分配<select v-model="book" aria-label="模拟资金分配">
        <option v-for="k in bookKeys" :key="k" :value="k">{{ books[k] }}</option>
      </select></label>
      <label>执行情景<select v-model="mode" aria-label="执行情景">
        <option v-for="k in modes" :key="k" :value="k">{{ environments[k] }}</option>
      </select></label>
      <label>剔除口径<select v-model="chosen" aria-label="剔除口径">
        <option v-for="id in variants" :key="id" :value="id">{{ labels[id] }}</option>
      </select></label>
    </div>
    <section class="pub-banner" aria-label="所选结果" aria-live="polite">
      <div class="pub-row">
        <h2>等空位＋保护利润 · {{ labels[chosen] }}</h2>
        <b>{{ verdict }}</b>
      </div>
      <div class="pub-summary">
        <div>较原规则（元）<strong :class="diff.net < 0 ? 'pub-minus' : 'pub-plus'">{{ gain(diff.net) }}</strong></div>
        <div>回撤变化（百分点）<strong :class="diff.dd > 0 ? 'pub-minus' : 'pub-plus'">{{ points(diff.dd) }}</strong></div>
        <div>方案净盈亏（元）<strong>{{ gain(pair.plan.net) }}</strong></div>
        <div>方案最大回撤率<strong>{{ pct(pair.plan.dd) }}</strong></div>
      </div>
      <p>同口径原规则净盈亏 {{ gain(pair.base.net) }} 元，最大回撤率 {{ pct(pair.base.dd) }}。换用不同资金分配和执行条件，<b>{{ count }} / {{ tests.length }} 组</b>同时多赚、回撤更小。</p>
    </section>
    <p v-if="chosen === 'joint'" class="conclusion">
      未剔除时，方案相对原规则 {{ gain(raw.net) }} 元，回撤变化 {{ points(raw.dd) }} 个百分点。
      双方都去掉 {{ group.month }} 和 ETF {{ group.trade.code }} 这笔交易的毛盈亏，保留全部成本后，<b>{{ diff.both ? '这一组多赚、回撤更小' : '这一组没能同时提高净收益、降低最大回撤' }}</b>。模拟账户沿用原规则。
    </p>
    <div class="pub-split">
      <section class="pub-panel">
        <h2>少了最有利的月份和交易，还能多赚吗？</h2>
        <p>点选一行查看详情。盈亏差为方案减原规则，回撤变化为负表示最大回撤率降低。两项都严格改善才计入末列。</p>
        <table aria-label="剔除前后对比">
          <thead><tr><th>口径</th><th>盈亏差<br>（元）</th><th>回撤变化<br>（百分点）</th><th>同时<br>改善</th></tr></thead>
          <tbody>
            <tr v-for="row in options" :key="row.id" :class="{ chosen: chosen === row.id }">
              <th scope="row"><button :aria-pressed="chosen === row.id" @click="select(row.id)">{{ labels[row.id] }}</button></th>
              <td :class="row.net < 0 ? 'pub-loss' : 'pub-profit'">{{ gain(row.net) }}</td>
              <td :class="row.dd > 0 ? 'pub-loss' : 'pub-profit'">{{ points(row.dd) }}</td>
              <td>{{ row.count }}/{{ tests.length }}</td>
            </tr>
          </tbody>
        </table>
      </section>
      <section class="pub-panel sources">
        <h2>哪些机会贡献最大？</h2>
        <div>
          <b>{{ group.month }} · 全账户相对贡献最大月</b>
          <strong>{{ gain(monthGain) }} 元</strong>
          <p>按两边当月净值的变化之差排名，含浮盈浮亏。</p>
        </div>
        <div>
          <b>{{ event.code }} · {{ winner ? '最赚钱一笔的相对贡献' : '相对贡献最大的 ETF 交易' }}</b>
          <strong>{{ gain(minus(event.plan, event.base)) }} 元</strong>
          <p>来源周 {{ event.week }}。方案净额 {{ gain(event.plan) }} 元，原规则 {{ gain(event.base) }} 元。按来源周和代码匹配，没买记零。</p>
        </div>
        <p v-if="!winner && (group.winner.code !== event.code || group.winner.week !== event.week)">
          方案最赚钱的一笔是 {{ group.winner.week }} 那周的 {{ group.winner.code }}。
          <template v-if="group.winner.plan === group.winner.base">两边都赚了 {{ money(group.winner.plan) }} 元，对收益差没有贡献。</template>
          <template v-else>它对收益差的贡献是 {{ gain(minus(group.winner.plan, group.winner.base)) }} 元。</template>
        </p>
        <p>以上是未剔除时的净贡献。月份和交易的重叠部分只剔除一次。</p>
        <h3>当前如何处理？</h3>
        <p v-if="chosen === 'raw'">两边都保留所有交易，按原有成本假设统计。</p>
        <p v-else-if="chosen === 'skip' || chosen === 'skipMonth'">双方都只跳过该来源周的这条 ETF 信号，允许后面的交易重新分配资金，按新成交计费。<template v-if="chosen === 'skipMonth'">再去掉原贡献月的毛盈亏，保留费用。</template></p>
        <p v-else>双方都剔除所选范围的盈亏，月份覆盖账户所有资产，交易只涉及对应 ETF。成交顺序和资金占用不变。<b>{{ chosen.startsWith('net') ? '一并去掉相关交易费用，保留个人成本。' : '保留全部交易费用和个人成本。' }}</b></p>
      </section>
    </div>
    <section class="pub-panel">
      <h2>分开看各年，优势能持续吗？</h2>
      <p>{{ labels[chosen] }} · 各期从前一交易日收盘净值重新计算盈亏和回撤高点。首个可交易年份之前的开支也计入全期，最后一年截至 {{ account.end }}。</p>
      <table aria-label="分期结果">
        <thead><tr><th>期间</th><th class="wide">原规则<br>净盈亏（元）</th><th class="wide">方案<br>净盈亏（元）</th><th>盈亏差<br>（元）</th><th class="wide">原规则<br>最大回撤率</th><th class="wide">方案<br>最大回撤率</th><th>回撤变化<br>（百分点）</th><th>同时<br>改善</th></tr></thead>
        <tbody>
          <tr v-for="row in [...years, { year: '全期', ...pair, ...diff }]" :key="row.year">
            <th scope="row">{{ row.year }}</th>
            <td class="wide">{{ gain(row.base.net) }}</td><td class="wide">{{ gain(row.plan.net) }}</td>
            <td>{{ gain(row.net) }}</td><td class="wide">{{ pct(row.base.dd) }}</td><td class="wide">{{ pct(row.plan.dd) }}</td>
            <td>{{ points(row.dd) }}</td><td :class="row.both ? 'pub-profit' : 'pub-loss'">{{ row.both ? '是' : '否' }}</td>
          </tr>
        </tbody>
      </table>
      <div v-if="windows.rate !== null" class="rolling">
        <div class="pub-row">
          <b>连续 {{ rollingLength }} 个交易日的滚动表现</b>
          <b>{{ windows.both }} / {{ windows.total }} 段同时改善（{{ pct(windows.rate) }}）</b>
        </div>
        <div class="track"><div :style="{width: pct(windows.rate)}" /></div>
        <p>从 {{ report.eligible }} 起，每次向后移动一个交易日。相邻区间重叠 {{ rollingLength - 1 }} 天，不能用这个比例推算未来胜率。</p>
      </div>
      <p v-else>可交易日期不足 {{ rollingLength }} 天，暂无完整区间。</p>
    </section>
    <AccountCurve :dates="report.dates" :account="account" :baseline="pair.base.curve" baseline-label="原规则" />
    <div class="pub-split">
      <section class="pub-panel">
        <h2>成交条件变了，结论还成立吗？</h2>
        <p>{{ labels[chosen] }} · 每组独立选取贡献最大的月和交易。12 组共享同一段行情。点执行情景可切换账户和条件。</p>
        <table aria-label="执行情景对比">
          <thead><tr><th>执行情景</th><th>盈亏差<br>（元）</th><th>回撤变化<br>（百分点）</th><th>同时<br>改善</th></tr></thead>
          <tbody v-for="key in bookKeys" :key="key">
            <tr><th scope="rowgroup" colspan="4">{{ books[key] }}</th></tr>
            <tr v-for="r in tests.filter(t => t.book === key)" :key="r.mode" :class="{ chosen: book === key && mode === r.mode }">
              <th scope="row"><button :aria-pressed="book === key && mode === r.mode" @click="select(chosen, key, r.mode)">{{ environments[r.mode] }}</button></th>
              <td>{{ gain(r.net) }}</td><td>{{ points(r.dd) }}</td>
              <td :class="r.both ? 'pub-profit' : 'pub-loss'">{{ r.both ? '是' : '否' }}</td>
            </tr>
          </tbody>
        </table>
      </section>
      <section class="pub-panel sources">
        <h2>最难熬的一段，少了多少钱？</h2>
        <div v-for="loss in falls" :key="loss.name">
          <b>{{ loss.name }} · 最大回撤率 {{ pct(loss.dd) }}</b>
          <strong>{{ money(loss.drop) }} 元</strong>
          <p v-if="loss.trough">从 {{ loss.peak }} 到 {{ loss.trough }} 的峰谷损失。<template v-if="loss.amount > loss.drop + 0.005">只看金额，最大损失为 {{ money(loss.amount) }} 元。</template></p>
        </div>
        <h3>历史结果怎么用？</h3>
        <p>这是从同一段历史的 16 种组合中事后选出的方案，关键月和交易也是事后挑选。单段结果不足以证明未来能持续多赚。模拟账户沿用原规则。</p>
        <p>满仓且 3 日内有到期仓位，方案会留一笔重试。持仓曾涨 10% 后回落 5%，下一开盘卖出。原规则满仓放弃，固定持有 20 个交易日。</p>
        <p>假设全期个人开支 5,400 元、时间成本 4,800 元。按收盘价计入未卖持仓，未扣尚未发生的卖出费。晚一天只推迟 ETF 首次申请。</p>
        <details>
          <summary>交易费用怎么扣？</summary>
          <p>ETF 单边滑点 0.05%，加倍时为 0.10%。按滑点后成交额收取 0.03% 佣金，每笔最低 5 元。</p>
          <p v-if="book === 'base'">个股按原成交金额收取 0.03% 佣金，每笔最低 5 元。另计滑点 0.10%、过户费 0.001%、卖出印花税 0.05% 及估算红利税。</p>
        </details>
      </section>
    </div>
    <footer class="pub-row">
      <p class="pub-caption">差额按分计算，回撤率按未取整数值比较。导出含所有账户、执行条件、剔除口径和分期结果。</p>
      <button @click="download">下载 {{ options.length * tests.length }} 组汇总 CSV</button>
    </footer>
  </main>
</template>

<style scoped>
.durability { overflow-wrap:anywhere }
.conclusion { background:#edf5f8; border-left:3px solid #467786; padding:12px 16px; font-size:14px }
.settings { display:grid; gap:12px; grid-template-columns:1fr 1fr 1.15fr; scroll-margin-top:18px }
.settings label { display:grid; gap:4px; color:var(--muted); font-size:14px }
.settings select { width:100%; margin:0 }
.sources > div { padding:12px; border-radius:9px; background:#f2f7f9 }
.sources strong { display:block; margin:2px 0 }
.rolling { display:grid; gap:8px; margin-top:6px }
.track { background:#e3eeef; border-radius:8px; overflow:hidden }
.track div { height:8px; background:var(--accent) }
.pub-split th:first-child { width:36% }
.pub-split th:last-child { width:17% }
@media (max-width:960px) {
  .wide { display:none }
  .settings { grid-template-columns:1fr 1fr }
  .settings label:last-child { grid-column:1/-1 }
}
@media (max-width:560px) {
  .settings { grid-template-columns:1fr; gap:6px }
  .settings label { grid-template-columns:auto 1fr; align-items:center; gap:8px }
  .pub-split th:first-child { width:31% }
  .pub-summary strong { font-size:17px }
}
@media (max-width:380px) {
  .settings label { grid-template-columns:1fr; gap:2px }
  .pub-summary strong { font-size:15px }
  .pub-split th:first-child { width:28% }
  .pub-panel table, .pub-panel th button { font-size:12px }
}
</style>
