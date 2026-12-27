<script setup lang="ts">
import { computed, onMounted, ref, shallowRef, watch } from 'vue'
import type { Band } from './industry'
import { money, pct, pp, reasons, signed } from './leaders'
import LeadersChart from './LeadersChart.vue'
import {
  books,
  labels,
  openPersistence,
  states,
  tiers,
  times,
  titles,
  horizons,
  type Horizon,
  type Report,
  type Scope,
  type Tier,
} from './persistence'
import './leaders.css'

const props = defineProps<{ embedded?: File }>()
const report = shallowRef<Report>()
const busy = ref(false),
  error = ref('')
const pages = ['预警效果', '账户与成交', '少赚或少亏', '逐席复查', '开支与提款', '研究边界']
const page = ref(0),
  band = ref<Band>('recent'),
  tier = ref<Tier>('standard')
const horizon = ref<Horizon>(20),
  scope = ref<Scope>('admitted'),
  expense = ref(0)
const group = ref(''),
  focus = ref(''),
  reveal = ref(false),
  compare = ref<'P' | 'D' | 'E' | 'X'>('P')
const period = computed(() => report.value?.bands[band.value])
const base = computed(() => period.value?.cases.standard)
const primary = computed(() => period.value?.diagnostics.find(d => d.scope === 'admitted' && d.horizon === 20))
const book = computed(() => period.value?.cases[tier.value])
const mark = computed(() =>
  period.value?.diagnostics.find(d => d.scope === scope.value && d.horizon === horizon.value)
)
const buckets = computed(() =>
  period.value?.grades.filter(d => d.scope === scope.value && d.horizon === horizon.value)
)
const changes = computed(() => period.value?.transitions.filter(d => d.scope === scope.value && d.planned))
const selectedCost = computed(() => book.value?.costs[expense.value])
const costRanges = computed(() =>
  book.value?.costs.filter(c => c.monthly === selectedCost.value?.monthly && c.upfront === selectedCost.value?.upfront)
)
const filtered = computed(
  () =>
    period.value?.events.filter(
      e => (!group.value || e.group === group.value) && (scope.value === 'all' || e.admission === 'admitted')
    ) ?? []
)
const event = computed(() => filtered.value.find(e => e.event === focus.value) ?? filtered.value[0])
const at = computed(() => filtered.value.findIndex(e => e.event === event.value?.event))
const details = computed(() =>
  period.value?.forecasts
    .filter(f => f.event === event.value?.event && f.offset === (horizon.value === 15 ? 5 : 0))
    .map(f => ({
      f,
      o: period.value!.outcomes.find(o => o.forecast === f.seal && o.horizon === horizon.value)!,
      t: base.value!.seats.find(t => t.event === f.event && t.code === f.code),
    }))
)
const byTail = computed(() => base.value?.attribution.filter(t => t.dimension === 'tail'))
const topEffects = computed(() => {
  const rows = base.value?.attribution.filter(t => t.dimension === 'event').sort((a, b) => a.edge - b.edge) ?? []
  return rows.length > 6 ? [...rows.slice(0, 3), ...rows.slice(-3).reverse()] : rows
})
const tails: Record<string, string> = { high: '前三', middle: '中间', low: '末三', missing: '缺价' }
const ids = { unsupported: '预警组的末三比例未升高', uncertain: '识别证据不足', historical_only: '只在已见样本中成立' }
const dimensions = { code: '一只股票', group: '一个行业', event: '两次机会' }
const tone = (n: number) => (n < 0 ? 'ls-negative' : n > 0 ? 'ls-positive' : '')
const flags = (v: boolean | null) => (v === null ? '未知' : v ? '是' : '否')
const ratio = (v: number, n: number) => (n ? pct(v / n) : '—')
const rate = (v: number | null) => (v === null ? '—' : v.toFixed(3))
function caption(k: string) {
  const e = period.value?.events.find(x => x.event === k)
  return e ? e.signal + ' · ' + report.value?.groups[e.group][1] : (report.value?.groups[k]?.[1] ?? k)
}
function inspect(id: string) {
  group.value = ''
  scope.value = 'admitted'
  horizon.value = 20
  focus.value = id
  page.value = 3
}
watch(band, () => {
  group.value = ''
  focus.value = ''
})
watch([event, horizon, page], () => {
  reveal.value = false
})
async function read(file?: File) {
  if (!file || busy.value) return
  report.value = undefined
  busy.value = true
  error.value = ''
  try {
    const r = await openPersistence(file)
    band.value = 'recent'
    tier.value = 'standard'
    horizon.value = 20
    scope.value = 'admitted'
    group.value = focus.value = ''
    compare.value = 'P'
    page.value = expense.value = 0
    report.value = r
  } catch {
    error.value = '文件核验失败。请使用本机生成、文件名含完整摘要的第四阶段原件。'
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
  <article class="leaders-study ps-study">
    <header class="ls-row">
      <div>
        <span class="ls-kicker">第四阶段&emsp;/&emsp;A 股历史研究</span>
        <h1>强势股出现衰竭迹象，避开它有用吗？</h1>
      </div>
      <label v-if="!embedded" class="ls-upload"
        >本机读取报告
        <input type="file" accept=".gz" :disabled="busy" @change="choose" />
      </label>
    </header>
    <p v-if="busy" role="status">正在本机核对预警、名次与资金流水…</p>
    <p v-else-if="error" role="alert" class="ls-alert">{{ error }}</p>
    <p v-else-if="!report" class="ls-card">
      选择
      persistence-&lt;摘要&gt;.json.gz。查看入场预警、第五日复查和八个历史账户。文件只在本页读取，不上传、不生成今日信号。
    </p>
    <template v-if="report && period && primary && base && book && mark && selectedCost">
      <section class="ls-banner">
        <div class="ls-row">
          <div class="ls-switch" aria-label="历史区间">
            <button :aria-pressed="band === 'recent'" @click="band = 'recent'">主样本</button>
            <button :aria-pressed="band === 'early'" @click="band = 'early'">早期反证</button>
          </div>
          <span>{{ period.from }} 至 {{ period.through }} · {{ period.sessions }} 个交易日</span>
        </div>
        <div class="ls-row">
          <div>
            <span>{{ band === 'recent' ? '主检验 · 标准费用 · 不提款' : '独立空仓起算 · 仅作反证' }}</span>
            <strong
              >{{ period.verdict.stop ? '不采用本版规则' : '盈利证据不足' }} ·
              {{ ids[period.verdict.identification] }}</strong
            >
          </div>
          <div>
            <span>入场过滤减全留 · 30 万元本金</span><strong>{{ signed(base.split.edge, 2) }} 元</strong>
          </div>
        </div>
        <p>
          {{ period.onsets }} 次主线确认，{{ period.admitted }} 次获分配，共
          {{ primary.planned }} 个计划席位。结论基于入场后 20
          日的已分配样本。前瞻样本为零，实际开支和个人亏损上限待定。
        </p>
      </section>
      <nav class="ls-switch" aria-label="研究内容">
        <button v-for="(label, i) in pages" :key="label" :aria-pressed="page === i" @click="page = i">
          {{ label }}
        </button>
      </nav>
      <div v-if="page === 0 || page === 3" class="ls-row">
        <div class="ls-switch" aria-label="判断和检验时点">
          <button v-for="h in horizons" :key="h" :aria-pressed="horizon === h" @click="horizon = h">
            {{ times[h] }}
          </button>
        </div>
        <label
          >范围<select v-model="scope" aria-label="样本范围">
            <option value="admitted">已分配席位</option>
            <option value="all">全部具备三席的机会</option>
          </select></label
        >
      </div>
      <div v-if="page === 1 || page === 4" class="ls-row">
        <label
          >成交情景<select v-model="tier" aria-label="成交情景">
            <option v-for="t in tiers" :key="t" :value="t">{{ titles[t] }}</option>
          </select></label
        >
        <small>上方结论固定使用标准费用。P 为入场过滤，A 为全留。</small>
      </div>

      <template v-if="page === 0">
        <section class="ls-card">
          <div class="ls-row">
            <h2>{{ horizon === 15 ? '第五日复查以后' : '入场判断以后' }}，谁更常落入同行末三？</h2>
            <small>{{
              horizon === 15 ? '第 6 日开盘至第 21 日开盘' : '第 1 日开盘至第 ' + (horizon + 1) + ' 日开盘'
            }}</small>
          </div>
          <div class="ps-bars">
            <div v-for="(bucket, i) in [mark.warning, mark.keep]" :key="i" class="ps-bar">
              <b>{{ i ? '未预警' : '预警' }}</b>
              <div>
                <i :style="{ width: (bucket.observed ? (100 * bucket.bottom) / bucket.observed : 0) + '%' }"></i>
              </div>
              <span
                >{{ bucket.bottom }} / {{ bucket.observed }} <b>{{ ratio(bucket.bottom, bucket.observed) }}</b></span
              >
            </div>
          </div>
          <div class="ls-grid ls-two">
            <div>
              <small>末三发生率差 · 预警减未预警</small>
              <strong>{{ pp(mark.delta) }}</strong>
              <small v-if="mark.interval"
                >四个月连续块 95% 区间 {{ pp(mark.interval.low) }} 至 {{ pp(mark.interval.high) }}，{{
                  money(mark.interval.defined)
                }}
                次有效</small
              >
              <small v-else>辅助检验。只对已分配席位的入场后 20 日报告区间。</small>
            </div>
            <div>
              <small>同一机会内比较 · {{ mark.mixed_events }} 次同时有两组</small>
              <strong>{{ pp(mark.within) }}</strong>
              <small>预警分数区分末三的 AUC 为 {{ rate(mark.auc) }}，0.5 对应随机排序。</small>
            </div>
          </div>
          <p>
            正差表示预警组更容易落入末三。同行取确认日的固定合格集合，最少八只。共 {{ mark.planned }} 席，判断未知
            {{ mark.unknown }} 席，另有 {{ mark.missing }} 席没有有效名次。路径完整性单独统计。
          </p>
        </section>
        <div class="ls-grid">
          <div>
            <small>末三中被预警</small><strong>{{ mark.caught }} / {{ mark.caught + mark.missed }}</strong
            ><small>漏掉 {{ mark.missed }} 席</small>
          </div>
          <div>
            <small>预警但未落末三</small><strong>{{ mark.false_alarms }} / {{ mark.alerted }}</strong
            ><small>预警覆盖 {{ pct(mark.coverage) }}</small>
          </div>
          <div>
            <small>前三中被预警</small><strong>{{ mark.lost_top }} / {{ mark.lost_top + mark.kept_top }}</strong
            ><small>未预警组保留 {{ pct(mark.retention) }}</small>
          </div>
          <div>
            <small>预警组途中收盘跌幅达到 10%</small><strong>{{ pct(mark.warning.severe_rate) }}</strong
            ><small>未预警组 {{ pct(mark.keep.severe_rate) }}</small>
          </div>
        </div>
        <section class="ls-card">
          <h2>预警分数和随后表现</h2>
          <p>同行落后、低于五日均线、下跌日成交额更大，各计一项。两项及以上预警。分数只表示满足条件的数量。</p>
          <div class="ls-table">
            <table>
              <thead>
                <tr>
                  <th>分数</th>
                  <th>有效 / 计划</th>
                  <th>末三</th>
                  <th>前三</th>
                  <th>平均收益</th>
                  <th>中位收益</th>
                  <th>较同行等权</th>
                  <th>收盘跌至 −10%</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="v in buckets" :key="v.score ?? 'na'">
                  <td>{{ v.score ?? '未知' }}</td>
                  <td>{{ v.observed }} / {{ v.planned }}</td>
                  <td>{{ v.bottom }}</td>
                  <td>{{ v.top }}</td>
                  <td>{{ pct(v.mean) }}</td>
                  <td>{{ pct(v.median) }}</td>
                  <td>{{ pct(v.relative) }}</td>
                  <td>{{ v.severe }} / {{ v.paths }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p>
            这里是未扣费的复权价格表现。未成交的计划也保留。末三只描述排名，收益可以为正。完整路径从起始开盘计算至终点开盘前一日收盘。
          </p>
        </section>
        <section class="ls-card">
          <div class="ls-row">
            <h2>从入场判断到第五日复查</h2>
            <small>以下收益只看第 6 至 21 日开盘，固定剩余 15 日</small>
          </div>
          <div class="ls-table">
            <table>
              <thead>
                <tr>
                  <th>最初 → 复查</th>
                  <th>有效 / 计划</th>
                  <th>末三比例</th>
                  <th>前三</th>
                  <th>平均收益</th>
                  <th>亏损比例</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="v in changes" :key="v.first + v.state">
                  <td>{{ states[v.first] }} → {{ states[v.state] }}</td>
                  <td>{{ v.observed }} / {{ v.planned }}</td>
                  <td>{{ ratio(v.bottom, v.observed) }}</td>
                  <td>{{ v.top }}</td>
                  <td>{{ pct(v.mean) }}</td>
                  <td>{{ pct(v.loss_rate) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </template>
      <template v-if="page === 1">
        <section class="ls-card">
          <div class="ls-row">
            <h2>相同机会，八种处理方式</h2>
            <small>各自从 30 万元空仓开始 · 未提款 · 单位为元</small>
          </div>
          <div class="ls-table">
            <table>
              <thead>
                <tr>
                  <th>账户</th>
                  <th>净盈亏</th>
                  <th>相对全留</th>
                  <th>最大回撤</th>
                  <th>平均仓位</th>
                  <th>交易费用</th>
                  <th>成交买单</th>
                  <th>未买成</th>
                  <th>卖出重试</th>
                  <th>应收权益</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="k in books" :key="k" :class="{ 'ps-key': k === 'P' || k === 'A' }">
                  <td>{{ k }} · {{ labels[k] }}</td>
                  <td>{{ signed(book.stats[k].profit, 2) }}</td>
                  <td :class="tone(book.stats[k].profit - book.stats.A.profit)">
                    {{ signed(book.stats[k].profit - book.stats.A.profit, 2) }}
                  </td>
                  <td>{{ pct(book.stats[k].drawdown) }}</td>
                  <td>{{ pct(book.stats[k].mean_exposure) }}</td>
                  <td>{{ money(book.stats[k].costs, 2) }}</td>
                  <td>{{ book.stats[k].buys }}</td>
                  <td>{{ book.stats[k].blocked }}</td>
                  <td>{{ book.stats[k].retries }}</td>
                  <td>{{ money(book.stats[k].receivable, 2) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p>
            净盈亏包括未到账权益和未平仓估值，已扣佣金、滑点、过户费和印花税。主动放弃的席位单独记账。当前 P 期末现金
            {{ money(book.stats.P.cash, 2) }} 元，持仓 {{ money(book.stats.P.invested, 2) }} 元，未平仓
            {{ book.stats.P.open_lots }} 笔。
          </p>
          <details>
            <summary>查看八种操作的区别</summary>
            <p>
              P 仅保留零或一项，空出的预算留现金。A 全留。S 只按同行落后过滤。X 将预警股换为原配对同行。P、S、X
              遇资料不足留现金。
            </p>
            <p>
              D 对全留持仓做第五日复查，只对预警持仓从第六日开盘尝试退出。E 全部从第六日开始退出。M 只买原配对同行。F
              只买对应行业 ETF。卖出失败逐日重试，退出不腾出行业名额。
            </p>
          </details>
        </section>
        <section v-if="tier === 'standard'" class="ls-card">
          <div class="ls-switch" aria-label="每日对比">
            <button
              v-for="k in ['P', 'D', 'E', 'X'] as const"
              :key="k"
              :aria-pressed="compare === k"
              @click="compare = k"
            >
              {{ labels[k] }} 对全留
            </button>
          </div>
          <LeadersChart
            :active="base.daily[compare]"
            :reference="base.daily.A"
            :left="labels[compare]"
            :right="labels.A"
            :pair="compare + ' − A'"
          />
        </section>
        <section v-if="tier === 'standard'" class="ls-card">
          <h2>同一机会随机处理相同数量的席位</h2>
          <div class="ls-grid ls-two">
            <div v-for="k in ['P', 'D'] as const" :key="k">
              <small
                >{{ labels[k] }} · {{ period.controls[k].planned }} 席{{ k === 'P' ? '放弃' : '提前退出' }}计划</small
              >
              <strong>{{ period.controls[k].at_least }} / {{ period.controls[k].paths }} 条不低于规则</strong>
              <span>随机净盈亏中位 {{ signed(period.controls[k].median, 2) }} 元</span>
              <small
                >随机平均仓位的中位数 {{ pct(period.controls[k].median_exposure) }} · 规则仓位
                {{ pct(base.stats[k].mean_exposure) }}</small
              >
            </div>
          </div>
          <p>
            每条路径都重新计算预算和成交，只固定每次计划处理的数量。实际成交与仓位会不同。重复使用同一段历史，不能当作未来胜率。
          </p>
        </section>
        <section class="ls-card">
          <h2>六种成交情景 · 过滤相对全留</h2>
          <div class="ls-table">
            <table>
              <thead>
                <tr>
                  <th>情景</th>
                  <th>过滤净盈亏</th>
                  <th>全留净盈亏</th>
                  <th>净差</th>
                  <th>12 个月胜窗</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="t in tiers" :key="t" :class="{ 'ps-key': tier === t }">
                  <td>{{ titles[t] }}</td>
                  <td>{{ signed(period.cases[t].split.P, 2) }}</td>
                  <td>{{ signed(period.cases[t].split.A, 2) }}</td>
                  <td :class="tone(period.cases[t].split.edge)">{{ signed(period.cases[t].split.edge, 2) }}</td>
                  <td>{{ period.cases[t].costs[0].wins }} / {{ period.cases[t].windows.length }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </template>

      <template v-if="page === 2">
        <section class="ls-card">
          <div class="ls-row">
            <h2>放弃 {{ base.split.skipped }} 席，最终差了多少？</h2>
            <small>固定标准费用 · 元</small>
          </div>
          <div class="ls-grid">
            <div>
              <small>避开 {{ base.split.losers }} 笔亏损</small><strong>{{ signed(base.split.avoided, 2) }}</strong>
            </div>
            <div>
              <small>错过 {{ base.split.winners }} 笔盈利</small><strong>{{ signed(-base.split.forgone, 2) }}</strong>
            </div>
            <div>
              <small>保留席位的预算变化</small><strong>{{ signed(base.split.resize, 2) }}</strong>
            </div>
            <div>
              <small>合计 · P 减 A</small
              ><strong :class="tone(base.split.edge)">{{ signed(base.split.edge, 2) }}</strong>
            </div>
          </div>
          <p>
            放弃的席位中有
            {{
              base.split.unfilled
            }}
            笔在全留账户也未成交。保留席位不会平分余款，后续交易仍会受账户余额影响。统一入场后改用第五日复查，D 减 A 为
            {{ signed(base.split.review_edge, 2) }} 元。
          </p>
          <div class="ls-table">
            <table>
              <thead>
                <tr>
                  <th>20 日事后名次</th>
                  <th>放弃 / 计划</th>
                  <th>避亏</th>
                  <th>错过盈利</th>
                  <th>过滤净差</th>
                  <th>复查净差</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="v in byTail" :key="v.key">
                  <td>{{ tails[v.key] }}</td>
                  <td>{{ v.skipped }} / {{ v.seats }}</td>
                  <td>{{ money(v.avoided, 2) }}</td>
                  <td>{{ money(v.forgone, 2) }}</td>
                  <td>{{ signed(v.edge, 2) }}</td>
                  <td>{{ signed(v.review_edge, 2) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
        <section class="ls-card">
          <h2>拿掉最有利的贡献后</h2>
          <div class="ls-table">
            <table>
              <thead>
                <tr>
                  <th>扣除对象</th>
                  <th>历史标识</th>
                  <th>扣除的净差</th>
                  <th>扣除后净差</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(label, dim) in dimensions" :key="dim">
                  <td>{{ label }}</td>
                  <td>{{ base.impact[dim].keys.map(caption).join('、') }}</td>
                  <td>{{ signed(base.impact[dim].removed, 2) }}</td>
                  <td>{{ signed(base.impact[dim].remaining, 2) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p>只从已完成账本中减去贡献，不重新分配现金或行业席位。下方列出按净差排序的两端机会，点击回到判断当天。</p>
          <div class="ls-grid ls-two">
            <button v-for="v in topEffects" :key="v.key" class="ls-jump ls-row" @click="inspect(v.key)">
              <span>{{ caption(v.key) }}</span
              ><b>{{ signed(v.edge, 2) }} 元</b>
            </button>
          </div>
        </section>
      </template>

      <template v-if="page === 3">
        <section class="ls-card">
          <div class="ls-row">
            <label
              >行业<select v-model="group" aria-label="行业">
                <option value="">全部行业</option>
                <option v-for="([, name], k) in report.groups" :key="k" :value="k">{{ name }}</option>
              </select></label
            >
            <label v-if="event"
              >主线确认<select
                :value="event.event"
                aria-label="主线确认"
                @change="focus = ($event.target as HTMLSelectElement).value"
              >
                <option v-for="e in filtered" :key="e.event" :value="e.event">
                  {{ caption(e.event) }} · {{ reasons[e.admission] }}
                </option>
              </select></label
            >
            <div v-if="event" class="ls-switch">
              <button :disabled="at <= 0" @click="focus = filtered[at - 1].event">上一次</button>
              <button :disabled="at >= filtered.length - 1" @click="focus = filtered[at + 1].event">下一次</button>
            </div>
          </div>
          <p v-if="!event">该范围没有匹配的机会。</p>
          <template v-else-if="details?.length">
            <div class="ls-row">
              <h2>{{ details[0].f.asof }} 收盘后能看到什么？</h2>
              <small
                >{{ horizon === 15 ? '第五日复查' : '入场识别' }} · 冻结同行 {{ event.eligible }} 只 · 可比
                {{ details[0].f.peers }} 只</small
              >
            </div>
            <div class="ps-cards">
              <div v-for="{ f } in details" :key="f.code" class="ps-item">
                <small>原第 {{ f.slot }} 席 · {{ f.code }}</small>
                <h3>{{ f.name }} · {{ states[f.state] }}</h3>
                <div>
                  <span>五日涨幅 / 同行中位</span><b>{{ pct(f.ret5) }} / {{ pct(f.median) }}</b>
                </div>
                <div>
                  <span>收盘 / 五日均价（复权）</span><b>{{ rate(f.prices[5] ?? null) }} / {{ rate(f.mean5) }}</b>
                </div>
                <div>
                  <span>跌日 / 涨日成交额（亿元）</span
                  ><b
                    >{{ f.down === null ? '—' : money(f.down / 1e8, 2) }} /
                    {{ f.up === null ? '—' : money(f.up / 1e8, 2) }}</b
                  >
                </div>
                <div class="ps-tags">
                  <span :class="{ warn: f.relative }">落后 {{ flags(f.relative) }}</span>
                  <span :class="{ warn: f.below }">低于均线 {{ flags(f.below) }}</span>
                  <span :class="{ warn: f.heavy }">跌日更重 {{ flags(f.heavy) }}</span>
                </div>
                <b>{{
                  event.admission !== 'admitted'
                    ? '未分配，只有诊断'
                    : horizon === 15
                      ? f.warn
                        ? '若持有，次日尝试退出'
                        : '无新增退出指令'
                      : f.warn === false
                        ? '计划保留'
                        : '放弃，留现金'
                }}</b>
              </div>
            </div>
            <div class="ls-row">
              <p>以上信息截至判断日收盘。下方可另看事后结果。</p>
              <button :aria-expanded="reveal" @click="reveal = !reveal">
                {{ reveal ? '收起事后结果' : '揭示事后结果' }}
              </button>
            </div>
            <div v-if="reveal" class="ls-after" data-testid="future">
              <h3>{{ details[0].o.start ?? '未到' }} 至 {{ details[0].o.end ?? '未到' }} · {{ times[horizon] }}</h3>
              <div class="ls-table">
                <table>
                  <thead>
                    <tr>
                      <th>原席位</th>
                      <th>事后名次</th>
                      <th>复权涨跌</th>
                      <th>较同行等权</th>
                      <th>最低收盘变化</th>
                      <th>全留净贡献</th>
                      <th>过滤净差</th>
                      <th>复查净差</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="{ o, f, t } in details" :key="o.code">
                      <td>{{ f.name }}</td>
                      <td>{{ o.rank === null ? '未知' : o.rank + ' / ' + o.matched }}</td>
                      <td>{{ pct(o.change) }}</td>
                      <td>{{ pct(o.relative) }}</td>
                      <td>{{ pct(o.worst) }}</td>
                      <td>{{ t ? signed(t.A, 2) : '—' }}</td>
                      <td>{{ t ? signed(t.edge, 2) : '—' }}</td>
                      <td>{{ t ? signed(t.review_edge, 2) : '—' }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <p>
                名次随上方期限切换。后三列始终是标准整段账户的最终归因，单位为元。未分配以横线表示，未成交的席位计零贡献。
              </p>
            </div>
          </template>
          <p v-else>这个时点还没有可用的完整判断。</p>
        </section>
      </template>
      <template v-if="page === 4">
        <section class="ls-card">
          <div class="ls-row">
            <h2>为过滤多花的钱，能收回来吗？</h2>
            <label
              >新增开支<select v-model.number="expense" aria-label="开支假设">
                <option v-for="(c, i) in book.costs.slice(0, 8)" :key="i" :value="i">
                  {{ c.upfront ? '期初 ' + c.upfront + ' 元，' : '' }}每月 {{ c.monthly }} 元
                </option>
              </select></label
            >
          </div>
          <div class="ls-grid">
            <div>
              <small>过滤账户净盈亏</small><strong>{{ signed(book.stats.P.profit, 2) }}</strong
              ><small>已扣模拟交易成本</small>
            </div>
            <div>
              <small>再扣名义开支</small><strong>{{ signed(selectedCost.profit, 2) }}</strong
              ><small>共扣 {{ money(selectedCost.nominal) }} 元</small>
            </div>
            <div>
              <small>相对全留的净差</small
              ><strong :class="tone(selectedCost.edge)">{{ signed(selectedCost.edge, 2) }}</strong
              ><small>扣新增开支终值 {{ money(selectedCost.future, 2) }} 元</small>
            </div>
            <div>
              <small>12 个月跑赢窗口</small><strong>{{ selectedCost.wins }} / {{ book.windows.length }}</strong
              ><small>每次独立空仓起算</small>
            </div>
          </div>
          <p>
            月度新增现金和时间折价各半。名义开支按
            {{
              book.economics.months
            }}
            个完整月累计。比较两账户时，按全留账户之后的收益折算新增开支终值。个人真实成本尚未核实。
          </p>
          <div class="ls-table">
            <table>
              <thead>
                <tr>
                  <th>连续月块</th>
                  <th>重抽 95% 下界</th>
                  <th>上界</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="c in costRanges" :key="c.block">
                  <td>{{ c.block }} 个月{{ c.block === 4 ? ' · 主检验' : '' }}</td>
                  <td>{{ signed(c.low, 2) }} 元</td>
                  <td>{{ signed(c.high, 2) }} 元</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p>只重抽完整月，每档 10,000 次，保留成对月度变化。末尾未满月计入连续账户。区间无法给出未来盈利概率。</p>
        </section>
        <section class="ls-card">
          <h2>月末提取 3 万元 · 连续 12 个月</h2>
          <div class="ls-grid ls-two">
            <div v-for="k in ['P', 'A'] as const" :key="k">
              <small>{{ labels[k] }} · 足额提取窗口</small>
              <strong>{{ book.payouts[k].full }} / {{ book.windows.length }}</strong>
              <span>全年缺口中位 {{ money(book.payouts[k].median_gap, 2) }} 元</span>
              <small>足额且期末仍有 30 万元的窗口 {{ book.payouts[k].preserve }} 个</small>
            </div>
          </div>
          <p>
            允许动用本金，只用可提现金，不把应收权益当现金。窗口之间相互重叠。此项单独压力测试固定使用原提款条件，不扣上方个人开支。
          </p>
          <details>
            <summary>逐个查看窗口</summary>
            <div class="ls-table">
              <table>
                <thead>
                  <tr>
                    <th>开始月</th>
                    <th>过滤实提</th>
                    <th>过滤缺口</th>
                    <th>过滤期末净值</th>
                    <th>全留缺口</th>
                    <th>不提款净差（含新增开支）</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="w in book.windows" :key="w.start">
                    <td>{{ w.start }}</td>
                    <td>{{ money(w.P_paid, 2) }}</td>
                    <td>{{ money(w.P_gap, 2) }}</td>
                    <td>{{ money(w.P_nav, 2) }}</td>
                    <td>{{ money(w.A_gap, 2) }}</td>
                    <td>
                      {{
                        signed(w.spread - w.factor * selectedCost.monthly - w.initial_factor * selectedCost.upfront, 2)
                      }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </details>
        </section>
      </template>

      <section v-if="page === 5" class="ls-card">
        <h2>研究可以回答什么？</h2>
        <p>
          沿用第三阶段同一批主线和股票。确认日冻结同行集合，分别在确认收盘和第五日收盘识别。预警需满足三项中的至少两项，相等不计，平盘不计成交方向。六日资料不全或可比数不足八只时单列未知。
        </p>
        <p>
          唯一盈利主检验为主样本、标准费用、连续不提款的入场过滤减全留。末三发生率差只回答能否识别相对落后。第五日复查、早期反证、换股和成本敏感性用于解释，不能替代主检验。
        </p>
        <p>
          行业与权重按可见日期筛选，历史库可能修订。日线不能核实排队成交。权益未实收时保留应收，未平仓按账面估值。同股重复、同日和跨日重叠使样本相关。
        </p>
        <p>
          此处只读取本机历史报告。没有新观察、交易接口或自动晋级。识别方向相反也不足以证明反向操作可获利。15%
          是研究筛查线，个人最大亏损限额尚未确定。
        </p>
        <details>
          <summary>核对协议、上游和判断链</summary>
          <p>本阶段协议 {{ report.protocol }}</p>
          <p>第三阶段原件 {{ report.source.leaders_digest }}</p>
          <p>行业信号 {{ report.source.industry_root }}</p>
          <p>本段原名单 {{ period.parent.events }}</p>
          <p>本段预警记录 {{ period.forecast_root ?? '无记录' }}</p>
          <p>本段全留账与对照账 {{ period.parent.accounts }}</p>
        </details>
      </section>
      <footer>历史模拟 · 仅本机读取 · 无交易指令</footer>
    </template>
  </article>
</template>

<style scoped>
.ps-bars,
.ps-cards {
  display: grid;
  gap: 14px;
}
.ps-bar {
  display: grid;
  align-items: center;
  gap: 14px;
  grid-template-columns: 60px 1fr 170px;
}
.ps-bar > div {
  background: var(--wash);
  height: 17px;
  border-radius: 4px;
  overflow: hidden;
}
.ps-bar i {
  display: block;
  height: 100%;
  background: #b46424;
}
.ps-bar + .ps-bar i {
  background: #275f82;
}
.ps-bar span {
  display: flex;
  justify-content: space-between;
  gap: 5px;
}
.ps-cards {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}
.ps-item {
  display: grid;
  gap: 9px;
  align-content: start;
  padding: 15px;
  border-radius: 10px;
  background: var(--wash);
  font-size: 14px;
}
.ps-item span {
  display: block;
  color: var(--muted);
}
.ps-tags {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
.ps-tags span {
  border-radius: 4px;
  background: white;
  font-size: 12px;
  padding: 2px 6px;
}
.ps-tags .warn {
  background: #fbe1c2;
  color: #793806;
}
.ps-study button:disabled {
  cursor: default;
  opacity: 0.55;
}
.ps-study .ps-key {
  background: #edf7f5;
}
.ps-study .ls-after {
  gap: 10px;
}
@media (max-width: 800px) {
  .ps-cards {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 540px) {
  .ps-bar {
    grid-template-columns: 43px minmax(0, 1fr) 107px;
    gap: 6px;
    font-size: 13px;
  }
  .ps-bar span {
    display: grid;
    text-align: right;
    gap: 0;
  }
  .ps-study .ls-row label {
    width: 100%;
  }
  .ps-study .ls-row label.ls-upload {
    width: auto;
  }
  .ps-study h1 {
    font-size: 21px;
  }
}
</style>
