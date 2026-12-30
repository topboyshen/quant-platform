<script setup lang="ts">
import { computed, onMounted, ref, shallowRef, watch } from 'vue'
import type { Band } from './industry'
import { money, pct, reasons, signed } from './leaders'
import LeadersChart from './LeadersChart.vue'
import { states } from './rotation'
import { books, labels, openCapture, tiers, titles, type Book, type Reference, type Report, type Tier } from './capture'
import './leaders.css'

const props = defineProps<{ embedded?: File }>()
const report = shallowRef<Report>()
const busy = ref(false), error = ref('')
const pages = ['收益集中度', '关键持有日', '大行情捕获', '事件复查', '账户比较', '开支与提款']
const page = ref(0), band = ref<Band>('recent'), all = ref(false)
const reference = ref<Reference>('K'), tier = ref<Tier>('standard'), expense = ref(0)
const book = ref<Book>('C'), unit = ref<'events' | 'days'>('events'), bigOnly = ref(false), day = ref(0)
const focus = ref(''), step = ref(0), reveal = ref(false)
const period = computed(() => report.value?.bands[band.value])
const base = computed(() => period.value?.cases.standard)
const matched = computed(() => base.value?.equal[reference.value])
const scenario = computed(() => period.value?.cases[tier.value])
const cost = computed(() => scenario.value?.costs[expense.value])
const test = computed(() => all.value ? period.value?.all_test : period.value?.test)
const scope = computed(() => period.value?.events.filter(e => all.value || e.admission === 'admitted') ?? [])
const size = computed(() => base.value?.focus[book.value][unit.value])
const events = computed(() => new Map(period.value?.events.map(e => [e.event, e])))
const decisions = computed(() => {
  const rows = base.value?.attribution.filter(a => {
    const e = events.value.get(a.event)
    return e?.admission === 'admitted' && e.big === true && e.ready && e.confirmed !== null && !!e.dates[e.confirmed]
  }) ?? []
  const cents = (book: 'C' | 'K' | 'D') => rows.reduce((sum, a) => sum + Math.round(a[book] * 100), 0)
  const c = cents('C'), k = cents('K'), d = cents('D')
  return { n: rows.length, C: c / 100, K: k / 100, D: d / 100, vsK: (c - k) / 100, vsD: (c - d) / 100 }
})
const keyName = (key: string) => events.value.has(key) ? key.slice(0, 10) + ' ' + events.value.get(key)!.name : key
const profile = computed(() => test.value?.profile.map(r => ({ ...r, value: bigOnly.value ? r.big_mean : r.mean })) ?? [])
const scale = computed(() => 48 / Math.max(1e-8, ...profile.value.map(r => Math.abs(r.value ?? 0))))
const selected = computed(() => profile.value[day.value])
const checks = computed(() => period.value?.robustness.filter(r => r.scope === (all.value ? 'all' : 'admitted')).map(r => ({
  ...r, label: r.by === 'exclude_year' ? r.value + ' 年' : scope.value.find(e => e.group === r.value)?.name,
})))
const event = computed(() => scope.value.find(e => e.event === focus.value) ?? scope.value[0])
const at = computed(() => scope.value.findIndex(e => e === event.value))
const reviews = computed(() => event.value?.reviews.slice(0, step.value + 1) ?? [])
const confirmed = computed(() => reviews.value.find(r => r.trigger))
const contribution = computed(() => base.value?.attribution.find(a => a.event === event.value?.event))
const pp = (x: number | null) => x === null ? '—' : signed(x * 100, 2) + ' 个百分点'
const tone = (n: number | null) => !n ? '' : n > 0 ? 'ls-positive' : 'ls-negative'
const interval = (a: number, b: number) => signed(a, 2) + ' 至 ' + signed(b, 2) + ' 元'
const range = (a: number | null, b: number | null) => a === null || b === null ? '有效重抽不足' : signed(a * 100, 2) + ' 至 ' + signed(b * 100, 2) + ' 个百分点'
watch([band, all], () => { focus.value = '' }, { flush: 'sync' })
watch([band, all, event, page], () => { reveal.value = false; step.value = 0 })
watch(step, () => { reveal.value = false })
function inspect(key: string) {
  all.value = false
  page.value = 3
  focus.value = key
}
async function read(file?: File) {
  if (!file || busy.value) return
  busy.value = true
  report.value = undefined
  error.value = ''
  try {
    const next = await openCapture(file)
    page.value = expense.value = step.value = 0
    all.value = reveal.value = false
    focus.value = ''
    band.value = 'recent'
    tier.value = 'standard'
    reference.value = 'K'
    book.value = 'C'
    unit.value = 'events'
    day.value = 0
    bigOnly.value = false
    report.value = next
  } catch {
    error.value = '文件核验失败。请选择本机生成、文件名含完整摘要的第十阶段原件。'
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
  <article class="leaders-study capture-study">
    <header class="ls-row">
      <div>
        <span class="ls-kicker">第十阶段&emsp;/&emsp;A 股历史研究</span>
        <h1>主线趋势的收益集中度、关键持有日与大行情捕获能力</h1>
      </div>
      <label v-if="!embedded" class="ls-upload">本机读取报告
        <input type="file" accept=".gz" :disabled="busy" @change="choose">
      </label>
    </header>
    <p v-if="busy" role="status">正在本机核对文件摘要、逐日贡献和模拟账户…</p>
    <p v-else-if="error" role="alert" class="ls-alert">{{ error }}</p>
    <section v-else-if="!report" class="ls-card">
      <h2>从本机打开第十阶段研究文件</h2>
      <p>选择原始 <code>capture-&lt;64 位摘要&gt;.json.gz</code> 文件。保留完整文件名，无需解压。数据仅在当前页面读取，不上传。刷新后需重新选择。</p>
      <ol class="steps">
        <li><small>01 · 收益集中度</small><h3>少了最赚钱的三次，账户还盈利吗？</h3></li>
        <li><small>02 · 关键持有日</small><h3>大涨集中在持有期的哪几天？</h3></li>
        <li class="current"><small>03 · 大行情捕获</small><h3>连续退潮时留一席，能减少卖早的损失吗？</h3></li>
      </ol>
      <p>若已持有内嵌数据的本机 HTML 报告，请直接在浏览器中打开。报告含私人研究数据，请妥善保管。</p>
    </section>

    <template v-if="report && period && base && matched && scenario && cost && test && size">
      <section class="ls-banner">
        <div class="ls-row">
          <div class="ls-switch" aria-label="历史区间">
            <button :aria-pressed="band === 'recent'" @click="band = 'recent'">主样本</button>
            <button :aria-pressed="band === 'early'" @click="band = 'early'">早期反证</button>
          </div>
          <span>{{ period.from }} 至 {{ period.through }} · {{ period.sessions }} 个交易日</span>
        </div>
        <template v-if="page !== 3">
          <h2>{{ period.verdict.stop ? '停止本版盈利候选' : '证据不足' }} · 连续退潮留最强一席{{ period.verdict.direction > 0 ? '在本段历史中跑赢' : '未跑赢' }}持有 20 日</h2>
          <div class="metrics">
            <div><span>留最强相对持满 · C − K</span><strong>{{ signed(period.verdict.direction, 2) }} 元</strong></div>
            <div><span>留最强相对全退 · C − D</span><strong>{{ signed(period.verdict.retained, 2) }} 元</strong></div>
            <div><span>同额净差 · C − K</span><strong>{{ signed(period.verdict.matched, 2) }} 元</strong></div>
          </div>
          <p>各账本金 30 万元，扣标准交易费用，未提款，新增个人开支按零计算。C 净盈亏 {{ signed(base.stats.C.profit, 2) }} 元，K 为 {{ signed(base.stats.K.profit, 2) }} 元。C 盈亏、相对 K 净差或同额净差任一非正即停止。</p>
        </template>
        <h2 v-else>按当时可见的收盘信息核对留股决定，再揭晓后续表现</h2>
      </section>
      <nav class="ls-switch" aria-label="研究主题">
        <button v-for="(name, i) in pages" :key="name" :aria-pressed="page === i" @click="page = i">{{ name }}</button>
      </nav>
      <div v-if="page === 1 || page === 3" class="ls-row">
        <div class="ls-switch" aria-label="研究范围">
          <button :aria-pressed="!all" @click="all = false">原分配</button>
          <button :aria-pressed="all" @click="all = true">全部机会</button>
        </div>
        <small>{{ scope.length }} 次机会{{ all ? ' · 含未获配机会，账户不变' : '' }}</small>
      </div>

      <template v-if="page === 0">
        <section class="ls-card">
          <div class="ls-row">
            <h2>盈利依赖少数{{ unit === 'events' ? '机会' : '交易日' }}吗？</h2>
            <label>查看账户<select v-model="book" aria-label="集中度账户">
              <option v-for="b in books" :key="b" :value="b">{{ b }} · {{ labels[b] }}</option>
            </select></label>
          </div>
          <div class="ls-row">
            <div class="ls-switch" aria-label="贡献单位">
              <button :aria-pressed="unit === 'events'" @click="unit = 'events'">按获配机会</button>
              <button :aria-pressed="unit === 'days'" @click="unit = 'days'">按交易日</button>
            </div>
            <small>正贡献 {{ size.winners }} / {{ size.n }} 项 · 标准费用</small>
          </div>
          <div class="ls-grid" data-testid="concentration">
            <div><small>账户净盈亏</small><strong>{{ signed(size.net, 2) }} 元</strong></div>
            <div><small>最大三项正贡献</small><strong>{{ money(size.top3, 2) }} 元</strong></div>
            <div><small>占正贡献合计</small><strong>{{ pct(size.share) }}</strong></div>
            <div><small>扣去前三后的净额</small><strong :class="tone(size.without)">{{ signed(size.without, 2) }} 元</strong></div>
          </div>
          <div v-if="size.winners" class="ranking">
            <div v-for="(r, i) in size.leaders" :key="r.key" class="rank">
              <button v-if="unit === 'events'" @click="inspect(r.key)">{{ keyName(r.key) }} →</button>
              <b v-else>{{ r.key }}</b>
              <div aria-hidden="true"><i :class="{ top: i < 3 }" :style="{ width: 100 * r.net / size.top1 + '%' }" /></div>
              <b>{{ money(r.net, 2) }} 元</b>
            </div>
          </div>
          <p v-else>没有正贡献，无法计算集中度。</p>
          <p>{{ unit === 'events' ? '机会按实际持仓归集，点击日期和行业复查当时信息。' : '交易日按全账户净资产变化归集，同一天多笔持仓合并计算。' }}按盈利额列出前五项，前三项用深色标出。扣去前三只做静态减法，保留原资金路径，事前无法知道排名。</p>
          <div class="ls-after">
            <b>正贡献 {{ money(size.positive, 2) }} 元 · 负贡献 {{ signed(size.negative, 2) }} 元 · 前五项 {{ money(size.top5, 2) }} 元</b>
            <span>正贡献份额平方和 {{ size.hhi?.toFixed(4) ?? '—' }}，倒数相当于 {{ size.effective?.toFixed(2) ?? '—' }} 项等额盈利。等效项数越少，收益越集中。</span>
          </div>
        </section>
        <section class="ls-card">
          <h2>持满 20 日的 K 账户赚得最多的三天，其他账户赚了多少？</h2>
          <p>{{ base.focus.K.days.leaders.slice(0, 3).map(r => r.key).join('、') || 'K 无正贡献日' }}。所有账户用相同日期比较，占比和扣减按各自排名计算。</p>
          <div class="ls-table">
            <table aria-label="各账户收益集中度">
              <thead><tr><th>账户</th><th>K 最佳三日合计 / 元</th><th>前三机会占比</th><th>去前三机会 / 元</th><th>前三日占比</th><th>去前三日 / 元</th></tr></thead>
              <tbody><tr v-for="b in books" :key="b" :class="{ highlight: b === book }">
                <td>{{ b }} · {{ labels[b] }}</td><td>{{ signed(base.focus[b].missed, 2) }}</td>
                <td>{{ pct(base.focus[b].events.share) }}</td><td>{{ signed(base.focus[b].events.without, 2) }}</td>
                <td>{{ pct(base.focus[b].days.share) }}</td><td>{{ signed(base.focus[b].days.without, 2) }}</td>
              </tr></tbody>
            </table>
          </div>
        </section>
        <section class="ls-card">
          <h2>保留名额但不买入，账户会怎样变化？</h2>
          <p>C 和 K 各自跳过盈利最多的原获配机会，原名额照占 20 日，重新计算后续买卖。重跑结果与静态扣减的差额体现预算及后续订单的影响。排除名单仅在事后可知。</p>
          <div class="ls-table">
            <table aria-label="排除最佳机会后重跑">
              <thead><tr><th>账户</th><th>排除机会</th><th>静态扣减后 / 元</th><th>重跑净盈亏 / 元</th><th>后续影响 / 元</th></tr></thead>
              <tbody v-for="b in ['C', 'K'] as const" :key="b">
                <tr v-for="r in period.impact[b]" :key="r.count">
                  <td>{{ b }} · {{ labels[b] }}</td><td>前 {{ r.count }} 项（实际 {{ r.excluded.length }}）</td>
                  <td>{{ signed(r.static, 2) }}</td><td>{{ signed(r.profit, 2) }}</td><td>{{ signed(r.downstream, 2) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </template>

      <template v-else-if="page === 1">
        <section class="ls-card">
          <div class="ls-row">
            <h2>持有第几天贡献了涨幅？</h2>
            <div class="ls-switch" aria-label="路径分组">
              <button :aria-pressed="!bigOnly" @click="bigOnly = false">全部完整路径</button>
              <button :aria-pressed="bigOnly" @click="bigOnly = true">仅大行情</button>
            </div>
          </div>
          <p>三席第 1 日开盘等权买入后不调仓。第 21 日开盘累计涨幅至少 10% 记作大行情。仅纳入 21 个复权开盘价都齐全的机会，按机会等权，未扣费。</p>
          <div class="ls-grid">
            <div><small>完整 / 期末可判定</small><strong>{{ bigOnly ? test.big_complete : test.complete }} / {{ bigOnly ? test.big : test.n }}</strong></div>
            <div><small>20 日平均涨幅</small><strong>{{ pct(bigOnly ? test.big_mean : test.mean) }}</strong></div>
            <div><small>各自去掉最佳三天后</small><strong>{{ pct(bigOnly ? test.big_residual : test.residual) }}</strong></div>
            <div><small>获知期末涨幅后才可分组</small><strong>{{ test.big }} 次大行情</strong></div>
          </div>
          <h3>逐日平均贡献 · 点击日序查看数值</h3>
          <div class="days" aria-label="逐日平均贡献">
            <button v-for="(r, i) in profile" :key="r.day" :aria-pressed="day === i" :aria-label="'第 ' + r.day + ' 日 ' + pp(r.value)" @click="day = i">
              <i><em :class="{ loss: (r.value ?? 0) < 0 }" :style="{ height: Math.abs(r.value ?? 0) * scale + '%' }" /></i>
              <span>{{ r.day }}</span>
            </button>
          </div>
          <div v-if="selected" class="ls-after" data-testid="day-detail">
            <b>第 {{ selected.day }} 日开盘至第 {{ selected.day + 1 }} 日开盘 · 平均贡献 {{ pp(selected.value) }}</b>
            <span>全部完整路径中，贡献为正 {{ selected.positive }} / {{ selected.n }} 次，中位数 {{ pp(selected.median) }}。{{ test.big_complete }} 次完整大行情中，{{ selected.peaks }} 次在这一天贡献最大。</span>
          </div>
          <p>柱高表示累计涨幅较上一开盘的变化，以初始本金为基准。零线上方为正，下方为负。每次机会分别扣去最大的三个正贡献再取均值，无法据此预先跳过这些日子。横线表示无有效样本。</p>
          <details>
            <summary>查看二十天完整数据</summary>
            <div class="ls-table">
              <table aria-label="二十天持有日贡献">
                <thead><tr><th>持有日</th><th>均值</th><th>中位数</th><th>正贡献次数</th><th>大行情均值</th><th>大行情最佳日次数</th></tr></thead>
                <tbody><tr v-for="r in profile" :key="r.day">
                  <td>第 {{ r.day }} 日</td><td>{{ pp(r.mean) }}</td><td>{{ pp(r.median) }}</td>
                  <td>{{ r.positive }} / {{ r.n }}</td><td>{{ pp(r.big_mean) }}</td><td>{{ r.peaks }}</td>
                </tr></tbody>
              </table>
            </div>
          </details>
        </section>
      </template>

      <template v-else-if="page === 2">
        <section class="ls-card">
          <h2>同一批大行情，各账实际赚了多少？</h2>
          <p>原获配 {{ period.test.events }} 次，其中 {{ period.test.n }} 次可以判定。原三席从第 1 日至第 21 日开盘等权涨幅至少 10% 的有 {{ period.test.big }} 次，其中至少 20% 的有 {{ period.test.huge }} 次。未扣费涨幅仅用于事后分组。</p>
          <div class="ls-grid">
            <div><small>C 大行情净盈亏</small><strong>{{ signed(base.focus.C.big_net, 2) }} 元</strong></div>
            <div><small>K 大行情净盈亏</small><strong>{{ signed(base.focus.K.big_net, 2) }} 元</strong></div>
            <div><small>C 相对 K 捕获比例</small><strong>{{ pct(base.focus.C.capture) }}</strong></div>
            <div><small>C 在大行情中盈利</small><strong>{{ base.focus.C.kept }} / {{ period.test.big }} 次</strong></div>
          </div>
          <div class="ls-after" data-testid="retention-decisions">
            <h3>真正面临留股选择的大行情 · {{ decisions.n }} / {{ period.test.big }} 次</h3>
            <span>仅统计原获配大行情中连续两段退潮、三席可排序且次一开盘在样本期内的机会。其他大行情的盈利不能归功于留股。</span>
            <template v-if="decisions.n">
              <b>仅这批机会的净差 · C − K {{ signed(decisions.vsK, 2) }} 元 · C − D {{ signed(decisions.vsD, 2) }} 元</b>
              <span>留最强 C {{ signed(decisions.C, 2) }} 元 · 持满 K {{ signed(decisions.K, 2) }} 元 · 全退 D {{ signed(decisions.D, 2) }} 元</span>
            </template>
            <b v-else>无可比较的留股机会。</b>
            <small>按标准费用计算。各账的资金预算和实际成交差异也会影响净额。</small>
          </div>
          <div class="ls-table">
            <table aria-label="大行情捕获比例">
              <thead><tr><th>账户</th><th>捕获比例</th><th>盈利次数</th><th>大行情 / 元</th><th>非大行情 / 元</th><th>未知 / 元</th><th>合计 / 元</th></tr></thead>
              <tbody><tr v-for="b in books" :key="b" :class="{ highlight: b === 'C' || b === 'K' }">
                <td>{{ b }} · {{ labels[b] }}</td><td>{{ pct(base.focus[b].capture) }}</td><td>{{ base.focus[b].kept }}</td>
                <td>{{ signed(base.focus[b].big_net, 2) }}</td><td>{{ signed(base.focus[b].other_net, 2) }}</td>
                <td>{{ signed(base.focus[b].unknown_net, 2) }}</td><td>{{ signed(base.stats[b].profit, 2) }}</td>
              </tr></tbody>
            </table>
          </div>
          <p>各组分别汇总实际模拟盈亏，含标准交易费用与期末估值。捕获比例等于大行情净额除以同期 K 的大行情净额，可超过 100%，分母非正则留空。缺起点或终点的机会归入未知。</p>
        </section>
        <section class="ls-card">
          <h2>退潮时最强的一席，之后还能跑赢另两席吗？</h2>
          <p>首次连续两段退潮后，以信号次日开盘至第 21 日开盘的涨幅为准，计算所留最强席减去另两席平均涨幅，未扣费。按入场月以四个月为一块重抽 10,000 次，保留空月，有效次数不足 95% 不给区间。</p>
          <div class="ls-grid ls-two">
            <div v-for="t in [period.test, period.all_test]" :key="t === period.test ? 'original' : 'all'">
              <h3>{{ t === period.test ? '原分配' : '全部机会' }} · {{ t.events }} 次</h3>
              <small>连续退潮 {{ t.triggered }} 次 · 可排名 {{ t.ready }} 次 · 有效配对 {{ t.pairs }} 次</small>
              <strong :class="tone(t.edge)">{{ pp(t.edge) }}</strong>
              <span>领先 {{ t.wins }} 次，覆盖 {{ t.months }} 个入场月</span>
              <span>平均差的 95% 区间 {{ range(t.low, t.high) }}</span>
              <span v-if="t.sparse" class="ls-alert">样本稀疏，有效配对少于 10 次或不足 4 个入场月。</span>
            </div>
          </div>
          <details>
            <summary>逐年、逐行业剔除</summary>
            <div class="ls-switch" aria-label="剔除范围">
              <button :aria-pressed="!all" @click="all = false">原分配</button>
              <button :aria-pressed="all" @click="all = true">全部机会</button>
            </div>
            <div class="ls-table">
              <table aria-label="剔除检查">
                <thead><tr><th>剔除</th><th>机会</th><th>大行情 / 已知</th><th>领先 / 有效配对</th><th>平均差</th><th>样本稀疏</th></tr></thead>
                <tbody><tr v-for="r in checks" :key="r.by + r.value">
                  <td>{{ r.label }}</td><td>{{ r.events }}</td><td>{{ r.big }} / {{ r.n }}</td><td>{{ r.wins }} / {{ r.pairs }}</td>
                  <td>{{ pp(r.edge) }}</td><td>{{ r.sparse ? '是' : '否' }}</td>
                </tr></tbody>
              </table>
            </div>
          </details>
          <button class="ls-jump" @click="page = 3"><b>逐次复查</b>&emsp;还原退潮时的留股选择 →</button>
        </section>
      </template>

      <section v-else-if="page === 3" class="ls-card">
        <div class="ls-row">
          <h2>每五日核对一次，连续两次退潮才触发</h2>
          <small>标准交易情景</small>
        </div>
        <template v-if="event">
          <div class="ls-row">
            <select aria-label="选择事件" :value="event.event" @change="focus = ($event.target as HTMLSelectElement).value">
              <option v-for="e in scope" :key="e.event" :value="e.event">{{ e.signal }} · {{ e.name }} {{ e.etf }}</option>
            </select>
            <div class="ls-row">
              <button :disabled="at <= 0" @click="focus = scope[at - 1].event">上一次</button>
              <small>{{ at + 1 }} / {{ scope.length }}</small>
              <button :disabled="at + 1 >= scope.length" @click="focus = scope[at + 1].event">下一次</button>
            </div>
          </div>
          <p>{{ event.signal }} 确认 {{ event.name }}，第 1 日 {{ event.entry }}。原分配为「{{ reasons[event.admission] }}」。获配表示计划买入，不保证成交。</p>
          <ol class="steps">
            <li v-for="(code, i) in event.codes" :key="code">
              <small>第 {{ i + 1 }} 席 · {{ code }}</small><h3>{{ event.names[i] }}</h3>
            </li>
          </ol>
          <div v-if="reviews.length" class="ls-switch" aria-label="查看截至哪日的证据">
            <button v-for="(r, i) in event.reviews" :key="r.offset" :aria-pressed="step === i" @click="step = i">第 {{ r.offset }} 日收盘</button>
          </div>
          <p>每段只看过去五日。行业 ETF 下跌且原三席之外的有效同业过半下跌，才算退潮。至少需 5 只、且覆盖 80% 的同业。资料不足或未退潮均会打断连续性。</p>
          <ol v-if="reviews.length" class="steps" data-testid="reviews">
            <li v-for="(r, j) in reviews" :key="r.offset" :class="{ current: j === step }">
              <small>{{ r.asof }} · 第 {{ r.offset }} 日</small>
              <h3>{{ states[r.regime] }}</h3>
              <div>行业 ETF {{ pct(r.sector) }}</div>
              <div>同业 {{ r.up }} 涨 · {{ r.down }} 跌 · {{ r.flat }} 平</div>
              <small>有效 {{ r.valid }} / {{ r.eligible }} 只，门槛 {{ r.needed }} 只</small>
            </li>
          </ol>
          <div class="ls-after">
            <template v-if="confirmed">
              <b>第 {{ confirmed.offset }} 日首次连续退潮。按行业确认收盘至当日收盘的复权涨幅排序，同分按代码升序。</b>
              <span v-for="(code, i) in event.codes" :key="code">{{ code }} · {{ event.names[i] }}&emsp;{{ pct(event.strength[i]) }}</span>
              <span v-if="!event.ready">三席行情不齐，C、W、E 均保留原三席，不再重选。</span>
              <span v-for="b in ['C', 'W', 'E'] as const" :key="b">{{ b }} · {{ labels[b] }}&emsp;{{ event.keep[b].join('、') || '全部退出' }}</span>
              <small>第 {{ confirmed.offset + 1 }} 日开盘起尝试卖出未保留的持仓，受阻逐日重试。未买成的拟留席位不递补。</small>
            </template>
            <b v-else-if="reviews.length">截至第 {{ reviews[step].offset }} 日，未触发连续退潮，C 保留原三席。</b>
            <b v-else>历史区间未覆盖首次复查日期。</b>
          </div>
          <button class="ls-jump" data-testid="reveal" :aria-expanded="reveal" @click="reveal = !reveal">
            <b>{{ reveal ? '收起后续结果' : '揭晓全部观察、后续表现和模拟成交' }}</b>
          </button>
          <div v-if="reveal" class="ls-after outcomes" data-testid="outcomes">
            <h3>{{ event.big === null ? '期末涨幅未知' : event.big ? '大行情' : '未达到大行情门槛' }} · 20 日涨幅 {{ pct(event.whole) }}</h3>
            <span>{{ event.reviews.map(r => '第 ' + r.offset + ' 日 ' + states[r.regime]).join(' → ') || '区间内无复查数据' }}</span>
            <span>连续退潮次日开盘至第 21 日开盘，三席平均涨幅 {{ pct(event.tail) }}，所留最强席相对另两席平均差 {{ pp(event.edge) }}。</span>
            <span>{{ !event.complete ? '路径不完整' : event.best ? '最大正贡献在第 ' + event.best + ' 日' : '没有正贡献日' }} · 最佳三天合计 {{ pp(event.top3) }} · 扣去后 {{ pct(event.residual) }}</span>
            <p>横线表示未触发、未到期、缺价或无有效样本。逐日贡献及排名为事后统计，未用于留股。</p>
            <details>
              <summary>逐日查看三席开盘涨幅</summary>
              <div class="ls-table">
                <table aria-label="本次逐日贡献">
                  <thead><tr><th>持有日 · 开盘区间</th><th>当日贡献</th><th>累计涨幅</th></tr></thead>
                  <tbody><tr v-for="(v, j) in event.moves" :key="j">
                    <td>第 {{ j + 1 }} 日 · {{ event.dates[j] ?? '未到期' }} → {{ event.dates[j + 1] ?? '未到期' }}</td>
                    <td data-label="当日贡献">{{ pp(v) }}</td><td data-label="累计涨幅">{{ pct(event.curve[j]) }}</td>
                  </tr></tbody>
                </table>
              </div>
            </details>
            <template v-if="contribution">
              <h3>C 买入 {{ contribution.buys }} 席，第 21 日前卖出 {{ contribution.exits }} 席</h3>
              <div class="ls-table">
                <table aria-label="本次模拟盈亏">
                  <thead><tr><th>账户</th><th>净盈亏 / 元</th></tr></thead>
                  <tbody><tr v-for="b in books" :key="b">
                    <td>{{ b }} · {{ labels[b] }}</td><td data-label="净盈亏 / 元">{{ signed(contribution[b], 2) }}</td>
                  </tr></tbody>
                </table>
              </div>
            </template>
            <p v-else>本次未获配，只作价格观察。</p>
          </div>
        </template>
        <p v-else>当前范围没有符合条件的事件。</p>
      </section>

      <template v-else-if="page === 4">
        <section class="ls-card">
          <div class="ls-row">
            <h2>C 扣费后的表现如何？</h2>
            <label>对照账户<select v-model="reference" aria-label="对照账户">
              <option v-for="b in books.filter(b => b !== 'C')" :key="b" :value="b">C − {{ b }} · {{ labels[b] }}</option>
            </select></label>
          </div>
          <LeadersChart :active="base.daily.C" :reference="base.daily[reference]" :left="labels.C" :right="labels[reference]" :pair="'C − ' + reference" />
          <div class="ls-grid">
            <div><small>实际净差</small><strong>{{ signed(matched.actual, 2) }} 元</strong></div>
            <div><small>同额净差</small><strong>{{ signed(matched.matched, 2) }} 元</strong></div>
            <div><small>未匹配差额</small><strong>{{ signed(matched.unmatched, 2) }} 元</strong></div>
            <div><small>共同本金占较大累计投入</small><strong>{{ pct(matched.overlap) }}</strong></div>
          </div>
          <div class="ls-after" data-testid="fee-bridge">
            <b v-if="matched.overlap">同额费用前收益差 {{ signed(matched.matched + matched.fees - matched.A_fees, 2) }} 元 · 费用差贡献 {{ signed(matched.A_fees - matched.fees, 2) }} 元</b>
            <b v-else>没有共同本金，无法比较费用前收益。</b>
            <span>交易费用合计，C 为 {{ money(matched.fees, 2) }} 元，{{ reference }} 为 {{ money(matched.A_fees, 2) }} 元。</span>
            <span>隔夜和日内分别用两账较小本金缩放收益，保留两边全部交易费用。共同本金占比以两账中较大的累计分段本金为分母。</span>
          </div>
        </section>
        <section class="ls-card">
          <h2>八本独立账户 · 标准费用</h2>
          <p>第 1 日尝试买入。每组最多占六分之一，最多三组，总预算半仓。持有 N 日指第 N + 1 日开盘首次尝试卖出。C、D、W、E 响应首次连续两段退潮，S 响应首次退潮。未触发则持满 20 日，卖出受阻逐日重试。全部按原名额占用 20 日。</p>
          <div class="ls-table">
            <table aria-label="八账户标准费用比较">
              <thead><tr><th>账户</th><th>净盈亏 / 元</th><th>交易费 / 元</th><th>最大回撤</th><th>平均仓位</th><th>买入笔数</th><th>买入受阻</th><th>卖出受阻</th></tr></thead>
              <tbody>
                <tr v-for="b in books" :key="b" :class="{ highlight: b === 'C' || b === reference }">
                  <td>{{ b }} · {{ labels[b] }}</td>
                  <td :class="tone(base.stats[b].profit)">{{ signed(base.stats[b].profit, 2) }}</td>
                  <td>{{ money(base.stats[b].costs, 2) }}</td><td>{{ pct(base.stats[b].drawdown) }}</td>
                  <td>{{ pct(base.stats[b].mean_exposure) }}</td><td>{{ base.stats[b].buys }}</td><td>{{ base.stats[b].blocked }}</td><td>{{ base.stats[b].retries }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="ls-after">
            <b>C {{ period.verdict.above_simple ? '超过全部' : '未同时超过' }}简单对照 K、D、W、E，{{ period.verdict.above_random ? '超过' : '未超过' }}随机中位数。</b>
            <span v-if="period.verdict.drawdown_flag" class="ls-alert">C 最大回撤高于 K 或高于 15% 研究线。研究线不代表个人可接受的亏损上限。</span>
            <b>随机保留一席 {{ period.random.paths }} 次，净盈亏中位数 {{ signed(period.random.median, 2) }} 元</b>
            <span>随机结果的 2.5% 至 97.5% 分位区间 {{ interval(period.random.low, period.random.high) }}，平均仓位中位数 {{ pct(period.random.median_exposure) }}。</span>
            <span>对 {{ period.random.pool }} 次获配、已确认退潮且能排序并在期内发单的机会，各自随机留一席，重跑标准 C 账户。出现 {{ period.random.unique }} 种安排。{{ period.random.at_least }} 次重跑的净盈亏达到或超过 C，其中 {{ period.random.equal }} 次相同。组合可能重叠，次数无法估计未来盈利概率。</span>
          </div>
        </section>
      </template>

      <template v-else>
        <section class="ls-card">
          <h2>扣除新增个人开支后，留最强一席还有优势吗？</h2>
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
            <div><small>开支前 · C − K</small><strong>{{ signed(scenario.economics.spread, 2) }} 元</strong></div>
            <div><small>新增开支终值</small><strong>{{ money(cost.future, 2) }} 元</strong></div>
            <div><small>扣开支后 · C − K</small><strong :class="tone(cost.edge)">{{ signed(cost.edge, 2) }} 元</strong></div>
            <div><small>滚动一年领先窗口</small><strong>{{ cost.wins }} / {{ scenario.windows.length }}</strong></div>
          </div>
          <p>按 {{ scenario.economics.months }} 个完整月计算，C 相对 K 新增现金与时间折价合计 {{ money(cost.nominal) }} 元，按 K 表现折算到期末。个人实际开支和可承受亏损上限待定。仅 C 提高费用或推迟提前卖出时，净差也包含情景本身的影响。</p>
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
                <thead><tr><th>情景</th><th>C − K / 元</th><th>D − K / 元</th><th>C − D / 元</th></tr></thead>
                <tbody>
                  <tr v-for="t in tiers" :key="t" :class="{ 'highlight': t === tier }">
                    <td>{{ titles[t] }}</td><td>{{ signed(period.cases[t].economics.spread, 2) }}</td><td>{{ signed(period.cases[t].stats.D.profit - period.cases[t].stats.K.profit, 2) }}</td>
                    <td>{{ signed(period.cases[t].equal.D.actual, 2) }}</td>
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
      <footer>历史模拟 · 沿用前九阶段历史 · 独立前瞻样本为零 · 不用于实盘决策</footer>
    </template>
  </article>
</template>

<style scoped>
.capture-study { overflow-wrap: anywhere }
.capture-study .ls-row > select { margin: 0 }
.capture-study .ls-banner h2 { font-size: clamp(19px, 2.3vw, 23px) }
.capture-study button:disabled { opacity: .5; cursor: default }
.capture-study summary { font-weight: 600 }
.capture-study details[open] summary { margin-bottom: 10px }
.capture-study .ls-table :is(th,td):first-child { position: sticky; left: 0; background: var(--wash) }
.capture-study .ls-table td:first-child { background: white }
.capture-study .ls-table .highlight, .capture-study .ls-table .highlight td:first-child { background: #e6f5f1 }
.capture-study .ls-row > label { max-width: 100% }
.metrics, .steps { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px }
.steps { padding: 0; margin: 0; list-style: none }
.steps li { padding: 12px 15px; border-radius: 8px; background: var(--wash); border-left: 3px solid #93aec1 }
.steps li.current { background: #e6f5f1; border-color: var(--brand) }
.steps h3 { margin-top: 4px }
.ranking { display: grid; gap: 7px }
.rank { display: grid; grid-template-columns: minmax(190px, 26%) 1fr 118px; align-items: center; gap: 10px }
.rank button { text-align: left; color: var(--brand); font-size: 14px }
.rank > b:last-child { text-align: right }
.rank div { height: 18px; background: var(--wash); border-radius: 4px }
.rank i { display: block; height: 100%; border-radius: 4px; background: #9fbbc9 }
.rank .top { background: var(--brand) }
.days { display: grid; grid-template-columns: repeat(20, minmax(0, 1fr)); background: var(--wash); border-radius: 8px }
.days button { font-size: clamp(11px, 2vw, 14px); background: transparent; border: 0; padding: 4px 0 }
.days button:hover, .days button[aria-pressed=true] { background: #d9e5ee; font-weight: 700 }
.days i { display: block; height: 155px; position: relative; border-bottom: 1px solid var(--light) }
.days i::before { content: ''; position: absolute; left: 0; right: 0; top: 50%; border-top: 1px solid #8ba0ac }
.days em { position: absolute; bottom: 50%; left: 18%; right: 18%; background: var(--brand); border-radius: 3px 3px 0 0 }
.days em.loss { top: 50%; bottom: auto; background: #b95738; border-radius: 0 0 3px 3px }
.outcomes { gap: 12px }
.outcomes .ls-table { background: white }
@media(max-width:760px) {
  .metrics, .steps { grid-template-columns: 1fr; gap: 8px }
  .metrics > div { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; flex-wrap: wrap }
  .steps li { padding: 9px 12px }
  .capture-study nav.ls-switch { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)) }
  .capture-study nav.ls-switch button { grid-column: span 2; padding-inline: 3px }
  .rank { grid-template-columns: 1fr auto; gap: 4px 10px }
  .rank div { grid-row: 2; grid-column: 1 / -1; height: 8px }
  .rank button { padding: 3px 6px }
  .days { grid-template-columns: repeat(10, minmax(0, 1fr)); row-gap: 3px }
  .days i { height: 100px }
}
@media(max-width:600px) {
  .capture-study .ls-grid:not(.ls-two) { grid-template-columns: repeat(2, minmax(0, 1fr)) }
  .capture-study .ls-grid > div strong { font-size: clamp(14px, 4.2vw, 17px) }
  .capture-study .ls-table :is(th,td) { padding: 8px; font-size: 13px }
  .capture-study .ls-table :is(td,th):first-child { white-space: normal; min-width: 98px; max-width: 112px }
  .capture-study .ls-card > .ls-table::before { content: '左右滑动查看表格'; color: var(--muted); font-size: 12px }
  .outcomes :is(table,tbody,tr) { display: block }
  .outcomes .ls-table thead { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%) }
  .outcomes .ls-table tr { padding: 9px 12px; border-bottom: 1px solid var(--light) }
  .outcomes .ls-table td { display: flex; justify-content: space-between; border: 0; padding: 2px 0 }
  .outcomes .ls-table td[data-label]::before { content: attr(data-label); color: var(--muted) }
  .capture-study .outcomes .ls-table td:first-child { position: static; font-weight: 650; max-width: none }
}
@media(max-width:350px) {
  .capture-study .ls-grid:not(.ls-two) { grid-template-columns: 1fr }
}
</style>
