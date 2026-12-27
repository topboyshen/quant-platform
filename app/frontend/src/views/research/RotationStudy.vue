<script setup lang="ts">
import { computed, onMounted, ref, shallowRef, watch } from 'vue'
import type { Band } from './industry'
import { money, pct, pp, reasons, signed } from './leaders'
import LeadersChart from './LeadersChart.vue'

import {
  books,
  labels,
  controls,
  openRotation,
  regimes,
  states,
  tiers,
  titles,
  type Book,
  type Report,
  type Scope,
  type Tier,
  type State,
} from './rotation'
import './leaders.css'
const props = defineProps<{ embedded?: File }>()
const report = shallowRef<Report>()
const busy = ref(false),
  error = ref('')
const pages = ['识别结果', '复查记录', '账户比较', '等额核算', '开支与提款', '证据边界']
const page = ref(0),
  band = ref<Band>('recent'),
  tier = ref<Tier>('standard'),
  scope = ref<Scope>('admitted')
const selected = ref<Exclude<Book, 'A'>>('R'),
  focus = ref(''),
  group = ref(''),
  regime = ref<'' | State>(''),
  reveal = ref(false),
  expense = ref(0)
const pull = ref<'yes' | 'no' | 'all'>('yes'),
  filter = ref<'all' | 'lag' | 'warn'>('all'),
  flag = ref(true)
const period = computed(() => report.value?.bands[band.value])
const base = computed(() => period.value?.cases.standard)
const book = computed(() => period.value?.cases[tier.value])
const test = computed(() => period.value?.tests[scope.value])
const current = computed(() => book.value?.costs[expense.value])
const ratios = computed(() =>
  book.value?.costs.filter((x) => x.monthly === current.value?.monthly && x.upfront === current.value?.upfront)
)
const rows = computed(() =>
  regimes.flatMap(
    (s) =>
      period.value?.diagnostics.filter(
        (x) =>
          x.scope === scope.value &&
          x.pullback === (pull.value === 'all' ? 'all' : pull.value === 'yes') &&
          x.regime === s &&
          x.condition === filter.value &&
          (filter.value === 'all' || x.flag === flag.value) &&
          x.seats > 0
      ) ?? []
  )
)
const width = computed(() => Math.max(0.01, ...rows.value.map((x) => Math.abs(x.relative ?? 0))))
const eventStates = computed(() => new Map(period.value?.forecasts.map((f) => [f.event, f.regime])))
const filtered = computed(
  () =>
    period.value?.events.filter(
      (e) =>
        (!group.value || e.group === group.value) &&
        (scope.value === 'all' || e.admission === 'admitted') &&
        (!regime.value || eventStates.value.get(e.event) === regime.value)
    ) ?? []
)
const event = computed(() => filtered.value.find((x) => x.event === focus.value) ?? filtered.value[0])
const at = computed(() => filtered.value.findIndex((x) => x === event.value))
const evidence = computed(
  () =>
    period.value?.forecasts
      .filter((f) => f.event === event.value?.event)
      .map((f) => ({
        f,
        o: period.value!.outcomes.find((x) => x.forecast === f.seal)!,
        r: base.value!.seats.find((x) => x.event === f.event && x.code === f.code && x.book === 'R'),
      })) ?? []
)
const first = computed(() => evidence.value[0]?.f)
const effects = computed(
  () =>
    base.value?.attribution
      .filter((x) => x.book === 'R' && x.dimension === 'event')
      .sort((a, b) => a.edge - b.edge) ?? []
)
const results = computed(() =>
  effects.value.length <= 6 ? effects.value : [...effects.value.slice(0, 3), ...effects.value.slice(-3).reverse()]
)
const tone = (x?: number | null) => (!x ? '' : x < 0 ? 'ls-negative' : 'ls-positive')
const yes = (x: boolean | null) => (x === null ? '未知' : x ? '是' : '否')
const title = (key: string) => {
  const e = period.value!.events.find((x) => x.event === key)!
  return e.signal + ' · ' + report.value!.groups[e.group][1]
}
const between = (a: number | null, b: number | null, rate = false) =>
  a === null || b === null
    ? '无法估计'
    : rate
      ? signed(a * 100, 2) + ' 至 ' + pp(b)
      : signed(a) + ' 至 ' + signed(b)
function reset() {
  group.value = focus.value = regime.value = ''
  reveal.value = false
}
function inspect(key: string) {
  reset()
  scope.value = 'admitted'
  focus.value = key
  page.value = 1
}
watch(band, reset)
watch([page, event, scope], () => {
  reveal.value = false
})
async function read(file?: File) {
  if (!file || busy.value) return
  report.value = undefined
  busy.value = true
  error.value = ''
  try {
    const r = await openRotation(file)
    band.value = 'recent'
    tier.value = 'standard'
    reset()
    pull.value = 'yes'
    filter.value = 'all'
    flag.value = true
    scope.value = 'admitted'
    group.value = focus.value = ''
    selected.value = 'R'
    page.value = expense.value = 0
    report.value = r
  } catch {
    error.value = '文件核验失败。请使用本机生成、文件名含完整摘要的第五阶段原件。'
  } finally {
    busy.value = false
  }
}
function choose(e: globalThis.Event) {
  const input = e.target as HTMLInputElement
  void read(input.files?.[0])
  input.value = ''
}
onMounted(() => {
  void read(props.embedded)
})
</script>

<template>
  <article class="leaders-study rt-study">
    <header class="ls-row">
      <div>
        <span class="ls-kicker">第五阶段&emsp;/&emsp;A 股历史研究</span>
        <h1>强势股回调时，主线还在延续吗？</h1>
      </div>
      <label v-if="!embedded" class="ls-upload"
        >本机读取报告
        <input type="file" accept=".gz" :disabled="busy" @change="choose" />
      </label>
    </header>
    <p v-if="busy" role="status">正在本机核对行业广度、回调判断和资金流水…</p>
    <p v-else-if="error" role="alert" class="ls-alert">{{ error }}</p>
    <p v-else-if="!report" class="ls-card">
      选择 rotation-&lt;摘要&gt;.json.gz。按原三席查看第五日的行业状态、随后 15
      日的表现和八个历史账户。文件仅在此页读取。
    </p>
    <template v-if="report && period && base && book && test && current">
      <section class="ls-banner">
        <div class="ls-row">
          <div class="ls-switch" aria-label="历史区间">
            <button :aria-pressed="band === 'recent'" @click="band = 'recent'">主样本</button>
            <button :aria-pressed="band === 'early'" @click="band = 'early'">早期反证</button>
          </div>
          <span
            >{{ period.from }} 至 {{ period.through }} · {{ period.admitted }} 次分配 /
            {{ period.onsets }} 次新确认</span
          >
        </div>
        <h2>
          {{ period.verdict.stop ? '停止本版盈利候选' : '证据不足' }} ·
          {{ base.economics.spread > 0 ? '提前退出有账面增量' : '提前退出未增收' }}
        </h2>
        <div class="rt-headline">
          <div>
            <span>提前退出相对原账</span><strong>{{ signed(base.economics.spread, 2) }} 元</strong>
          </div>
          <div>
            <span>拉齐隔夜和日内本金后</span><strong>{{ signed(base.equal.R.matched, 2) }} 元</strong>
          </div>
          <div>
            <span>回调股的同行超额差 · 延续减退潮</span><strong>{{ pp(period.tests.admitted.gap) }}</strong>
          </div>
        </div>
        <p>
          固定按标准费用及原分配计算。本金 30 万元，未提款。R 只在行业退潮且个股回调时尝试早退，A
          按原计划持有。金额已计模拟成交费用，个人额外开支暂按零。
        </p>
      </section>
      <nav aria-label="研究主题" class="ls-switch">
        <button v-for="(name, i) in pages" :key="name" :aria-pressed="i === page" @click="page = i">
          {{ name }}
        </button>
      </nav>
      <div class="ls-row" v-if="page <= 1">
        <div class="ls-switch" aria-label="研究范围">
          <button :aria-pressed="scope === 'admitted'" @click="scope = 'admitted'">原分配</button>
          <button :aria-pressed="scope === 'all'" @click="scope = 'all'">全部机会</button>
        </div>
        <small
          >{{ scope === 'admitted' ? '原分配含未买成的席位' : '含未获分配的信号，顶部主指标不变' }} ·
          按机会等权</small
        >
      </div>
      <label v-if="page >= 2 && page <= 4"
        >下方账本情景<select v-model="tier" aria-label="账本情景">
          <option v-for="t in tiers" :key="t" :value="t">{{ titles[t] }}</option>
        </select></label
      >
      <template v-if="page === 0">
        <section class="ls-card">
          <div class="ls-row">
            <h2>
              延续中回调，随后能否跑赢同行？<small>
                · {{ scope === 'all' ? '全部机会，含未分配' : '原分配' }}</small
              >
            </h2>
            <b :class="tone(test.gap)">{{ pp(test.gap) }}</b>
          </div>
          <p>
            从主线确认到第五日收盘，行业 ETF
            与剔除原三席后的过半同行同涨，记为延续。同跌记为退潮。个股同期下跌记为回调。同行至少 5 只且覆盖 80%
            才作判断。资料齐全但方向不一致，记为分歧。
          </p>
          <div class="ls-grid ls-two">
            <div v-for="s in ['continue', 'fade'] as const" :key="s">
              <h3>{{ states[s] }}时回调</h3>
              <strong :class="tone(test.cells[s].relative)">{{ pp(test.cells[s].relative) }}</strong>
              <small
                >后续同行超额 · {{ test.cells[s].observed }} 次有效机会，{{
                  test.cells[s].valid
                }}
                个有效席位</small
              >
              <span
                >个股 {{ pct(test.cells[s].change) }} · 同行 {{ pct(test.cells[s].peer_return) }} · 收复原价
                {{ pct(test.cells[s].recovered) }}</span
              >
            </div>
          </div>
          <p>
            上方差值按本页范围内的回调机会计算，后续从第 6 日开盘算至第 21 日开盘。四个月连续块 95% 区间为
            {{ between(test.low, test.high, true) }}，{{ test.defined.toLocaleString() }} / 10,000 次有定义。<b
              v-if="test.sparse"
              >至少一组不足 10 次机会或 4 个月，样本稀疏。</b
            >
          </p>
        </section>
        <section class="ls-card">
          <div class="ls-row">
            <h2>拆开市场、同行和个股</h2>
            <small>筛选仅改变下方明细</small>
          </div>
          <div class="rt-filter">
            <label
              >个股<select v-model="pull" aria-label="个股状态">
                <option value="yes">回调</option>
                <option value="no">未回调</option>
                <option value="all">全部席位</option>
              </select></label
            >
            <label
              >交叉检查<select v-model="filter" aria-label="交叉检查">
                <option value="all">不限制</option>
                <option value="lag">行业弱于市场</option>
                <option value="warn">原衰竭预警</option>
              </select></label
            >
            <label v-if="filter !== 'all'"
              >条件<select v-model="flag" aria-label="条件是否满足">
                <option :value="true">满足</option>
                <option :value="false">不满足</option>
              </select></label
            >
          </div>
          <template v-if="rows.length">
            <div v-for="r in rows" :key="r.regime" class="rt-bar">
              <span
                >{{ states[r.regime] }} <small>· {{ r.observed }} 次</small></span
              >
              <div>
                <i
                  :class="tone(r.relative)"
                  :style="{
                    left: 50 + (Math.min(0, r.relative ?? 0) * 50) / width + '%',
                    width: (Math.abs(r.relative ?? 0) * 50) / width + '%',
                  }"
                ></i>
              </div>
              <b :class="tone(r.relative)">{{ r.relative === null ? '—' : signed(100 * r.relative, 2) }}</b>
            </div>
            <small
              >横条为个股与同行的涨幅差，单位为百分点，中央为零。下表展示事件内先等权、再按机会等权的均值。</small
            >
            <div class="ls-table">
              <table>
                <thead>
                  <tr>
                    <th>行业状态</th>
                    <th>席位</th>
                    <th>市场</th>
                    <th>行业 ETF</th>
                    <th>同行</th>
                    <th>个股</th>
                    <th>跑赢同行</th>
                    <th>前三</th>
                    <th>末三</th>
                    <th>曾跌 ≥10%</th>
                    <th>曾收复</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="r in rows" :key="r.regime">
                    <td>{{ states[r.regime] }}</td>
                    <td>{{ r.valid }} / {{ r.seats }}</td>
                    <td
                      v-for="k in [
                        'market_return',
                        'sector_return',
                        'peer_return',
                        'change',
                        'ahead',
                        'top',
                        'bottom',
                        'severe',
                        'reached',
                      ] as const"
                      :key="k"
                    >
                      {{ pct(r[k]) }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </template>
          <p v-else>该组合没有可用记录。</p>
          <p>
            市场为沪深 300 ETF。同行剔除三席，原合格池排名含三席。行业 ETF 可能仍持有这些股票。曾收复指第 6 至 20
            日有收盘回到确认日价格。分母随有效资料变化，缺失显示为横线。
          </p>
        </section>
      </template>
      <template v-else-if="page === 1">
        <section class="ls-card">
          <h2>逐次回到第五日收盘</h2>
          <div class="rt-filter">
            <label
              >行业<select v-model="group" aria-label="行业">
                <option value="">全部行业</option>
                <option v-for="(g, k) in report.groups" :key="k" :value="k">{{ g[1] }}</option>
              </select></label
            >
            <label
              >状态<select v-model="regime" aria-label="行业状态">
                <option value="">全部状态</option>
                <option v-for="s in regimes" :key="s" :value="s">{{ states[s] }}</option>
              </select></label
            >
            <label v-if="event"
              >确认日<select
                :value="event.event"
                aria-label="确认事件"
                @change="focus = ($event.target as HTMLSelectElement).value"
              >
                <option v-for="e in filtered" :key="e.event" :value="e.event">
                  {{ title(e.event) }} · {{ reasons[e.admission] }}
                </option>
              </select></label
            >
          </div>
          <template v-if="event">
            <div class="ls-row">
              <button :disabled="at <= 0" @click="focus = filtered[at - 1].event">上一次</button
              ><b>{{ at + 1 }} / {{ filtered.length }}</b
              ><button :disabled="at + 1 >= filtered.length" @click="focus = filtered[at + 1].event">
                下一次
              </button>
            </div>
            <p>
              {{ title(event.event) }} · {{ reasons[event.admission] }} · 合格池 {{ event.eligible }} 只，含三席 ·
              计划入场 {{ event.entry }}
            </p>
            <template v-if="first">
              <div class="ls-grid">
                <div>
                  <small>{{ first.asof }} 收盘</small><strong>{{ states[first.regime] }}</strong>
                </div>
                <div>
                  <small>行业 ETF · {{ first.etf }}</small
                  ><strong>{{ pct(first.sector) }}</strong>
                </div>
                <div>
                  <small>剔除三席后的同行</small><strong>{{ first.up }} 涨 · {{ first.down }} 跌</strong
                  ><small
                    >{{ first.flat }} 平 · 有效 {{ first.valid }} / {{ first.eligible }}，最低
                    {{ first.needed }}</small
                  >
                </div>
                <div>
                  <small>沪深 300 ETF</small><strong>{{ pct(first.market) }}</strong
                  ><small>行业跑输市场 · {{ yes(first.lag) }}</small>
                </div>
              </div>
              <div class="ls-table">
                <table>
                  <thead>
                    <tr>
                      <th>原三席</th>
                      <th>五日涨跌</th>
                      <th>回调</th>
                      <th>原预警</th>
                      <th>R 计划</th>
                      <th>G 计划</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="{ f } in evidence" :key="f.code">
                      <td>{{ f.name }} · {{ f.code }}</td>
                      <td>{{ pct(f.ret5) }}</td>
                      <td>{{ yes(f.pullback) }}</td>
                      <td>{{ yes(f.warn) }}</td>
                      <td>{{ f.orders.includes('R') ? '尝试退出' : '维持原计划' }}</td>
                      <td>{{ f.orders.includes('G') ? '尝试退出' : '维持原计划' }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <p>只在原持仓上尝试卖出。未获分配的事件只计入识别研究，仍列出假设计划。</p>
              <button :aria-expanded="reveal" @click="reveal = !reveal">
                {{ reveal ? '隐藏后续结果' : '查看后续 15 日与实际模拟成交' }}
              </button>
              <template v-if="reveal">
                <div class="ls-after" data-testid="outcomes">
                  <h3>{{ evidence[0].o.start ?? '未到' }} 至 {{ evidence[0].o.end ?? '未到期' }} · 开盘到开盘</h3>
                  <p>
                    同期同行 {{ pct(evidence[0].o.peer_return) }} · 行业 ETF
                    {{ pct(evidence[0].o.sector_return) }} · 市场 {{ pct(evidence[0].o.market_return) }}
                  </p>
                  <div class="ls-table">
                    <table>
                      <thead>
                        <tr>
                          <th>股票</th>
                          <th>后续涨跌</th>
                          <th>相对同行</th>
                          <th>名次</th>
                          <th>期末收复</th>
                          <th>最低收盘涨跌</th>
                          <th>R 卖出日</th>
                          <th>R 相对 A 净差</th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr v-for="{ f, o, r } in evidence" :key="f.code">
                          <td>{{ f.name }}</td>
                          <td>{{ pct(o.change) }}</td>
                          <td>{{ pp(o.relative) }}</td>
                          <td>{{ o.rank ?? '—' }}</td>
                          <td>{{ yes(o.recovered) }}</td>
                          <td>{{ pct(o.worst) }}</td>
                          <td>
                            {{
                              r
                                ? (r.active_exit ?? (r.active_reason === 'filled' ? '未平仓' : '未买入'))
                                : '未分配'
                            }}
                          </td>
                          <td>{{ r ? signed(r.edge, 2) + ' 元' : '—' }}</td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                  <p>净差按标准费用，包含后续预算与整手取整影响。期末收复按第 21 日开盘对确认日收盘。</p>
                </div>
              </template>
            </template>
            <p v-else>资料不足或尚未到达复查日。</p>
          </template>
          <p v-else>当前筛选没有记录。</p>
        </section>
      </template>
      <template v-else-if="page === 2">
        <section class="ls-card">
          <h2>同一批机会，不同退出办法</h2>
          <div class="ls-table">
            <table>
              <thead>
                <tr>
                  <th>账户</th>
                  <th>净盈亏 / 元</th>
                  <th>相对 A / 元</th>
                  <th>最大回撤</th>
                  <th>峰谷损失 / 元</th>
                  <th>平均仓位</th>
                  <th>费用 / 元</th>
                  <th>未买成 · 卖出重试</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="b in books" :key="b" :class="{ 'rt-selected': b === 'R' }">
                  <td>{{ b }} · {{ labels[b] }}</td>
                  <td>{{ signed(book.stats[b].profit, 2) }}</td>
                  <td :class="tone(book.stats[b].profit - book.stats.A.profit)">
                    {{ b === 'A' ? '—' : signed(book.stats[b].profit - book.stats.A.profit, 2) }}
                  </td>
                  <td>{{ pct(book.stats[b].drawdown) }}</td>
                  <td>{{ money(book.stats[b].drop, 2) }}</td>
                  <td>{{ pct(book.stats[b].mean_exposure) }}</td>
                  <td>{{ money(book.stats[b].costs, 2) }}</td>
                  <td>{{ book.stats[b].blocked }} · {{ book.stats[b].retries }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p>
            峰谷损失取各自最大回撤率对应的本金变化。R 的区间为 {{ book.stats.R.peak }} 至
            {{ book.stats.R.trough }}，A 为 {{ book.stats.A.peak }} 至
            {{ book.stats.A.trough }}。辅助账不参与改选主规则。
          </p>
          <div class="ls-row">
            <label
              >对比曲线<select v-model="selected" aria-label="对比曲线">
                <option v-for="k in books.filter((x) => x !== 'A')" :key="k" :value="k">
                  {{ k }} · {{ labels[k] }}
                </option>
              </select></label
            ><small>逐日曲线始终使用标准费用</small>
          </div>
          <LeadersChart
            :active="base.daily[selected]"
            :reference="base.daily.A"
            :left="labels[selected]"
            :right="labels.A"
            :pair="selected + ' − A'"
          />
        </section>
        <section class="ls-card">
          <h2>早退对原三席的影响</h2>
          <div class="ls-grid">
            <div>
              <small>实际早退 / 计划</small><strong>{{ book.split.R.sold }} / {{ book.split.R.planned }}</strong
              ><small>{{ book.split.R.no_entry }} 席未买成</small>
            </div>
            <div>
              <small>{{ book.split.R.saved }} 席少亏或多赚</small
              ><strong class="ls-positive">{{ signed(book.split.R.avoided, 2) }}</strong>
            </div>
            <div>
              <small>{{ book.split.R.missed }} 席少赚或多亏</small
              ><strong class="ls-negative">{{ signed(-book.split.R.forgone, 2) }}</strong>
            </div>
            <div>
              <small>其他席位净差</small><strong>{{ signed(book.split.R.other, 2) }}</strong>
            </div>
          </div>
          <p>
            后三项相加得到 R 相对 A 的净差。金额按实际成交计算，其中
            {{ book.split.R.resized }} 个早退席位的入场金额不同。下方列标准费用下净差两端的机会，点击查看当时判断。
          </p>
          <div class="ls-grid ls-two">
            <button v-for="r in results" :key="r.key" class="ls-row" @click="inspect(r.key)">
              <span>{{ title(r.key) }}</span
              ><b :class="tone(r.edge)">{{ signed(r.edge, 2) }} 元</b>
            </button>
          </div>
        </section>
      </template>
      <template v-else-if="page === 3">
        <section class="ls-card">
          <h2>少持有和选对退出对象，各解释多少？</h2>
          <div class="ls-grid">
            <div>
              <small>实际净差 / 元</small><strong>{{ signed(book.equal.R.actual, 2) }}</strong>
            </div>
            <div>
              <small>同额净差 / 元</small
              ><strong :class="tone(book.equal.R.matched)">{{ signed(book.equal.R.matched, 2) }}</strong>
            </div>
            <div>
              <small>未匹配金额的影响 / 元</small><strong>{{ signed(book.equal.R.unmatched, 2) }}</strong>
            </div>
            <div>
              <small>累计等额敏感性 / 元</small
              ><strong>{{ book.equal.R.normalized === null ? '—' : signed(book.equal.R.normalized, 2) }}</strong>
            </div>
          </div>
          <p>
            隔夜按前收盘持仓，日内按开盘交易后的持仓。每段都缩减到较小的投入金额，各自仍扣全部原交易费。累计等额只按全期本金总和缩放净利润。两项均为事后解释，行业和风险可能不同。
          </p>
          <div class="ls-table">
            <table>
              <thead>
                <tr>
                  <th>共同金额账</th>
                  <th>隔夜变动 / 元</th>
                  <th>日内变动 / 元</th>
                  <th>费用 / 元</th>
                  <th>净额 / 元</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="k in ['R', 'A'] as const" :key="k">
                  <td>{{ k }} · {{ labels[k] }}</td>
                  <td
                    v-for="(v, i) in k === 'R'
                      ? [
                          book.equal.R.scaled_overnight,
                          book.equal.R.scaled_intraday,
                          -book.equal.R.fees,
                          book.equal.R.matched_net,
                        ]
                      : [
                          book.equal.R.scaled_A_overnight,
                          book.equal.R.scaled_A_intraday,
                          -book.equal.R.A_fees,
                          book.equal.R.matched_A_net,
                        ]"
                    :key="i"
                  >
                    {{ signed(v, 2) }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <p>
            整组退潮退出 G 的同额净差为 {{ signed(book.equal.G.matched, 2) }} 元。R 四个月块的同额净差 95% 区间为
            {{ between(book.equal.R.intervals[0].low, book.equal.R.intervals[0].high) }} 元。
          </p>
        </section>
        <section class="ls-card">
          <h2>相同计划数量，随机提前退出会怎样？</h2>
          <div class="ls-grid ls-two">
            <div v-for="(label, k) in controls" :key="k">
              <h3>{{ label }}</h3>
              <strong>{{ period.controls[k].at_least }} / {{ period.controls[k].paths }} 条不低于 R</strong>
              <small
                >净盈亏中位数 {{ signed(period.controls[k].median, 2) }} 元 · 仓位中位数
                {{ pct(period.controls[k].median_exposure) }}</small
              >
              <p>
                {{
                  k === 'within'
                    ? '保留每次机会的退出数量，在三席中随机选择。'
                    : '从全段可行动的回调席中随机退出同样多的席位，使用事后总数。'
                }}
              </p>
            </div>
          </div>
          <p>
            标准费用。R 净盈亏 {{ signed(base.stats.R.profit, 2) }} 元，平均仓位
            {{
              pct(base.stats.R.mean_exposure)
            }}。随机路径可能重复，计划数量相同也可能有不同的实际成交额。这些比例不能当成未来获胜概率。
          </p>
        </section>
      </template>
      <template v-else-if="page === 4">
        <section class="ls-card">
          <div class="ls-row">
            <h2>相对原账，个人新增开支还能承担多少？</h2>
            <label
              >开支情景<select v-model="expense" aria-label="开支情景">
                <option v-for="(c, i) in book.costs.slice(0, 8)" :key="i" :value="i">
                  {{ c.upfront ? '期初 600 元 + ' : '' }}每月 {{ money(c.monthly) }} 元
                </option>
              </select></label
            >
          </div>
          <div class="ls-grid">
            <div>
              <small>名义新增开支</small><strong>{{ money(current.nominal, 2) }} 元</strong>
            </div>
            <div>
              <small>扣名义开支后 R 盈亏</small><strong>{{ signed(current.profit, 2) }} 元</strong>
            </div>
            <div>
              <small>新增开支终值</small><strong>{{ money(current.future, 2) }} 元</strong>
            </div>
            <div>
              <small>扣终值后的净差</small
              ><strong :class="tone(current.edge)">{{ signed(current.edge, 2) }} 元</strong>
            </div>
          </div>
          <p>
            月费各半为现金和时间折价，期初费全为现金。终值按同期 A 累积。{{
              book.economics.break_even > 0
                ? '零期初费的月度盈亏平衡点约 ' + money(book.economics.break_even, 2) + ' 元。'
                : '即使没有新增开支，提前退出也未胜原账。'
            }}
            个人实际开支和亏损上限待定。
          </p>
          <div class="ls-table">
            <table>
              <thead>
                <tr>
                  <th>重抽月块</th>
                  <th>净差 95% 下界</th>
                  <th>上界</th>
                  <th>滚动 12 个月胜出</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="c in ratios" :key="c.block">
                  <td>{{ c.block }} 个月{{ c.block === 4 ? ' · 主检验' : '' }}</td>
                  <td>{{ signed(c.low, 2) }}</td>
                  <td>{{ signed(c.high, 2) }}</td>
                  <td>{{ c.wins }} / {{ book.windows.length }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <small
            >区间仅用完整月，每次重抽保留两账配对，滚动窗口有重叠。区间和窗口频率均不能预测未来盈利概率。</small
          >
        </section>
        <section class="ls-card">
          <h2>本金 30 万元，每月提 3 万元</h2>
          <p>每个窗口从空仓重算 12 个月，允许动用本金。提款压力单独模拟，未叠加上方新增开支。</p>
          <div class="ls-table">
            <table>
              <thead>
                <tr>
                  <th>账户</th>
                  <th>足额窗口</th>
                  <th>足额且保本</th>
                  <th>全年缺口中位数 / 元</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="k in books" :key="k">
                  <td>{{ labels[k] }}</td>
                  <td>{{ book.payouts[k].full }} / {{ book.windows.length }}</td>
                  <td>{{ book.payouts[k].preserve }}</td>
                  <td>{{ money(book.payouts[k].median_gap, 2) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <details>
            <summary>展开每个窗口的 R 与 A</summary>
            <div class="ls-table">
              <table>
                <thead>
                  <tr>
                    <th>重置月份</th>
                    <th>截至</th>
                    <th>未提款净差</th>
                    <th>R 提款缺口</th>
                    <th>A 提款缺口</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="w in book.windows" :key="w.start">
                    <td>{{ w.start }}</td>
                    <td>{{ w.through }}</td>
                    <td>
                      {{ signed(w.spread - current.monthly * w.factor - current.upfront * w.initial_factor, 2) }}
                    </td>
                    <td>{{ money(w.R_gap, 2) }}</td>
                    <td>{{ money(w.A_gap, 2) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </details>
        </section>
      </template>
      <template v-else>
        <section class="ls-card">
          <h2>这份历史研究能回答什么</h2>
          <p>
            主线首次确认后，原三席按确认前第 20 日到第 5
            日的相对强度选出。第五日用原合格池复查，最早下一交易日开盘卖出，失败继续尝试。原到期日为确认后第 21
            个开市日，空出席位不再分配。
          </p>
          <p>
            唯一主指标按主样本标准连续账计算。R 相对 A 零开支净差非正、R
            本身亏损或同额净差非正，就停止本版。早期反证单独报告，辅助账不能代替 R。未新增独立前瞻样本。
          </p>
          <p>
            行业延续里的回调只是一种待检验情形。“收复”按确认日复权收盘比较，不能事前断言是正常回调。名单按历史发布日和滞后权重筛选。存量行情、日线开盘成交、公告可见性及真实开支都有局限。
          </p>
          <div class="ls-table">
            <table>
              <thead>
                <tr>
                  <th>六档检验</th>
                  <th>R 净盈亏</th>
                  <th>相对 A</th>
                  <th>同额净差</th>
                  <th>R 回撤率</th>
                  <th>胜出窗口</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="k in tiers" :key="k">
                  <td>{{ titles[k] }}</td>
                  <td>{{ signed(period.cases[k].stats.R.profit, 2) }}</td>
                  <td>{{ signed(period.cases[k].economics.spread, 2) }}</td>
                  <td>{{ signed(period.cases[k].equal.R.matched, 2) }}</td>
                  <td>{{ pct(period.cases[k].stats.R.drawdown) }}</td>
                  <td>{{ period.cases[k].costs[0].wins }} / {{ period.cases[k].windows.length }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <details>
            <summary>核对协议、原输入和判断摘要</summary>
            <p>本页核算关键关系。请另用本地验证器核对原件来源、逐笔资金和完整摘要。</p>
            <p>第五阶段协议 {{ report.protocol }}</p>
            <p>第四阶段报告 {{ report.source.persistence_digest }}</p>
            <p>第四阶段成交 {{ report.source.trades_digest }}</p>
            <p>行业日链 {{ report.source.industry_root }}</p>
            <p>复查日链 {{ period.forecast_root }}</p>
            <p>等额比较表 {{ report.table_roots.matched }}</p>
          </details>
        </section>
      </template>
      <footer>第五阶段 · 历史模拟 · 无交易接口 · 个人研究文件请留在本机</footer>
    </template>
  </article>
</template>
<style scoped>
.rt-headline {
  display: grid;
  gap: 10px;
  grid-template-columns: repeat(3, 1fr);
}
.rt-filter {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.rt-filter label {
  max-width: 100%;
}
.rt-selected td {
  background: #e4f5f1;
  font-weight: 630;
}
.rt-bar {
  display: grid;
  grid-template-columns: 145px minmax(0, 1fr) 80px;
  align-items: center;
  gap: 8px;
}
.rt-bar > div {
  height: 20px;
  position: relative;
  background: #eef3f6;
  border-radius: 4px;
}
.rt-bar > div::after {
  content: '';
  position: absolute;
  top: -2px;
  left: 50%;
  height: 24px;
  border-left: 1px solid #82919f;
}
.rt-bar i {
  position: absolute;
  top: 3px;
  height: 14px;
  border-radius: 3px;
  background: currentColor;
}
.rt-bar b {
  text-align: right;
}
button:disabled {
  opacity: 0.5;
  cursor: default;
}
.ls-table th:first-child,
.ls-table td:first-child {
  position: sticky;
  left: 0;
  background: #f3f7f9;
}
.ls-table .rt-selected td:first-child {
  background: #e4f5f1;
}
@media (max-width: 760px) {
  .rt-headline {
    grid-template-columns: repeat(2, 1fr);
  }
  .rt-headline > div:last-child {
    grid-column: 1/-1;
  }
  .rt-bar {
    grid-template-columns: 110px minmax(0, 1fr) 58px;
    gap: 6px;
  }
  .rt-filter label {
    display: grid;
    gap: 4px;
  }
}
@media (max-width: 460px) {
  .rt-headline {
    grid-template-columns: 1fr;
  }
}
</style>
