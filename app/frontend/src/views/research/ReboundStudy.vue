<script setup lang="ts">
import { computed, onMounted, ref, shallowRef, watch } from 'vue'
import type { Band } from './industry'
import { money, pct, reasons, signed } from './leaders'
import LeadersChart from './LeadersChart.vue'
import { books, labels, openRebound, states, tiers, titles, type Reference, type Report, type Tier } from './rebound'
import './leaders.css'

const props = defineProps<{ embedded?: File }>()
const report = shallowRef<Report>()
const busy = ref(false), error = ref('')
const pages = ['识别结果', '蓄势与加速', '逐次复查', '资金归因', '账户比较', '开支与提款']
const page = ref(0), band = ref<Band>('recent'), all = ref(false)
const reference = ref<Reference>('K'), tier = ref<Tier>('standard'), expense = ref(0)
const focus = ref(''), step = ref(0), onlyRated = ref(true), day = ref(15)
const steps = ['十日判断', '十五日确认', '到期揭晓']
const clocks = { recover: '回到起点', burst: '二次加速', reach: '触及 10%' }
const clock = ref<keyof typeof clocks>('burst')
const stages = { fast: '已加速', slow: '未加速', incomplete: '待确认' }
const period = computed(() => report.value?.bands[band.value])
const base = computed(() => period.value?.cases.standard)
const matched = computed(() => base.value?.equal[reference.value])
const scenario = computed(() => period.value?.cases[tier.value])
const cost = computed(() => scenario.value?.costs[expense.value])
const test = computed(() => all.value ? period.value?.all_test : period.value?.test)
const scope = computed(() => period.value?.events.filter(e => all.value || e.admission === 'admitted') ?? [])
const events = computed(() => new Map(period.value?.events.map(e => [e.event, e])))
const checks = computed(() => period.value?.robustness.filter(r => r.scope === (all.value ? 'all' : 'admitted')).map(r => ({
  ...r, label: r.by === 'exclude_year' ? r.value + ' 年' : scope.value.find(e => e.group === r.value)?.name,
})))
const options = computed(() => scope.value.filter(e => e.eligible || !onlyRated.value))
const event = computed(() => options.value.find(e => e.event === focus.value) ?? options.value[0])
const at = computed(() => options.value.findIndex(e => e === event.value))
const contribution = computed(() => base.value?.attribution.find(a => a.event === event.value?.event))
const pp = (x: number | null) => x === null ? '—' : signed(x * 100, 2) + ' 个百分点'
const tone = (n: number | null) => !n ? '' : n > 0 ? 'ls-positive' : 'ls-negative'
const interval = (a: number, b: number) => signed(a, 2) + ' 至 ' + signed(b, 2) + ' 元'
const range = (a: number | null, b: number | null) => a === null || b === null ? '有效重抽不足' : signed(a * 100, 2) + ' 至 ' + signed(b * 100, 2) + ' 个百分点'
watch([band, all], () => { focus.value = '' }, { flush: 'sync' })
const keyName = (key: string) => events.value.get(key)?.entry + ' · ' + events.value.get(key)?.name
const vote = (x: boolean | null) => x === null ? '缺证据' : x ? '通过' : '未通过'
const when = (n: number | null, complete: boolean) => n ? '第 ' + n + ' 日' : complete ? '未发生' : '无法判全'
const outcome = (x: boolean | null) => x === null ? '未知' : x ? '大行情' : '未达标'
const labelsForRate = computed(() => {
  const g = test.value
  return g ? [
    { label: '蓄势 · 保留', value: g.precision, count: g.hit, n: g.kept },
    { label: '走弱 · 退出', value: g.exit_rate, count: g.miss, n: g.n - g.kept },
    { label: '全部可判', value: g.base, count: g.big, n: g.n },
  ] : []
})
const categories = computed(() => test.value ? [
  ...test.value.scores.map((g, i) => ({ label: i + ' 票', g })),
  ...(Object.keys(states) as (keyof typeof states)[]).map(s => ({ label: states[s], g: test.value!.groups[s] })),
] : [])
const point = computed(() => test.value?.profile.filter(x => x.day === day.value) ?? [])
const chart = computed(() => {
  const e = event.value
  const values = !e ? [] : step.value === 0 ? e.prefix : step.value === 1 ? e.later.curve : e.curve
  const numbers = values.filter((v): v is number => v !== null)
  const lo = Math.min(-.01, ...numbers), hi = Math.max(.01, ...numbers)
  const y = (v: number) => 8 + (hi - v) * 154 / (hi - lo)
  const points = values.map((v, i) => ({ v, i, x: 8 + i * 34, y: v === null ? null : y(v) }))
  const line = points.map(({ x, y }, i) => y === null ? '' : (i && points[i - 1].v !== null ? 'L' : 'M') + x + ',' + y).join(' ')
  return { points, lo, hi, line, zero: y(0), end: points[points.length - 1]?.x ?? 8 }
})
const winners = computed(() => scope.value.filter(e => e.eligible && e.big))
const ranked = computed(() => [...(period.value?.influence ?? [])].sort((a, b) => Math.abs(b.difference) - Math.abs(a.difference)))
watch([onlyRated, page, band, all, event], () => { step.value = 0 }, { flush: 'sync' })
function inspect(key: string, includeAll = false) {
  all.value = includeAll
  onlyRated.value = false
  page.value = 2
  focus.value = key
}
async function read(file?: File) {
  if (!file || busy.value) return
  busy.value = true
  report.value = undefined
  error.value = ''
  try {
    const next = await openRebound(file)
    page.value = expense.value = step.value = 0
    all.value = false
    onlyRated.value = true
    focus.value = ''
    band.value = 'recent'
    tier.value = 'standard'
    reference.value = 'K'
    day.value = 15
    clock.value = 'burst'
    report.value = next
  } catch {
    error.value = '文件核验失败。请选择本机生成、文件名含完整摘要的第十一阶段原件。'
  } finally {
    busy.value = false
  }
}
function choose(e: Event) {
  const input = e.target as HTMLInputElement
  void read(input.files?.[0])
  input.value = ''
}
onMounted(() => { void read(props.embedded) })
</script>

<template>
  <article class="leaders-study rebound-study">
    <header class="ls-row">
      <div>
        <span class="ls-kicker">第十一阶段&emsp;/&emsp;A 股历史研究</span>
        <h1>主线潜伏、震荡蓄势与二次加速</h1>
      </div>
      <label v-if="!embedded" class="ls-upload">本机读取报告
        <input type="file" accept=".gz" :disabled="busy" @change="choose">
      </label>
    </header>
    <p v-if="busy" role="status">正在本机核对文件摘要、两轮判断和模拟账户…</p>
    <p v-else-if="error" role="alert" class="ls-alert">{{ error }}</p>
    <section v-else-if="!report" class="ls-card">
      <h2>从本机打开第十一阶段研究文件</h2>
      <p>选择原始 <code>rebound-&lt;64 位摘要&gt;.json.gz</code> 文件。保留完整文件名，无需解压。数据仅在当前页面读取，不上传。刷新后需重新选择。</p>
      <ol class="steps">
        <li><small>01 · 十日判断</small><h3>仍在亏损，哪些组值得再等？</h3></li>
        <li><small>02 · 十五日确认</small><h3>等到加速，还剩多少涨幅？</h3></li>
        <li class="current"><small>03 · 成交复核</small><h3>模拟账户多赚或少赚了多少？</h3></li>
      </ol>
      <p>若已持有内嵌数据的本机 HTML 报告，请直接在浏览器中打开。报告含私人研究数据，请妥善保管。</p>
    </section>

    <template v-if="report && period && base && matched && scenario && cost && test">
      <section class="ls-banner">
        <div class="ls-row">
          <div class="ls-switch" aria-label="历史区间">
            <button :aria-pressed="band === 'recent'" @click="band = 'recent'">主样本</button>
            <button :aria-pressed="band === 'early'" @click="band = 'early'">早期反证</button>
          </div>
          <span>{{ period.from }} 至 {{ period.through }} · {{ period.sessions }} 个交易日</span>
        </div>
        <template v-if="page !== 2">
          <h2>{{ period.verdict.stop ? '停止本版盈利候选' : '证据不足' }} · 三票规则{{ period.verdict.direction > 0 ? '领先于' : period.verdict.direction < 0 ? '落后于' : '持平于' }}持满 20 日</h2>
          <div class="metrics">
            <div><span>留蓄势相对持满 · B − K</span><strong>{{ signed(period.verdict.direction, 2) }} 元</strong></div>
            <div><span>留蓄势相对落后全退 · B − L</span><strong>{{ signed(period.verdict.wait, 2) }} 元</strong></div>
            <div><span>同额净差 · B − K</span><strong>{{ signed(period.verdict.matched, 2) }} 元</strong></div>
          </div>
          <p>各账本金 30 万元，扣标准交易费用，未提款，新增个人开支按零计算。B 净盈亏 {{ signed(base.stats.B.profit, 2) }} 元，K 为 {{ signed(base.stats.K.profit, 2) }} 元。B 盈亏、相对 K 净差或同额净差任一非正即停止。</p>
        </template>
        <h2 v-else>先看当时的证据，再逐步揭晓结果</h2>
      </section>
      <nav class="ls-switch" aria-label="研究主题">
        <button v-for="(name, i) in pages" :key="name" :aria-pressed="page === i" @click="page = i">{{ name }}</button>
      </nav>
      <div v-if="page <= 2" class="ls-row">
        <div class="ls-switch" aria-label="研究范围">
          <button :aria-pressed="!all" @click="all = false">原分配</button>
          <button :aria-pressed="all" @click="all = true">全部机会</button>
        </div>
        <small>{{ scope.length }} 次机会{{ all ? ' · 含未获配机会，账户不变' : '' }}</small>
      </div>


      <template v-if="page === 0">
        <section class="ls-card">
          <h2>十日仍亏，留下的组合更容易大涨吗？</h2>
          <p>确认收盘为 t。从 t+1 开盘等额买入原三席，至 t+11 开盘仍亏的有 {{ test.losing }} 组，其中 {{ test.eligible }} 组可以评分。到期涨幅至少 10% 记为大行情。下表仅统计到期可判的 {{ test.n }} 组。</p>
          <div class="rates" aria-label="到期大行情发生率">
            <div v-for="row in labelsForRate" :key="row.label">
              <b>{{ row.label }}</b>
              <div><i :style="{ width: 100 * (row.value ?? 0) + '%' }" /></div>
              <strong>{{ pct(row.value) }}</strong><span>{{ row.count }} / {{ row.n }}</span>
            </div>
          </div>
          <div class="ls-grid">
            <div><small>命中 · 留下且达标</small><strong>{{ test.hit }} 组</strong></div>
            <div><small>漏掉 · 退出却达标</small><strong class="ls-negative">{{ test.miss }} 组</strong></div>
            <div><small>误留 · 留下未达标</small><strong>{{ test.false_keep }} 组</strong></div>
            <div><small>排除 · 退出未达标</small><strong>{{ test.correct_exit }} 组</strong></div>
          </div>
          <div class="ls-after">
            <b>召回率 {{ pct(test.recall) }} · {{ test.big }} 次大行情中留住 {{ test.hit }} 次</b>
            <span>保留组与退出组发生率相差 <b :class="tone(test.lift)">{{ pp(test.lift) }}</b>，95% 重抽区间 {{ range(test.rate_interval.low, test.rate_interval.high) }}。</span>
            <span>t+12 开盘起至到期的平均剩余涨幅相差 <b :class="tone(test.edge)">{{ pp(test.edge) }}</b>，95% 重抽区间 {{ range(test.tail_interval.low, test.tail_interval.high) }}。</span>
            <span v-if="test.sparse" class="ls-alert">样本稀疏。两组各需至少 10 次、合计至少 5 次大行情且覆盖 4 个入场月，才达到研究下限。</span>
          </div>
          <details>
            <summary>分母、缺价与重抽方法</summary>
            <p>十日不亏 {{ test.groups.clear.events }} 次，十日结果未知 {{ test.ten_unknown }} 次，十日落后但缺证据 {{ test.unrated }} 次。可评分但终值未知 {{ test.eligible - test.n }} 次。沿用上期完整开盘路径口径，十日落后 {{ test.prior_complete }} 次，其中大行情 {{ test.prior_big }} 次。</p>
            <p>精确率为保留组发生率。假定 {{ test.n }} 组中等概率保留 {{ test.kept }} 组，命中至少 {{ test.hit }} 次的超几何尾概率为 {{ pct(test.probability) }}。这是固定样本下的描述。95% 区间按完整入场月连续四个月一块重抽一万次，含空月。发生率差和剩余涨幅差分别有 {{ test.rate_interval.defined }} 和 {{ test.tail_interval.defined }} 次有效。低于 9,500 次不报区间。</p>
          </details>
        </section>
        <section class="ls-card">
          <h2>三项条件有多少票支持？</h2>
          <ol class="steps">
            <li><small>01 · 收窄</small><h3>后五日振幅小于前五日</h3></li>
            <li><small>02 · 守底</small><h3>后五日低点不低于前五日</h3></li>
            <li><small>03 · 共振</small><h3>行业上涨且有效同行过半上涨</h3></li>
          </ol>
          <p>三席的平均涨幅从最初本金起算，振幅按最高涨幅减最低涨幅计算。落后且三项完整才计入票数分组。两票及以上列为蓄势。t+11 日结束做决定，最早 t+12 开盘卖出。过渡贡献按最初本金计算，发生在这两个开盘之间。各列只用对应价格有效的机会。</p>
          <div class="ls-table">
            <table aria-label="票数与结果">
              <thead><tr><th>分组</th><th>总次数</th><th>到期达标</th><th>达标率</th><th>过渡贡献</th><th>剩余均值</th><th>剩余中位数</th><th>剩余为正</th></tr></thead>
              <tbody>
                <tr v-for="{ label, g } in categories" :key="label" :class="{ highlight: label === '蓄势' }">
                  <td>{{ label }}</td><td>{{ g.events }}</td><td>{{ g.big }} / {{ g.n }}</td><td>{{ pct(g.rate) }}</td>
                  <td>{{ pp(g.bridge) }}</td><td>{{ pct(g.tail) }}</td><td>{{ pct(g.median) }}</td><td>{{ g.positive }} / {{ g.tails }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <details>
            <summary>每次去掉一个入场年或行业，结果会变吗？</summary>
            <div class="ls-table">
              <table aria-label="逐年逐行业剔除">
                <thead><tr><th>去掉</th><th>保留 / 可判</th><th>命中 / 达标</th><th>发生率差</th><th>剩余涨幅差</th></tr></thead>
                <tbody><tr v-for="row in checks" :key="row.by + row.value">
                  <td>{{ row.label }}</td><td>{{ row.kept }} / {{ row.n }}</td><td>{{ row.hit }} / {{ row.big }}</td>
                  <td>{{ pp(row.lift) }}</td><td>{{ pp(row.edge) }}</td>
                </tr></tbody>
              </table>
            </div>
          </details>
        </section>
      </template>

      <template v-else-if="page === 1">
        <section class="ls-card">
          <div class="ls-row">
            <h2>十日落后后，行情什么时候回来？</h2>
            <div class="ls-switch" aria-label="观察指标">
              <button v-for="(name, key) in clocks" :key="key" :aria-pressed="clock === key" @click="clock = key">{{ name }}</button>
            </div>
          </div>
          <p>按完整开盘路径统计截至该持有日已出现过的次数。二次加速要求组合超过前十日高点，且最近两日对初始本金的贡献为正并超过前十日任意连续两日。第 j 个持有日结束于 t+j+1 开盘。</p>
          <div class="bars" aria-label="选择持有日">
            <button v-for="d in 10" :key="d" :aria-label="'持有第 ' + (d + 10) + ' 日'" :aria-pressed="day === d + 10" @click="day = d + 10">
              <span>
                <i v-for="r in test.profile.slice(2 * d - 2, 2 * d)" :key="r.state" :class="r.state"
                  :title="states[r.state] + ' ' + r[clock] + '/' + r.n" :style="{height: r.n ? (100 * r[clock] / r.n) + '%' : '0'}" />
              </span>
              {{ d + 10 }}
            </button>
          </div>
          <div class="ls-grid ls-two" aria-live="polite">
            <div v-for="r in point" :key="r.state">
              <small><i class="swatch" :class="r.state" />{{ states[r.state] }} · 截至第 {{ day }} 日</small>
              <strong>{{ clocks[clock] }} {{ r[clock] }} / {{ r.n }} 组</strong>
              <span>从起点算起的平均涨幅 {{ pct(r.mean) }}</span>
            </div>
          </div>
        </section>
        <section class="ls-card">
          <h2>等到确认加速，剩余涨幅还有多少？</h2>
          <p>所有可评分的落后组按前十五日是否出现加速重新分组。t+16 日结束才能确认，最早 t+17 开盘可以执行第二次退出。确认后的收益从该开盘算起。价格统计不含费用。</p>
          <div class="ls-table">
            <table aria-label="二次确认后的表现">
              <thead><tr><th>前十五日</th><th>达标 / 可判</th><th>发生率</th><th>t+12 起剩余均值</th><th>t+17 起剩余均值</th><th>加速先于触线¹</th></tr></thead>
              <tbody><tr v-for="(name, key) in stages" :key="key">
                <td>{{ name }}</td><td>{{ test.stages[key].big }} / {{ test.stages[key].n }}</td><td>{{ pct(test.stages[key].rate) }}</td>
                <td>{{ pct(test.stages[key].tail) }}</td><td>{{ pct(test.stages[key].after) }}</td>
                <td>{{ test.stages[key].before }} / {{ test.stages[key].big }}</td>
              </tr></tbody>
            </table>
          </div>
          <div class="ls-after">
            <b>已加速且到期达标的 {{ test.stages.fast.big }} 次中，首次在 t+17 开盘之后触及 10% 的有 {{ test.stages.fast.before_entry }} 次。</b>
            <span>¹ 仅限到期达标且能观察到加速先于首次触线的次数，分母为该行全部到期达标次数。此列追踪到到期，可能包含第十五日后才出现的加速。</span>
          </div>
          <details v-if="winners.length">
            <summary>按入场日追踪 {{ winners.length }} 次落后后到期达标的机会</summary>
            <p>这是事后名单。日序均从入场算起，首次时点只统计第 11 至 20 日。点选入场日复查该次第一轮判断。</p>
            <div class="ls-table">
              <table aria-label="大行情时间顺序">
                <thead><tr><th>入场 · 行业</th><th>判断</th><th>十日涨幅</th><th>回到起点</th><th>加速</th><th>触及 10%</th><th>到期涨幅</th></tr></thead>
                <tbody><tr v-for="e in winners" :key="e.event">
                  <td><button class="ls-jump" @click="inspect(e.event, all)">{{ keyName(e.event) }}</button></td>
                  <td>{{ states[e.state] }}</td><td>{{ pct(e.ten) }}</td><td>{{ when(e.recover, e.complete) }}</td>
                  <td>{{ when(e.burst, e.complete) }}</td><td>{{ when(e.reach, e.complete) }}</td><td>{{ pct(e.whole) }}</td>
                </tr></tbody>
              </table>
            </div>
          </details>
          <p>二次确认只用于 F 和 A 两个对照。主规则 B 在第一轮作出决定后保持不变。不能把按第二轮结果分组后的早期涨幅计成提前可获得的收益。</p>
        </section>
      </template>


      <section v-else-if="page === 2" class="ls-card">
        <div class="ls-row">
          <h2>逐次复查 · 当时能看到什么？</h2>
          <label><input v-model="onlyRated" type="checkbox"> 只看可评分落后组</label>
        </div>
        <template v-if="event">
          <div class="ls-row">
            <button :disabled="at <= 0" @click="focus = options[at - 1].event">上一个</button>
            <select :value="event.event" aria-label="研究机会" @change="focus = ($event.target as HTMLSelectElement).value">
              <option v-for="(e, i) in options" :key="e.event" :value="e.event">
                {{ i + 1 }} / {{ options.length }} · {{ keyName(e.event) }}
              </option>
            </select>
            <button :disabled="at + 1 >= options.length" @click="focus = options[at + 1].event">下一个</button>
          </div>
          <p>{{ event.name }} · {{ event.signal }} 收盘确认，{{ event.entry }} 计划入场 · {{ reasons[event.admission] }}。原三席为 {{ event.codes.map((c, i) => event!.names[i] + ' ' + c).join('、') }}。</p>
          <div class="ls-switch" aria-label="复查时点">
            <button v-for="(s, i) in steps" :key="s" :aria-pressed="step === i" @click="step = i">{{ s }}</button>
          </div>
          <div class="ls-grid">
            <div><small>十日涨幅 · {{ event.asof ?? '日期未到' }}</small><strong>{{ pct(event.ten) }}</strong><span>{{ states[event.state] }} · {{ event.votes ?? '证据不足' }}{{ event.votes === null ? '' : ' 票' }}</span></div>
            <div><small>收窄 · 前后振幅</small><strong>{{ vote(event.tight) }}</strong><span>{{ pct(event.left?.width) }} → {{ pct(event.right?.width) }}</span></div>
            <div><small>守底 · 前后低点</small><strong>{{ vote(event.floor) }}</strong><span>{{ pct(event.left?.low) }} → {{ pct(event.right?.low) }}</span></div>
            <div><small>共振 · 同行上涨</small><strong>{{ vote(event.breadth) }}</strong><span>{{ event.review.up }} / {{ event.review.valid }} 只 · 行业 {{ pct(event.review.sector) }}</span></div>
          </div>
          <p>截至 {{ event.peer_asof ?? '尚未观察' }}，同行已排除原三席，有效 {{ event.review.valid }} / {{ event.review.eligible }} 只，至少需 {{ event.review.needed }} 只。第一轮 B {{ event.state === 'weak' ? '计划在 t+12 开盘起尝试退出' : '保持原期限' }}{{ event.admission === 'admitted' ? '。' : '。该次未分配，账户无订单。' }}</p>
          <h3>原三席平均累计涨幅 · 起点至第 {{ chart.points.length - 1 }} 日</h3>
          <div class="ls-axis" data-testid="path">
            <div><span>{{ pct(chart.hi) }}</span><span>{{ pct(chart.lo) }}</span></div>
            <svg viewBox="0 0 696 170" preserveAspectRatio="none" role="img" aria-label="当前可见的组合涨幅路径">
              <rect :x="chart.end" y="0" :width="696 - chart.end" height="170" fill="#edf3f6" />
              <line x1="8" x2="688" :y1="chart.zero" :y2="chart.zero" stroke="#7693a5" stroke-dasharray="4 5" />
              <path :d="chart.line" fill="none" stroke="var(--brand)" stroke-width="2.5" vector-effect="non-scaling-stroke" />
              <template v-for="p in chart.points" :key="p.i">
                <circle v-if="p.y !== null" :cx="p.x" :cy="p.y" r="4.5" :fill="p.i === 10 || p.i === 15 ? '#b95738' : '#07685f'">
                  <title>第 {{ p.i }} 日 {{ pct(p.v) }}</title>
                </circle>
              </template>
            </svg>
          </div>
          <div class="axis-ticks" aria-hidden="true"><span v-for="i in [0, 5, 10, 15, 20]" :key="i">{{ i }}</span></div>
          <small>横轴为第 0 至 20 个持有日，虚线为起点。灰色区域尚未揭晓，中途缺价处断开。这里按原名单计算，成交限制另计。</small>
          <details>
            <summary>逐日开盘日期与涨幅</summary>
            <div class="ls-table">
              <table aria-label="已知开盘路径">
                <thead><tr><th>持有日</th><th>对应开盘</th><th>累计涨幅</th></tr></thead>
                <tbody><tr v-for="p in chart.points" :key="p.i">
                  <td>{{ p.i }}</td><td>{{ event.dates[p.i] ?? '样本外' }}</td><td>{{ pct(p.v) }}</td>
                </tr></tbody>
              </table>
            </div>
          </details>
          <div v-if="step >= 1" class="ls-after" data-testid="second">
            <b>第二轮 · {{ event.later.asof ?? '日期未到' }} · {{ event.later.active === null ? '证据不足' : event.later.active ? '已加速' : '尚未加速' }}</b>
            <span>前十日高点 {{ pct(event.later.peak) }}，两日贡献门槛 {{ pp(event.later.pace) }}。第 11 至 15 日首次加速 {{ when(event.later.burst, event.later.observed === 5) }}。</span>
            <span>若原获配，A {{ event.eligible && event.later.active === false ? '计划 t+17 起退出' : '持满' }}，F {{ event.state === 'weak' ? '沿用第一轮退出' : event.state === 'coil' && event.later.active === false ? '计划 t+17 起退出' : '持满' }}。B 不使用第二轮判断。</span>
          </div>
          <div v-if="step === 2" class="ls-after" data-testid="reveal">
            <b>到期 {{ pct(event.whole) }} · {{ outcome(event.big) }}</b>
            <span>第 11 至 20 日首次回到起点 {{ when(event.recover, event.complete) }}，首次加速 {{ when(event.burst, event.complete) }}，首次触及 10% {{ when(event.reach, event.complete) }}。</span>
            <span>第一轮过渡贡献 {{ pp(event.bridge) }}，t+12 至到期 {{ pct(event.tail) }}，t+17 至到期 {{ pct(event.after) }}。</span>
            <span v-if="contribution">标准 B 买入 {{ contribution.buys }} 席，提前卖出 {{ contribution.exits }} 席。本次 B 净额 {{ signed(contribution.B, 2) }} 元，K 净额 {{ signed(contribution.K, 2) }} 元，净差 {{ signed(contribution.total, 2) }} 元。</span>
            <span v-else>未获配，无账户归因。</span>
          </div>
        </template>
        <p v-else>该范围没有符合条件的机会。</p>
      </section>

      <template v-else-if="page === 3">
        <section class="ls-card">
          <h2>留住蓄势的收益，能抵消退出的代价吗？</h2>
          <ol class="steps">
            <li><small>落后全退相对持满 · L − K</small><strong>{{ signed(period.verdict.exit, 2) }} 元</strong></li>
            <li><small>再留蓄势的变化 · B − L</small><strong>{{ signed(period.verdict.wait, 2) }} 元</strong></li>
            <li class="current"><small>两项合计 · B − K</small><strong>{{ signed(period.verdict.direction, 2) }} 元</strong></li>
          </ol>
          <p>落后全退仅针对十日可评分的落后组。下表按原三席的到期涨幅分类，金额为计入费用的模拟净额。早退改变后续可用预算，未触发的组也可能出现差额。</p>
          <div class="ls-table">
            <table aria-label="分组归因">
              <thead><tr><th>判断 · 到期</th><th>次数</th><th>B / 元</th><th>K / 元</th><th>L − K / 元</th><th>B − L / 元</th><th>B − K / 元</th></tr></thead>
              <tbody>
                <tr v-for="r in base.breakdown.filter(a => a.n)" :key="r.state + String(r.big)" :class="{ highlight: r.state === 'weak' && r.big }">
                  <td>{{ states[r.state] }} · {{ outcome(r.big) }}</td><td>{{ r.n }}</td>
                  <td>{{ signed(r.B, 2) }}</td><td>{{ signed(r.K, 2) }}</td>
                  <td>{{ signed(r.exit, 2) }}</td><td>{{ signed(r.wait, 2) }}</td><td :class="tone(r.total)">{{ signed(r.total, 2) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
        <section class="ls-card">
          <h2>每次只反转一项决定，能改变结果吗？</h2>
          <p>对每个期内可发指令的机会，单独将保留与退出互换，重算整段账户。按相对 B 的变化绝对值排序。直接影响加后续影响等于总变化。各次重放不可相加。点选日期可回到当时的证据。</p>
          <div v-if="ranked.length" class="ls-after">
            <b>共 {{ ranked.length }} 次重放，其中 {{ ranked.filter(r => r.versus > 0).length }} 次超过持满 K。</b>
            <span>反转后相对 K 的净差范围 {{ interval(Math.min(...ranked.map(r => r.versus)), Math.max(...ranked.map(r => r.versus))) }}。</span>
          </div>
          <div class="ls-table">
            <table aria-label="单次反转">
              <thead><tr><th>入场 · 行业</th><th>原判断</th><th>直接 / 元</th><th>后续 / 元</th><th>相对 B / 元</th><th>相对 K / 元</th></tr></thead>
              <tbody><tr v-for="row in ranked" :key="row.event">
                <td><button class="ls-jump" @click="inspect(row.event)">{{ keyName(row.event) }}</button></td>
                <td>{{ states[row.state] }}</td><td>{{ signed(row.direct, 2) }}</td><td>{{ signed(row.downstream, 2) }}</td>
                <td :class="tone(row.difference)">{{ signed(row.difference, 2) }}</td><td>{{ signed(row.versus, 2) }}</td>
              </tr></tbody>
            </table>
          </div>
        </section>
      </template>

      <template v-else-if="page === 4">
        <section class="ls-card">
          <div class="ls-row">
            <h2>B 扣费后的表现如何？</h2>
            <label>对照账户<select v-model="reference" aria-label="对照账户">
              <option v-for="b in books.filter(b => b !== 'B')" :key="b" :value="b">B − {{ b }} · {{ labels[b] }}</option>
            </select></label>
          </div>
          <LeadersChart :active="base.daily.B" :reference="base.daily[reference]" :left="labels.B" :right="labels[reference]" :pair="'B − ' + reference" />
          <div class="ls-grid">
            <div><small>实际净差</small><strong>{{ signed(matched.actual, 2) }} 元</strong></div>
            <div><small>同额净差</small><strong>{{ signed(matched.matched, 2) }} 元</strong></div>
            <div><small>未匹配差额</small><strong>{{ signed(matched.unmatched, 2) }} 元</strong></div>
            <div><small>共同本金占较大累计投入</small><strong>{{ pct(matched.overlap) }}</strong></div>
          </div>
          <div class="ls-after" data-testid="fee-bridge">
            <b v-if="matched.overlap">同额费用前收益差 {{ signed(matched.matched + matched.fees - matched.A_fees, 2) }} 元 · 费用差贡献 {{ signed(matched.A_fees - matched.fees, 2) }} 元</b>
            <b v-else>没有共同本金，无法比较费用前收益。</b>
            <span>交易费用合计，B 为 {{ money(matched.fees, 2) }} 元，{{ reference }} 为 {{ money(matched.A_fees, 2) }} 元。</span>
            <span>隔夜和日内分别用两账较小本金缩放收益，保留两边全部交易费用。共同本金占比以两账中较大的累计分段本金为分母。</span>
          </div>
        </section>
        <section class="ls-card">
          <h2>九本独立账户 · 标准费用</h2>
          <p>第 1 日尝试买入。每组最多占六分之一，最多三组，总预算半仓。持有 N 日指第 N + 1 日开盘首次尝试卖出。B、L、I 依十日判断在 t+12 起退出相应组。F 在 B 基础上复核保留的蓄势组，A 复核全部可评分落后组，未加速且证据齐全时从 t+17 起退出。C 沿用上期连续退潮留最强。未触发则持满 20 日，卖出受阻逐日重试。全部按原名额占用 20 日。</p>
          <div class="ls-table">
            <table aria-label="九账户标准费用比较">
              <thead><tr><th>账户</th><th>净盈亏 / 元</th><th>交易费 / 元</th><th>最大回撤</th><th>平均仓位</th><th>买入笔数</th><th>买入受阻</th><th>卖出受阻</th></tr></thead>
              <tbody>
                <tr v-for="b in books" :key="b" :class="{ highlight: b === 'B' || b === reference }">
                  <td>{{ b }} · {{ labels[b] }}</td>
                  <td :class="tone(base.stats[b].profit)">{{ signed(base.stats[b].profit, 2) }}</td>
                  <td>{{ money(base.stats[b].costs, 2) }}</td><td>{{ pct(base.stats[b].drawdown) }}</td>
                  <td>{{ pct(base.stats[b].mean_exposure) }}</td><td>{{ base.stats[b].buys }}</td><td>{{ base.stats[b].blocked }}</td><td>{{ base.stats[b].retries }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="ls-after">
            <b>B {{ period.verdict.above_simple ? '超过全部' : '未同时超过' }}简单对照 K、L、I，{{ period.verdict.above_random ? '超过' : '未超过' }}随机中位数。</b>
            <span v-if="period.verdict.drawdown_flag" class="ls-alert">B 最大回撤高于 K 或高于 15% 研究线。研究线不代表个人可接受的亏损上限。</span>
            <b>随机保留同样数量 {{ period.random.paths }} 次，净盈亏中位数 {{ signed(period.random.median, 2) }} 元</b>
            <span>随机结果的 2.5% 至 97.5% 分位区间 {{ interval(period.random.low, period.random.high) }}，平均仓位中位数 {{ pct(period.random.median_exposure) }}。</span>
            <span>对 {{ period.random.pool }} 次获配、可判落后且期内可以发单的机会，随机保留其中 {{ period.random.planned }} 组，重跑标准 B 账户。出现 {{ period.random.unique }} 种安排。{{ period.random.at_least }} 次重跑的净盈亏达到或超过 B，其中 {{ period.random.equal }} 次相同。组合可能重叠，次数无法估计未来盈利概率。</span>
          </div>
        </section>
      </template>

      <template v-else>
        <section class="ls-card">
          <h2>扣除新增个人开支后，按三票规则持有还有优势吗？</h2>
          <div class="ls-row">
            <label>账本情景<select v-model="tier" aria-label="账本情景">
              <option v-for="t in tiers" :key="t" :value="t">{{ titles[t] }}</option>
            </select></label>
            <label>个人开支<select v-model.number="expense" aria-label="个人开支">
              <option v-for="(c, i) in scenario.costs.slice(0, 8)" :key="i" :value="i">
                {{ c.upfront ? '期初 ' + c.upfront + ' 元 + ' : '' }}每月 {{ c.monthly }} 元
              </option>
            </select></label>
          </div>
          <div class="ls-grid">
            <div><small>开支前 · B − K</small><strong>{{ signed(scenario.economics.spread, 2) }} 元</strong></div>
            <div><small>新增开支终值</small><strong>{{ money(cost.future, 2) }} 元</strong></div>
            <div><small>扣开支后 · B − K</small><strong :class="tone(cost.edge)">{{ signed(cost.edge, 2) }} 元</strong></div>
            <div><small>滚动一年领先窗口</small><strong>{{ cost.wins }} / {{ scenario.windows.length }}</strong></div>
          </div>
          <p>按 {{ scenario.economics.months }} 个完整月计算，B 相对 K 新增现金与时间折价合计 {{ money(cost.nominal) }} 元，按 K 表现折算到期末。个人实际开支和可承受亏损上限待定。仅 B 提高费用或推迟提前卖出时，净差也包含情景本身的影响。</p>
          <div class="ls-table">
            <table aria-label="整月重抽区间">
              <thead><tr><th>重抽块长</th><th>扣开支后净差区间</th><th>同额净差区间 · 零新增开支</th></tr></thead>
              <tbody>
                <tr v-for="(x, i) in scenario.equal.K.intervals" :key="x.block">
                  <td>{{ x.block }} 个月</td>
                  <td>{{ interval(scenario.costs[expense + 8 * i].low, scenario.costs[expense + 8 * i].high) }}</td>
                  <td>{{ interval(x.low, x.high) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <details>
            <summary>比较五种情景的净差 · 零新增开支</summary>
            <div class="ls-table">
              <table aria-label="情景净差比较">
                <thead><tr><th>情景</th><th>B − K / 元</th><th>L − K / 元</th><th>B − L / 元</th></tr></thead>
                <tbody>
                  <tr v-for="t in tiers" :key="t" :class="{ 'highlight': t === tier }">
                    <td>{{ titles[t] }}</td><td>{{ signed(period.cases[t].economics.spread, 2) }}</td><td>{{ signed(period.cases[t].stats.L.profit - period.cases[t].stats.K.profit, 2) }}</td>
                    <td>{{ signed(period.cases[t].equal.L.actual, 2) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </details>
        </section>
        <section class="ls-card">
          <h2>本金 30 万元，每月尝试提取 3 万元</h2>
          <p>沿用上方交易情景，另按滚动 12 个月重新起算。允许动用本金，不计个人新增开支。窗口相互重叠。</p>
          <div class="ls-grid">
            <div v-for="b in books" :key="b">
              <h3>{{ b }} · {{ labels[b] }}</h3>
              <small>全年提款缺口中位数</small>
              <strong>{{ money(scenario.payouts[b].median_gap, 2) }} 元</strong>
              <span>足额 {{ scenario.payouts[b].full }} / {{ scenario.windows.length }} 次，其中保住本金 {{ scenario.payouts[b].preserve }} 次</span>
            </div>
          </div>
        </section>
      </template>
      <footer>历史模拟 · 沿用前十阶段历史 · 独立前瞻样本为零 · 不用于实盘决策</footer>
    </template>
  </article>
</template>
<style scoped>
.rebound-study { overflow-wrap: anywhere }
.rebound-study .ls-row > select { margin: 0 }
.rebound-study .ls-banner h2 { font-size: clamp(19px, 2.3vw, 23px) }
.rebound-study button:disabled { opacity: .5; cursor: default }
.rebound-study summary { font-weight: 600 }
.rebound-study details[open] summary { margin-bottom: 10px }
.rebound-study .ls-table :is(th,td):first-child { position: sticky; left: 0; background: var(--wash) }
.rebound-study .ls-table td:first-child { background: white }
.rebound-study .ls-table .highlight, .rebound-study .ls-table .highlight td:first-child { background: #e6f5f1 }
.rebound-study .ls-row > label { max-width: 100% }
.metrics, .steps { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px }
.steps { padding: 0; margin: 0; list-style: none }
.steps li { padding: 12px 15px; border-radius: 8px; background: var(--wash); border-left: 3px solid #93aec1 }
.steps li.current { background: #e6f5f1; border-color: var(--brand) }
.steps h3 { margin-top: 4px }
.rates { display: grid; gap: 10px }
.rates > div { display: grid; grid-template-columns: 110px 1fr 90px 68px; align-items: center; gap: 12px; text-align: right }
.rates b { text-align: left }
.rates > div > div { height: 18px; background: var(--wash); border-radius: 4px; overflow: hidden }
.rates i { display: block; height: 100%; background: #7891a5 }
.rates strong { font-size: 19px }
.rates span { color: var(--muted) }
.bars { display: grid; grid-template-columns: repeat(10,minmax(0,1fr)); background: var(--wash); border-radius: 9px }
.bars button { border: 0; padding: 10px 3px 6px; background: transparent }
.bars button[aria-pressed=true], .bars button:hover { background: #dce8ee; font-weight: 700 }
.bars span { display: flex; justify-content: center; gap: 5%; align-items: end; border-bottom: 1px solid #8aa3b0; height: 156px }
.bars i { width: 32%; border-radius: 3px 3px 0 0 }
.swatch { display: inline-block; height: 11px; width: 11px; border-radius: 2px; margin-right: 6px }
.coil, .rates > div:first-child i { background: var(--brand) }
.weak, .rates > div:nth-child(2) i { background: #b95738 }
.ls-axis svg { cursor: default }
.axis-ticks { display: flex; justify-content: space-between; margin: -12px 4px 0 65px; color: var(--muted); font-size: 12px }
@media(max-width:760px) {
  .metrics, .steps { grid-template-columns: 1fr; gap: 8px }
  .metrics > div { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; flex-wrap: wrap }
  .steps li { padding: 9px 12px }
  .rebound-study nav.ls-switch { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)) }
  .rebound-study nav.ls-switch button { grid-column: span 2; padding-inline: 3px }
  .rates > div { grid-template-columns: 95px 1fr 64px 50px; font-size: 13px; gap: 4px }
  .rates strong { font-size: 14px }
  .rates > div > div { height: 12px }
  .bars button { font-size: 13px; padding-inline: 1px }
  .ls-axis svg { height: 132px }
  .rebound-study .ls-row:has(select) { gap: 6px }
  .rebound-study .ls-row > select { flex: 1; min-width: 140px }
  .rebound-study .ls-row:has(select) :is(button,select) { font-size: 13px; padding-inline: 4px }
}
@media(max-width:600px) {
  .rebound-study .ls-grid:not(.ls-two) { grid-template-columns: repeat(2, minmax(0, 1fr)) }
  .rebound-study .ls-grid > div strong { font-size: clamp(14px, 4.2vw, 17px) }
  .rebound-study .ls-table :is(th,td) { padding: 8px; font-size: 13px }
  .rebound-study .ls-table :is(td,th):first-child { white-space: normal; min-width: 98px; max-width: 112px }
  .rebound-study .ls-card > .ls-table::before { content: '左右滑动查看表格'; color: var(--muted); font-size: 12px }
}
</style>
