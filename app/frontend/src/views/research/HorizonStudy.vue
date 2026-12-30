<script setup lang="ts">
import { computed, onMounted, ref, shallowRef, watch } from 'vue'
import type { Band } from './industry'
import { money, pct, reasons, signed } from './leaders'
import LeadersChart from './LeadersChart.vue'
import { states } from './rotation'
import { books, labels, openHorizon, tiers, titles, type Reference, type Report, type Tier } from './horizon'
import './leaders.css'

const props = defineProps<{ embedded?: File }>()
const report = shallowRef<Report>()
const busy = ref(false), error = ref('')
const pages = ['持有周期', '事件复查', '资金复用', '账户比较', '开支与提款']
const page = ref(0), band = ref<Band>('recent'), all = ref(false)
const reference = ref<Reference>('K'), tier = ref<Tier>('standard'), expense = ref(0)
const fixed = ['F', 'T', 'Q', 'K'] as const
const term = ref<typeof fixed[number]>('K')
const focus = ref(''), step = ref(0), reveal = ref(false)
const period = computed(() => report.value?.bands[band.value])
const base = computed(() => period.value?.cases.standard)
const matched = computed(() => base.value?.equal[reference.value])
const scenario = computed(() => period.value?.cases[tier.value])
const cost = computed(() => scenario.value?.costs[expense.value])
const test = computed(() => all.value ? period.value?.all_test : period.value?.test)
const scope = computed(() => period.value?.events.filter(e => all.value || e.admission === 'admitted') ?? [])
const scale = computed(() => 50 / Math.max(0.0001, ...test.value?.curve.map(r => Math.abs(r.mean ?? 0)) ?? []))
const checks = computed(() => period.value?.robustness.filter(r => r.scope === (all.value ? 'all' : 'admitted')).map(r => {
  let label = r.value === 'yes' ? '出现过退潮' : '未见退潮'
  if (r.by === 'exclude_group') label = '剔除 ' + scope.value.find(e => e.group === r.value)?.name
  if (r.by === 'exclude_year') label = '剔除 ' + r.value + ' 年'
  return { ...r, label }
}))
const afterExit = computed(() => scope.value.filter(e => e.tail !== null))
const event = computed(() => scope.value.find(e => e.event === focus.value) ?? scope.value[0])
const at = computed(() => scope.value.findIndex(e => e === event.value))
const reviews = computed(() => event.value?.reviews.slice(0, step.value + 1) ?? [])
const confirmed = computed(() => reviews.value.find(r => r.trigger))
const contribution = computed(() => base.value?.attribution.find(a => a.event === event.value?.event))
const capacity = computed(() => base.value?.capacity)
const changes = computed(() => base.value?.attribution.filter(a => a.selected !== a.original || a.released !== null || a.reuse !== 0)
  .map(a => ({ ...a, source: period.value!.events.find(e => e.event === a.event)! })))
const tone = (n: number | null) => !n ? '' : n > 0 ? 'ls-positive' : 'ls-negative'
const interval = (a: number, b: number) => signed(a, 2) + ' 至 ' + signed(b, 2) + ' 元'
const range = (a: number | null, b: number | null) => a === null || b === null ? '有效重抽不足' : pct(a) + ' 至 ' + pct(b)
watch([band, all], () => { focus.value = '' }, { flush: 'sync' })
watch([band, all, event, page], () => { reveal.value = false; step.value = 0 })
watch(step, () => { reveal.value = false })
function inspect(key: string) {
  all.value = true
  page.value = 1
  focus.value = key
}
async function read(file?: File) {
  if (!file || busy.value) return
  busy.value = true
  report.value = undefined
  error.value = ''
  try {
    const next = await openHorizon(file)
    page.value = expense.value = step.value = 0
    all.value = reveal.value = false
    focus.value = ''
    band.value = 'recent'
    tier.value = 'standard'
    reference.value = term.value = 'K'
    report.value = next
  } catch {
    error.value = '文件核验失败。请选择本机生成、文件名含完整摘要的第九阶段原件。'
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
  <article class="leaders-study horizon-study">
    <header class="ls-row">
      <div>
        <span class="ls-kicker">第九阶段&emsp;/&emsp;A 股历史研究</span>
        <h1>主线趋势的持有周期、动态退出与资金机会成本</h1>
      </div>
      <label v-if="!embedded" class="ls-upload">本机读取报告
        <input type="file" accept=".gz" :disabled="busy" @change="choose">
      </label>
    </header>
    <p v-if="busy" role="status">正在本机核对文件摘要、退出信号和模拟账户…</p>
    <p v-else-if="error" role="alert" class="ls-alert">{{ error }}</p>
    <section v-else-if="!report" class="ls-card">
      <h2>从本机打开第九阶段研究文件</h2>
      <p>选择原始 <code>horizon-&lt;64 位摘要&gt;.json.gz</code> 文件。保留完整文件名，无需解压。数据仅在当前页面读取，不上传。刷新后需重新选择。</p>
      <ol class="steps">
        <li><small>01 · 持有周期</small><h3>原三席在哪五天贡献收益？</h3></li>
        <li><small>02 · 动态退出</small><h3>等连续退潮后再卖有用吗？</h3></li>
        <li class="current"><small>03 · 资金复用</small><h3>把名额留给新机会能多赚多少？</h3></li>
      </ol>
      <p>若已持有内嵌数据的本机 HTML 报告，请直接在浏览器中打开。报告含私人研究数据，请妥善保管。</p>
    </section>

    <template v-if="report && period && base && matched && scenario && cost && test && capacity">
      <section class="ls-banner">
        <div class="ls-row">
          <div class="ls-switch" aria-label="历史区间">
            <button :aria-pressed="band === 'recent'" @click="band = 'recent'">主样本</button>
            <button :aria-pressed="band === 'early'" @click="band = 'early'">早期反证</button>
          </div>
          <span>{{ period.from }} 至 {{ period.through }} · {{ period.sessions }} 个交易日</span>
        </div>
        <template v-if="page !== 1">
          <h2>{{ period.verdict.stop ? '停止本版盈利候选' : '证据不足' }} · {{ capacity.total > 0 ? '提前退出并复用在本段历史中领先' : '提前退出并复用未跑赢持有 20 日' }}</h2>
          <div class="metrics">
            <div><span>合计净差 · R − K</span><strong>{{ signed(capacity.total, 2) }} 元</strong></div>
            <div><span>提早退出 · D − K</span><strong>{{ signed(capacity.exit, 2) }} 元</strong></div>
            <div><span>复用名额 · R − D</span><strong>{{ signed(capacity.reuse, 2) }} 元</strong></div>
          </div>
          <p>第 1 日买原三席。连续两段退潮后卖出并复用名额的 R 净盈亏 {{ signed(base.stats.R.profit, 2) }} 元，原仓持有 20 日的 K 为 {{ signed(base.stats.K.profit, 2) }} 元。各账本金 30 万元，扣标准交易费用，不提款，新增个人开支按零计算。</p>
        </template>
        <h2 v-else>逐次查看收盘证据，再揭晓退出后的表现</h2>
      </section>
      <nav class="ls-switch" aria-label="研究主题">
        <button v-for="(name, i) in pages" :key="name" :aria-pressed="page === i" @click="page = i">{{ name }}</button>
      </nav>
      <div v-if="page < 2" class="ls-row">
        <div class="ls-switch" aria-label="研究范围">
          <button :aria-pressed="!all" @click="all = false">原分配</button>
          <button :aria-pressed="all" @click="all = true">全部机会</button>
        </div>
        <small>{{ scope.length }} 次机会{{ all ? ' · 含未获配机会，账户不变' : '' }}</small>
      </div>

      <template v-if="page === 0">
        <section class="ls-card">
          <div class="ls-row">
            <h2>每五日各涨跌多少？</h2>
            <b>共同完整样本 {{ test.curve[0].n }} / {{ scope.length }} 次</b>
          </div>
          <p>从行业确认后第 1 日开盘起，将前 20 个交易日分成四段。按确认前第 20 日至前第 5 日涨幅选定原三席。三席先等权，再按机会等权。</p>
          <div v-for="r in test.curve" :key="r.offset" class="segment">
            <span>第 {{ r.offset - 5 + 1 }} → {{ r.offset + 1 }} 日</span>
            <i aria-hidden="true">
              <em :class="{ loss: (r.mean ?? 0) < 0 }" :style="{ left: 50 + Math.min(0, (r.mean ?? 0) * scale) + '%', width: Math.abs(r.mean ?? 0) * scale + '%' }" />
            </i>
            <b :class="tone(r.mean)">{{ pct(r.mean) }}</b>
          </div>
          <div class="ls-table">
            <table aria-label="分段与累计涨幅">
              <thead><tr><th>持有日数</th><th>本段上涨</th><th>本段中位数</th><th>本段均值的 95% 区间</th><th>累计均值</th></tr></thead>
              <tbody><tr v-for="r in test.curve" :key="r.offset">
                <td>{{ r.offset }} 日</td><td>{{ r.wins }} / {{ r.n }}</td><td>{{ pct(r.median) }}</td>
                <td>{{ range(r.low, r.high) }}</td><td>{{ pct(r.cumulative) }}</td>
              </tr></tbody>
            </table>
          </div>
          <p>分段涨幅按复权开盘价独立计算，未扣费用。累计涨幅从原起点重算。区间按入场月以四个月为一块重抽 10,000 次。横线表示缺价、未到期或没有有效样本。</p>
        </section>
        <section class="ls-card">
          <div class="ls-row">
            <h2>持有天数改变，扣费后的账户如何变化？</h2>
            <div class="ls-switch" aria-label="固定持有期">
              <button v-for="b in fixed" :key="b" :aria-pressed="term === b" @click="term = b">{{ labels[b] }}</button>
            </div>
          </div>
          <div class="ls-grid" data-testid="fixed">
            <div><small>{{ term }} · 净盈亏</small><strong>{{ signed(base.stats[term].profit, 2) }} 元</strong></div>
            <div><small>相对持有 20 日</small><strong :class="tone(base.stats[term].profit - base.stats.K.profit)">{{ signed(base.stats[term].profit - base.stats.K.profit, 2) }} 元</strong></div>
            <div><small>最大回撤</small><strong>{{ pct(base.stats[term].drawdown) }}</strong></div>
            <div><small>平均仓位</small><strong>{{ pct(base.stats[term].mean_exposure) }}</strong></div>
          </div>
          <p>固定期限账户均按原分配使用名额、扣标准交易费用，退出受阻逐日重试。这里比较实际模拟成交，切换上方价格样本范围不会改动账户。主检验始终为 R 对 K。</p>
        </section>
        <section class="ls-card">
          <h2>看到退潮时卖出，能避开后续下跌吗？</h2>
          <p>第 5、10、15 日收盘分别检查过去五日的行业 ETF 和原三席之外的同业。ETF 下跌且有效同业严格过半下跌，记一次退潮。比较信号次日开盘至第 21 日开盘的剩余涨幅，负值表示卖出能避开下跌。</p>
          <div class="ls-grid ls-two">
            <div>
              <h3>首次退潮</h3><small>剩余涨幅均值</small><strong>{{ pct(test.first_mean) }}</strong>
              <span>避跌 {{ test.first_wins }} / {{ test.first_n }} 次</span>
            </div>
            <div>
              <h3>连续两段退潮</h3><small>剩余涨幅均值</small><strong>{{ pct(test.mean) }}</strong>
              <span>避跌 {{ test.wins }} 次 · 卖早 {{ afterExit.filter(e => e.tail! > 0).length }} 次 · 持平 {{ afterExit.filter(e => e.tail === 0).length }} 次</span>
            </div>
          </div>
          <div class="ls-after">
            <b>连续退潮后剩余涨幅中位数 {{ pct(test.median) }} · 均值的 95% 区间 {{ range(test.low, test.high) }}</b>
            <span>{{ test.triggered }} 次连续退潮，其中 {{ test.n }} 次可比较，覆盖 {{ test.months }} 个入场月。两种信号对应不同样本和剩余天数，价格涨幅无法替代模拟成交。</span>
            <span v-if="test.sparse" class="ls-alert">样本稀疏，有效机会少于 10 次或少于 4 个入场月。</span>
          </div>
          <details>
            <summary>按退潮分组及逐年、逐行业剔除</summary>
            <div class="ls-table">
              <table aria-label="分组和剔除检查">
                <thead><tr><th>条件</th><th>机会</th><th>连续退潮</th><th>避跌 / 有效</th><th>剩余均值</th><th>样本稀疏</th></tr></thead>
                <tbody><tr v-for="r in checks" :key="r.by + r.value">
                  <td>{{ r.label }}</td><td>{{ r.events }}</td><td>{{ r.triggered }}</td><td>{{ r.wins }} / {{ r.n }}</td>
                  <td>{{ pct(r.mean) }}</td><td>{{ r.sparse ? '是' : '否' }}</td>
                </tr></tbody>
              </table>
            </div>
          </details>
          <button class="ls-jump" @click="page = 1"><b>逐次复查</b>&emsp;还原第 5、10、15 日的退出判断 →</button>
        </section>
      </template>

      <section v-else-if="page === 1" class="ls-card">
        <div class="ls-row">
          <h2>每五日核对一次，连续两次退潮才触发</h2>
          <small>标准交易情景</small>
        </div>
        <template v-if="event && contribution">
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
          <p>{{ event.signal }} 确认 {{ event.name }}，第 1 日 {{ event.entry }}。原分配为「{{ reasons[event.admission] }}」，R {{ contribution.selected ? '获配' : '未获配' }}。获配表示计划买入，不保证成交。</p>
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
            <b v-if="confirmed">第 {{ confirmed.offset }} 日首次连续退潮。按规则从第 {{ confirmed.offset + 1 }} 日开盘尝试整组退出。</b>
            <b v-else-if="reviews.length">截至第 {{ reviews[step].offset }} 日，未触发连续退潮退出。</b>
            <b v-else>历史区间未覆盖首次复查日期。</b>
            <span>R 和 D 都只响应第一次连续退潮，受阻逐日重试。没有触发时，第 21 日开盘尝试退出。未获配只作价格观察。</span>
          </div>
          <button class="ls-jump" data-testid="reveal" :aria-expanded="reveal" @click="reveal = !reveal">
            <b>{{ reveal ? '收起后续结果' : '揭晓全部观察、后续表现和模拟成交' }}</b>
          </button>
          <div v-if="reveal" class="ls-after outcomes" data-testid="outcomes">
            <h3>完整观察记录</h3>
            <span>{{ event.reviews.map(r => '第 ' + r.offset + ' 日 ' + states[r.regime]).join(' → ') || '区间内无复查数据' }}</span>
            <div class="ls-table">
              <table aria-label="本次机会分段涨幅">
                <thead><tr><th>开盘区间</th><th>分段</th><th>自第 1 日起</th></tr></thead>
                <tbody><tr v-for="(v, j) in event.segments" :key="j">
                  <td>{{ event.dates[j] ?? '未到期' }} → {{ event.dates[j + 1] ?? '未到期' }}</td>
                  <td data-label="分段">{{ pct(v) }}</td><td data-label="自第 1 日起">{{ pct(event.cumulative[j]) }}</td>
                </tr></tbody>
              </table>
            </div>
            <h3>信号次日开盘至第 21 日开盘</h3>
            <span>首次退潮{{ event.first ? '在第 ' + event.first + ' 日' : '未触发' }} · 原三席剩余涨幅 {{ pct(event.first_tail) }}</span>
            <span>连续退潮{{ event.confirmed ? '在第 ' + event.confirmed + ' 日' : '未触发' }} · 原三席 {{ pct(event.tail) }} · 行业 ETF {{ pct(event.sector_tail) }}</span>
            <p>三席等权，价格未扣费用。横线表示未触发、缺价或越界。</p>
            <h3>R 的模拟成交与名额</h3>
            <span v-if="contribution.selected">买入 {{ contribution.buys }} 席，第 21 日前卖出 {{ contribution.exits }} 席。{{ contribution.released ? contribution.released + ' 起可复用名额。' : '未提前腾位。' }}</span>
            <span v-else>本次未获 R 分配。</span>
            <div class="ls-table">
              <table aria-label="本次模拟盈亏">
                <thead><tr><th>账户</th><th>是否获配</th><th>净盈亏 / 元</th></tr></thead>
                <tbody><tr v-for="b in books" :key="b">
                  <td>{{ b }} · {{ labels[b] }}</td>
                  <td data-label="是否获配">{{ (b === 'R' ? contribution.selected : b === 'X' ? contribution.ten_selected : contribution.original) ? '是' : '否' }}</td>
                  <td data-label="净盈亏 / 元">{{ signed(contribution[b], 2) }}</td>
                </tr></tbody>
              </table>
            </div>
            <p>未获配或没有成交时，对账户盈亏贡献为零。期末未卖出持仓按账面计入。</p>
          </div>
        </template>
        <p v-else>当前范围没有符合条件的事件。</p>
      </section>

      <template v-else-if="page === 2">
        <section class="ls-card">
          <div class="ls-row"><h2>腾出的名额有用吗？</h2><b :class="tone(capacity.reuse)">R − D&emsp;{{ signed(capacity.reuse, 2) }} 元</b></div>
          <p>两账都在连续退潮时提前卖出。D 仍等原名额到期，现金可影响其他原定订单。R 在整组实际卖完后，从下一交易日起允许新信号参与分配。未买成、尚未清仓或当天刚卖完均不能提前复用。</p>
          <div class="ls-grid">
            <div><small>R 提前腾位</small><strong>{{ capacity.freed }} 次</strong></div>
            <div><small>新增获配</small><strong>{{ capacity.added }} 次</strong></div>
            <div><small>其中有成交</small><strong>{{ capacity.filled }} 次</strong></div>
            <div><small>挤掉原机会</small><strong>{{ capacity.lost }} 次</strong></div>
          </div>
          <h3>复用净差分解 · 标准费用</h3>
          <ol class="steps" data-testid="reuse">
            <li><small>新获配的 R 净盈亏</small><h3>{{ signed(capacity.new_net, 2) }} 元</h3></li>
            <li><small>减去被挤出的 D 净盈亏</small><h3>{{ signed(capacity.displaced, 2) }} 元</h3></li>
            <li><small>共同获配的 R − D</small><h3>{{ signed(capacity.common, 2) }} 元</h3></li>
          </ol>
          <p>以上三项带符号相加。新增获配会改变后续预算和名额，未必带来成交。固定持有 10 日时，允许复用与保留名额的差额 X − T 为 {{ signed(capacity.ten, 2) }} 元。</p>
        </section>
        <section class="ls-card">
          <h2>逐次核对名额变化</h2>
          <p>列出 R 提前腾位、获配变化或与 D 净盈亏不同的机会。点击行业回到当次收盘信息。</p>
          <div v-if="changes?.length" class="ls-table">
            <table aria-label="名额变化和净差">
              <thead><tr><th>确认日 · 行业</th><th>与 D 比较</th><th>R 买入</th><th>提前腾位日</th><th>R / 元</th><th>D / 元</th><th>R − D / 元</th></tr></thead>
              <tbody><tr v-for="row in changes" :key="row.event">
                <td><button @click="inspect(row.event)">{{ row.source.signal }} {{ row.source.name }}</button></td>
                <td>{{ !row.original ? '新获配' : !row.selected ? '挤出' : '共同获配' }}</td>
                <td>{{ row.buys }} 席</td><td>{{ row.released ?? '—' }}</td>
                <td>{{ signed(row.R, 2) }}</td><td>{{ signed(row.D, 2) }}</td>
                <td :class="tone(row.reuse)">{{ signed(row.reuse, 2) }}</td>
              </tr></tbody>
            </table>
          </div>
          <p v-else>没有提前腾位、获配变化或共同机会净差。</p>
        </section>
      </template>

      <template v-else-if="page === 3">
        <section class="ls-card">
          <div class="ls-row">
            <h2>R 扣费后的表现如何？</h2>
            <label>对照账户<select v-model="reference" aria-label="对照账户">
              <option v-for="b in books.filter(b => b !== 'R')" :key="b" :value="b">R − {{ b }} · {{ labels[b] }}</option>
            </select></label>
          </div>
          <LeadersChart :active="base.daily.R" :reference="base.daily[reference]" :left="labels.R" :right="labels[reference]" :pair="'R − ' + reference" />
          <div class="ls-grid">
            <div><small>实际净差</small><strong>{{ signed(matched.actual, 2) }} 元</strong></div>
            <div><small>同额净差</small><strong>{{ signed(matched.matched, 2) }} 元</strong></div>
            <div><small>未匹配差额</small><strong>{{ signed(matched.unmatched, 2) }} 元</strong></div>
            <div><small>共同本金占较大累计投入</small><strong>{{ pct(matched.overlap) }}</strong></div>
          </div>
          <div class="ls-after" data-testid="fee-bridge">
            <b v-if="matched.overlap">同额费用前收益差 {{ signed(matched.matched + matched.fees - matched.A_fees, 2) }} 元 · 费用差贡献 {{ signed(matched.A_fees - matched.fees, 2) }} 元</b>
            <b v-else>没有共同本金，无法比较费用前收益。</b>
            <span>交易费用合计，R 为 {{ money(matched.fees, 2) }} 元，{{ reference }} 为 {{ money(matched.A_fees, 2) }} 元。</span>
            <span>隔夜和日内分别用两账较小本金缩放收益，保留两边全部交易费用。共同本金占比以两账中较大的累计分段本金为分母。</span>
          </div>
        </section>
        <section class="ls-card">
          <h2>八本独立账户 · 标准费用</h2>
          <p>第 1 日尝试买入。每组最多占六分之一，最多三组，总预算半仓。持有 N 日指第 N + 1 日开盘首次尝试卖出。S、D、R 无触发时持有 20 日。卖出受阻逐日重试。仅 R 和 X 允许提前复用名额。</p>
          <div class="ls-table">
            <table aria-label="八账户标准费用比较">
              <thead><tr><th>账户</th><th>净盈亏 / 元</th><th>交易费 / 元</th><th>最大回撤</th><th>平均仓位</th><th>买入笔数</th><th>买入受阻</th><th>卖出受阻</th></tr></thead>
              <tbody>
                <tr v-for="b in books" :key="b" :class="{ highlight: b === 'R' || b === reference }">
                  <td>{{ b }} · {{ labels[b] }}</td>
                  <td :class="tone(base.stats[b].profit)">{{ signed(base.stats[b].profit, 2) }}</td>
                  <td>{{ money(base.stats[b].costs, 2) }}</td><td>{{ pct(base.stats[b].drawdown) }}</td>
                  <td>{{ pct(base.stats[b].mean_exposure) }}</td><td>{{ base.stats[b].buys }}</td><td>{{ base.stats[b].blocked }}</td><td>{{ base.stats[b].retries }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="ls-after">
            <b>随机重排 {{ period.random.paths }} 次，净盈亏中位数 {{ signed(period.random.median, 2) }} 元</b>
            <span>将完整机会的 10、15、20 日计划持有期打乱，每次重跑含复用的账户。出现 {{ period.random.unique }} 种安排。{{ period.random.at_least }} 次重跑的净盈亏达到或超过 R。组合可能重叠，次数无法估计未来盈利概率。</span>
          </div>
        </section>
      </template>

      <template v-else>
        <section class="ls-card">
          <h2>扣除新增个人开支后，提前退出并复用还有优势吗？</h2>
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
            <div><small>开支前 · R − K</small><strong>{{ signed(scenario.economics.spread, 2) }} 元</strong></div>
            <div><small>新增开支终值</small><strong>{{ money(cost.future, 2) }} 元</strong></div>
            <div><small>扣开支后 · R − K</small><strong :class="tone(cost.edge)">{{ signed(cost.edge, 2) }} 元</strong></div>
            <div><small>滚动一年领先窗口</small><strong>{{ cost.wins }} / {{ scenario.windows.length }}</strong></div>
          </div>
          <p>按 {{ scenario.economics.months }} 个完整月计算，R 相对 K 新增现金与时间折价合计 {{ money(cost.nominal) }} 元，按 K 表现折算到期末。个人实际开支和可承受亏损上限待定。仅 R 提高费用或推迟提前卖出时，净差也包含情景本身的影响。</p>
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
                <thead><tr><th>情景</th><th>R − K / 元</th><th>D − K / 元</th><th>R − D / 元</th></tr></thead>
                <tbody>
                  <tr v-for="t in tiers" :key="t" :class="{ 'highlight': t === tier }">
                    <td>{{ titles[t] }}</td><td>{{ signed(period.cases[t].economics.spread, 2) }}</td><td>{{ signed(period.cases[t].capacity.exit, 2) }}</td>
                    <td>{{ signed(period.cases[t].capacity.reuse, 2) }}</td>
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
            <div v-for="b in ['R', 'K', 'D', 'X'] as const" :key="b">
              <h3>{{ b }} · {{ labels[b] }}</h3>
              <small>全年提款缺口中位数</small>
              <strong>{{ money(scenario.payouts[b].median_gap, 2) }} 元</strong>
              <span>足额 {{ scenario.payouts[b].full }} / {{ scenario.windows.length }} 次，其中保住本金 {{ scenario.payouts[b].preserve }} 次</span>
            </div>
          </div>
        </section>
      </template>
      <footer>历史模拟 · 沿用前八阶段历史 · 独立前瞻样本为零 · 不用于实盘决策</footer>
    </template>
  </article>
</template>

<style scoped>
.horizon-study { overflow-wrap: anywhere }
.horizon-study .ls-row > select { margin: 0 }
.horizon-study .ls-banner h2 { font-size: clamp(19px, 2.3vw, 23px) }
.horizon-study button:disabled { opacity: .5; cursor: default }
.horizon-study summary { font-weight: 600 }
.horizon-study details[open] summary { margin-bottom: 10px }
.horizon-study .ls-table :is(th,td):first-child { position: sticky; left: 0; background: var(--wash) }
.horizon-study .ls-table td:first-child { background: white }
.horizon-study .ls-table .highlight, .horizon-study .ls-table .highlight td:first-child { background: #e6f5f1 }
.horizon-study .ls-row > label { max-width: 100% }
.metrics, .steps { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px }
.steps { padding: 0; margin: 0; list-style: none }
.steps li { padding: 12px 15px; border-radius: 8px; background: var(--wash); border-left: 3px solid #93aec1 }
.steps li.current { background: #e6f5f1; border-color: var(--brand) }
.steps h3 { margin-top: 4px }
.segment { display: grid; grid-template-columns: 7rem 1fr 6rem; align-items: center; gap: 12px }
.segment b { text-align: right }
.segment i { position: relative; display: block; background: var(--wash); height: 20px; border-radius: 5px }
.segment i::after { content: ''; position: absolute; left: 50%; top: -2px; bottom: -2px; border-left: 1px solid #8ba0ac }
.segment em { position: absolute; top: 0; bottom: 0; background: var(--brand); border-radius: 3px }
.segment .loss { background: #b95738 }
.outcomes { gap: 12px }
.outcomes .ls-table { background: white }
@media(max-width:760px) {
  .metrics, .steps { grid-template-columns: 1fr; gap: 8px }
  .metrics > div { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; flex-wrap: wrap }
  .steps li { padding: 9px 12px }
  .horizon-study nav.ls-switch { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)) }
  .horizon-study nav.ls-switch button { grid-column: span 2; padding-inline: 3px }
  .horizon-study nav.ls-switch button:nth-child(n+4) { grid-column: span 3 }
  .horizon-study [aria-label="固定持有期"] { width: 100%; display: grid; grid-template-columns: 1fr 1fr }
  .segment { grid-template-columns: 82px 1fr 64px; gap: 7px; font-size: 14px }
}
@media(max-width:600px) {
  .horizon-study .ls-table :is(th,td) { padding: 8px; font-size: 13px }
  .horizon-study .ls-table :is(td,th):first-child { white-space: normal; min-width: 78px; max-width: 110px }
  .horizon-study .ls-card > .ls-table::before { content: '左右滑动查看表格'; color: var(--muted); font-size: 12px }
  .outcomes :is(table,tbody,tr) { display: block }
  .outcomes .ls-table thead { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%) }
  .outcomes .ls-table tr { padding: 9px 12px; border-bottom: 1px solid var(--light) }
  .outcomes .ls-table td { display: flex; justify-content: space-between; border: 0; padding: 2px 0 }
  .outcomes .ls-table td[data-label]::before { content: attr(data-label); color: var(--muted) }
  .horizon-study .outcomes .ls-table td:first-child { position: static; font-weight: 650; max-width: none }
}
</style>
