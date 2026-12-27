<script setup lang="ts">
import { computed, onMounted, ref, shallowRef, watch } from 'vue'
import type { Band } from './industry'
import { money, pct, pp, reasons, signed } from './leaders'
import LeadersChart from './LeadersChart.vue'
import { states } from './rotation'
import { books, labels, category, openPrecursor, outcomes, plans, tiers, titles, type Reference, type Report, type Tier } from './precursor'
import './leaders.css'

const props = defineProps<{ embedded?: File }>()
const report = shallowRef<Report>()
const busy = ref(false), error = ref('')
const pages = ['识别结果', '事件复查', '账户比较', '开支与提款']
const page = ref(0), band = ref<Band>('recent'), all = ref(false)
const reference = ref<Reference>('I'), tier = ref<Tier>('standard'), expense = ref(0)
const focus = ref(''), reveal = ref(false), candidatesOnly = ref(false)
const period = computed(() => report.value?.bands[band.value])
const base = computed(() => period.value?.cases.standard)
const matched = computed(() => base.value?.equal[reference.value])
const scenario = computed(() => period.value?.cases[tier.value])
const cost = computed(() => scenario.value?.costs[expense.value])
const test = computed(() => all.value ? period.value?.all_test : period.value?.test)
const scope = computed(() => period.value?.events.filter(e => all.value || e.admission === 'admitted') ?? [])
const checks = computed(() => {
  const names: Record<string, string> = {
    split: '行业分歧', fade: '主线退潮', all: '三席均回调', partial: '部分回调', incomplete: '资料不全',
  }
  return period.value?.robustness.filter(r => r.scope === (all.value ? 'all' : 'admitted')).map(r => {
    let label = names[r.value]
    if (r.by === 'exclude_group') label = '剔除 ' + scope.value.find(e => e.group === r.value)?.name
    if (r.by === 'exclude_year') label = '剔除 ' + r.value + ' 年'
    return { ...r, label }
  })
})
const candidates = computed(() => scope.value.filter(e => e.candidate))
const triggersOnly = ref(false)
const choices = computed(() => {
  if (triggersOnly.value) return scope.value.filter(e => e.trigger)
  return candidatesOnly.value ? candidates.value : scope.value
})
const event = computed(() => choices.value.find(e => e.event === focus.value) ?? choices.value.find(e => e.trigger) ?? choices.value.find(e => e.candidate) ?? choices.value[0])
const contribution = computed(() => base.value?.attribution.find(a => a.event === event.value?.event))
const at = computed(() => choices.value.findIndex(e => e === event.value))
const tone = (n: number | null) => !n ? '' : n > 0 ? 'ls-positive' : 'ls-negative'
const interval = (a: number, b: number) => signed(a) + ' 至 ' + signed(b) + ' 元'
const binary = (v: boolean | null) => v === null ? '资料不足' : v ? '是' : '否'
const prediction = computed(() => {
  const e = event.value
  if (!e?.candidate) return '未通过初筛'
  return e.trigger ? '有前兆' : '无前兆'
})

watch([band, all, candidatesOnly, triggersOnly], () => { focus.value = '' })
watch([band, all, candidatesOnly, triggersOnly, event, page], () => { reveal.value = false })

async function read(file?: File) {
  if (!file || busy.value) return
  busy.value = true
  report.value = undefined
  error.value = ''
  try {
    const next = await openPrecursor(file)
    page.value = expense.value = 0
    all.value = candidatesOnly.value = triggersOnly.value = reveal.value = false
    focus.value = ''
    band.value = 'recent'
    tier.value = 'standard'
    reference.value = 'I'
    report.value = next
  } catch {
    error.value = '文件核验失败。请在安全环境中使用本机生成、文件名含完整摘要的第七阶段原件。'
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
  <article class="leaders-study precursor-study">
    <header class="ls-row">
      <div>
        <span class="ls-kicker">第七阶段&emsp;/&emsp;A 股历史研究</span>
        <h1>主线修复前，哪些迹象值得提前行动？</h1>
      </div>
      <label v-if="!embedded" class="ls-upload">本机读取报告
        <input type="file" accept=".gz" :disabled="busy" @change="choose">
      </label>
    </header>
    <p v-if="busy" role="status">正在本机核对文件摘要、第 5 日信号和六本模拟账户…</p>
    <p v-else-if="error" role="alert" class="ls-alert">{{ error }}</p>
    <section v-else-if="!report" class="ls-card">
      <h2>从本机打开第七阶段研究文件</h2>
      <p>选择原始 <code>precursor-&lt;64 位摘要&gt;.json.gz</code> 文件，保留完整文件名，无需解压。数据仅在当前页面读取，不上传，刷新后需重新选择。</p>
      <ol class="pc-steps">
        <li><small>第 5 日 · 封存判断</small><h3>回调股转强，同行上涨家数也增多了吗？</h3></li>
        <li><small>第 6 日 · 模拟入场</small><h3>提前筛选比买入全部回调股更好吗？</h3></li>
        <li><small>第 10 日 · 复查</small><h3>能提前识别修复，也能赚到钱吗？</h3></li>
      </ol>
      <p>如果拿到的是已嵌入数据的离线 HTML，请直接用浏览器打开。报告含私人研究数据，请妥善保管。</p>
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
        <template v-if="page !== 1">
          <h2>{{ period.verdict.stop ? '停止本版盈利候选' : '证据不足' }} · {{ base.economics.spread > 0 ? '前兆筛选有账面增量' : '前兆筛选未增收' }}</h2>
          <div class="pc-metrics">
            <div><span>同日筛选净差 · P − I</span><strong>{{ signed(base.economics.spread, 2) }} 元</strong></div>
            <div><span>同额净差 · P − I</span><strong>{{ signed(base.equal.I.matched, 2) }} 元</strong></div>
            <div><span>早期前兆 P 净盈亏</span><strong>{{ signed(base.stats.P.profit, 2) }} 元</strong></div>
          </div>
          <p>第 6 日开盘，I 买全部初筛回调股，P 只买提前出现转强与广度改善的席位。两账沿用原分配，各从 30 万元起算，按标准交易费用、不提款和零新增开支比较。三项任一非正即停止。</p>
          <p v-if="base.equal.I.overlap">同额费用前收益差为 {{ signed(base.equal.I.matched + base.equal.I.fees - base.equal.I.A_fees, 2) }} 元，费用差贡献 {{ signed(base.equal.I.A_fees - base.equal.I.fees, 2) }} 元。共同本金占两账中较大累计投入的 {{ pct(base.equal.I.overlap) }}。</p>
          <p v-else>两账没有共同投入本金，无法比较同额费用前收益。</p>
        </template>
        <h2 v-else>先站在第 5 日收盘判断，再揭晓后续表现</h2>
      </section>
      <nav class="ls-switch" aria-label="研究主题">
        <button v-for="(name, i) in pages" :key="name" :aria-pressed="page === i" @click="page = i">{{ name }}</button>
      </nav>
      <div v-if="page < 2" class="ls-row">
        <div class="ls-switch" aria-label="研究范围">
          <button :aria-pressed="!all" @click="all = false">原分配</button>
          <button :aria-pressed="all" @click="all = true">全部机会</button>
        </div>
        <small>{{ scope.length }} 次机会 · {{ candidates.length }} 次通过初筛{{ all ? ' · 含未分配机会，账户不变' : '' }}</small>
      </div>


      <template v-if="page === 0">
        <section class="ls-card">
          <div class="ls-row">
            <h2>出现前兆后，行业修复率提高了吗？</h2>
            <b :class="tone(test.gap)">{{ pp(test.gap) }}</b>
          </div>
          <p>第 5 日行业分歧或退潮，原三席中回调的股票先入选。若有一席当天上涨并跑赢同行，且同行上涨家数较前一天增加，就记为有前兆。第 10 日再核对行业是否修复。</p>
          <div class="ls-grid ls-two">
            <div>
              <small>有前兆 · {{ test.positive }} 次可判定</small>
              <strong>修复率 {{ pct(test.yes) }}</strong>
              <div class="pc-track" aria-hidden="true"><i :style="{ width: pct(test.yes ?? 0) }" /></div>
              <span>{{ test.tp }} 次命中 · {{ test.fp }} 次误报</span>
            </div>
            <div>
              <small>无前兆 · {{ test.negative }} 次可判定</small>
              <strong>修复率 {{ pct(test.no) }}</strong>
              <div class="pc-track pc-base" aria-hidden="true"><i :style="{ width: pct(test.no ?? 0) }" /></div>
              <span>{{ test.fn }} 次漏报 · {{ test.tn }} 次正确排除</span>
            </div>
          </div>
          <p>按机会等权，基础修复率 {{ pct(test.base_rate) }}。在 {{ test.tp + test.fn }} 次实际修复中，提前识别 {{ test.tp }} 次，召回率 {{ pct(test.recall) }}。另有 {{ test.unknown }} 次第 10 日状态未知，未计入两组。</p>
          <div class="ls-after">
            <b>修复率差的 95% 区间 · {{ test.low === null || test.high === null ? '有效重抽不足，区间无法估计' : signed(test.low * 100, 2) + ' 至 ' + pp(test.high) }}</b>
            <span>每 4 个月一块，{{ money(test.defined) }} / 10,000 次重抽可比较。修复率差为有前兆减无前兆，以百分点计。</span>
            <span v-if="test.sparse" class="ls-alert">样本稀疏，至少一组少于 10 次或不足 4 个原入场月，不能据此认定有效。</span>
          </div>
          <details>
            <summary>按行业状态和回调席数分组，逐一剔除行业或年份</summary>
            <p>共 {{ test.paired_days.length }} 个原入场日同时有两组有效机会。横线表示无可比较数据。</p>
            <div class="ls-table">
              <table aria-label="分组和剔除检查">
                <thead><tr><th>条件</th><th>有前兆次数</th><th>无前兆次数</th><th>修复率差</th><th>样本稀疏</th></tr></thead>
                <tbody>
                  <tr v-for="r in checks" :key="r.by + r.value">
                    <td>{{ r.label }}</td><td>{{ r.positive }}</td><td>{{ r.negative }}</td>
                    <td>{{ pp(r.gap) }}</td><td>{{ r.sparse ? '是' : '否' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </details>
          <button class="ls-jump" @click="page = 1"><b>逐次复查</b>&emsp;先看第 5 日证据，再揭晓结果 →</button>
        </section>
        <section class="ls-card">
          <h2>判断对错，各给账户带来多少钱？</h2>
          <p>下表固定按原分配、标准费用汇总。命中只代表第 10 日行业修复，个股仍可能亏损。漏报时 P 留空，I 的盈亏能帮助衡量错过的机会。</p>
          <div class="ls-table">
            <table aria-label="修复判断与净盈亏">
              <thead><tr><th>事后分组</th><th>机会数</th><th>前兆 P / 元</th><th>初筛 I / 元</th><th>差额 P − I / 元</th></tr></thead>
              <tbody>
                <tr v-for="r in period.breakdown" :key="r.bucket">
                  <td>{{ outcomes[r.bucket] }}</td><td>{{ r.events }}</td>
                  <td>{{ signed(r.P, 2) }}</td><td>{{ signed(r.I, 2) }}</td>
                  <td :class="tone(r.selection)">{{ signed(r.selection, 2) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p>从原分配中第 6 日可行动的 {{ period.random.pool }} 席中随机抽取 {{ period.random.planned }} 席。{{ period.random.paths }} 次重跑得到 {{ period.random.unique }} 种组合，净盈亏中位数为 {{ signed(period.random.median, 2) }} 元。共有 {{ period.random.at_least }} 次达到或超过 P。组合可重叠，次数占比无法估计未来盈利概率。</p>
        </section>
      </template>

      <section v-else-if="page === 1" class="ls-card">
        <h2>按当时信息复查</h2>
        <div class="ls-row pc-checks">
          <label><input v-model="candidatesOnly" type="checkbox" :disabled="triggersOnly">只看初筛通过</label>
          <label><input v-model="triggersOnly" type="checkbox">只看有前兆</label>
        </div>
        <template v-if="event">
          <div class="ls-row">
            <select aria-label="选择事件" :value="event.event" @change="focus = ($event.target as HTMLSelectElement).value">
              <option v-for="e in choices" :key="e.event" :value="e.event">{{ e.signal }} · {{ e.name }} {{ e.etf }}</option>
            </select>
            <div class="ls-row">
              <button :disabled="at <= 0" @click="focus = choices[at - 1].event">上一次</button>
              <small>{{ at + 1 }} / {{ choices.length }}</small>
              <button :disabled="at + 1 >= choices.length" @click="focus = choices[at + 1].event">下一次</button>
            </div>
          </div>
          <ol class="pc-steps">
            <li><small>{{ event.signal }} · 行业确认</small><h3>{{ event.name }} · {{ reasons[event.admission] }}</h3></li>
            <li><small>{{ event.review ?? '未到期' }} · 第 5 日</small><h3>{{ states[event.regime] }} · {{ event.pulls }} 席回调</h3></li>
            <li><small>第 5 日收盘判断</small><h3>{{ prediction }}</h3></li>
          </ol>
          <p>前五日行业 ETF {{ pct(event.sector) }}，市场 510300 {{ pct(event.market) }}。剔除原三席后，同行有效 {{ event.valid }} / {{ event.eligible }} 只，至少需 {{ event.needed }} 只。</p>
          <div class="ls-grid">
            <div><small>第 4 → 5 日上涨家数</small><strong>{{ event.up4 }} → {{ event.up5 }}</strong></div>
            <div><small>广度改善</small><strong>{{ binary(event.improving) }}</strong></div>
            <div><small>第 5 日同行等权涨幅</small><strong>{{ pct(event.peer_day) }}</strong></div>
            <div><small>ETF 成交额 / 前四日均额</small><strong>{{ event.volume_ratio === null ? '—' : money(event.volume_ratio, 2) + ' 倍' }}</strong></div>
          </div>
          <div v-for="s in event.seats" :key="s.code" class="ls-picks">
            <b>{{ s.name }} <small>{{ s.code }}</small></b>
            <span><small>前五日 </small>{{ pct(s.first) }}</span>
            <span><small>第 5 日 </small>{{ pct(s.day) }}</span>
            <span :class="{ 'pc-signal': s.orders.includes('P') }">{{ s.orders.includes('P') ? 'P 计划买入' : s.orders.includes('I') ? '仅通过初筛' : '未入选' }}</span>
          </div>
          <p>个股当天须上涨且严格超过同行均值，同行上涨家数也须增加。成交额只用于辅助判断活跃度。计划买入受分配、名额与成交限制。</p>
          <button class="ls-jump" data-testid="reveal" :aria-expanded="reveal" @click="reveal = !reveal">
            <b>{{ reveal ? '收起后续结果' : '揭晓行业修复、股价和模拟成交' }}</b>
          </button>
          <div v-if="reveal" class="ls-after" data-testid="outcomes">
            <h3>{{ event.check ?? '未到期' }} · 第 10 日{{ event.confirmed === null ? '状态未知' : event.confirmed ? '确认修复' : '未确认修复' }} · {{ event.candidate ? outcomes[category(event)] : '不计入识别' }}</h3>
            <p>第 5 至 10 日行业 ETF 上涨，且剔除三席后的有效同行严格过半上涨才算修复。修复结果只会影响等修复账 S。</p>
            <h3>{{ event.start ?? '未到期' }} 第 6 日开盘起的复权涨幅</h3>
            <div class="ls-table">
              <table aria-label="逐席及同期对照涨幅">
                <thead><tr><th>标的</th><th>至第 11 日开盘</th><th>至第 21 日开盘</th></tr></thead>
                <tbody>
                  <tr v-for="s in event.seats" :key="s.code">
                    <td>{{ s.name }}{{ s.orders.includes('P') ? ' · P' : '' }}</td>
                    <td>{{ pct(s.change) }}</td><td>{{ pct(s.whole) }}</td>
                  </tr>
                  <tr><td>同行等权</td><td>{{ pct(event.peer_return) }}</td><td>{{ pct(event.whole_peer) }}</td></tr>
                  <tr><td>行业 ETF</td><td>{{ pct(event.sector_return) }}</td><td>{{ pct(event.whole_sector) }}</td></tr>
                  <tr><td>市场 510300</td><td>{{ pct(event.market_return) }}</td><td>{{ pct(event.whole_market) }}</td></tr>
                  <tr><td>回调席平均超额</td><td>{{ pp(event.relative) }}</td><td>{{ pp(event.whole_relative) }}</td></tr>
                </tbody>
              </table>
            </div>
            <small>横线表示资料不足或未到期。两个终点分别为 {{ event.late ?? '未到期' }} 和 {{ event.end ?? '未到期' }}。涨幅未扣费用，平均超额相对同行计算。</small>
            <template v-if="contribution">
              <h3>这次机会的标准账差额</h3>
              <span>前兆筛选 P − I 为 {{ signed(contribution.selection, 2) }} 元，初筛即买 I − S 为 {{ signed(contribution.timing, 2) }} 元，合计 P − S 为 {{ signed(contribution.total, 2) }} 元。</span>
              <div class="ls-table">
                <table aria-label="本次机会逐席净盈亏">
                  <thead><tr><th>净盈亏 / 元</th><th>前兆 P</th><th>初筛 I</th><th>等修复 S</th></tr></thead>
                  <tbody>
                    <tr v-for="s in event.seats" :key="s.code">
                      <td>{{ s.name }}</td>
                      <td v-for="b in ['P', 'I', 'S'] as const" :key="b">
                        {{ s.by_book[b] !== null ? signed(s.by_book[b], 2) : s.orders.includes(b) ? '未买入' : '无计划' }}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </template>
            <p v-else>该机会未获原分配，模拟账户未参与。</p>
          </div>
        </template>
        <p v-else>当前范围暂无符合条件的事件，可调整筛选范围。</p>
      </section>

      <template v-else-if="page === 2">
        <section class="ls-card">
          <div class="ls-row">
            <h2>提前筛选与不同入场方式比较</h2>
            <label>对照账户<select v-model="reference" aria-label="对照账户">
              <option v-for="b in books.slice(1)" :key="b" :value="b">{{ b }} · {{ labels[b] }}</option>
            </select></label>
          </div>
          <p>P {{ plans.P }}。{{ reference }} {{ plans[reference] }}。统一第 21 日开盘尝试卖出。</p>
          <LeadersChart :active="base.daily.P" :reference="base.daily[reference]" left="早期前兆" :right="labels[reference]" :pair="'P − ' + reference" />
          <div class="ls-grid">
            <div><small>实际净差</small><strong>{{ signed(matched.actual) }} 元</strong></div>
            <div><small>同额净差</small><strong>{{ signed(matched.matched) }} 元</strong></div>
            <div><small>未匹配项</small><strong>{{ signed(matched.unmatched) }} 元</strong></div>
            <div><small>共同本金占较大累计投入</small><strong>{{ pct(matched.overlap) }}</strong></div>
          </div>
          <div class="ls-after" data-testid="fee-bridge">
            <b v-if="matched.overlap">同额费用前收益差 {{ signed(matched.matched + matched.fees - matched.A_fees, 2) }} 元 · 费用差贡献 {{ signed(matched.A_fees - matched.fees, 2) }} 元</b>
            <b v-else>没有共同本金，无法比较费用前收益。</b>
            <span>交易费用合计，P 为 {{ money(matched.fees, 2) }} 元，{{ reference }} 为 {{ money(matched.A_fees, 2) }} 元。</span>
            <span>隔夜和日内分别按双方较小本金缩放收益，保留各自全额交易费用。共同本金占比以两账中较大的累计分段本金为分母。同额核算仍有行业和风险差异。</span>
          </div>
        </section>
        <section class="ls-card">
          <h2>六本独立账户 · 标准费用</h2>
          <div class="ls-table">
            <table aria-label="六账户标准费用比较">
              <thead><tr><th>账户</th><th>净盈亏 / 元</th><th>交易费 / 元</th><th>最大回撤</th><th>平均仓位</th><th>买入笔数</th></tr></thead>
              <tbody>
                <tr v-for="b in books" :key="b" :class="{ 'pc-highlight': b === 'P' || b === reference }">
                  <td>{{ b }} · {{ labels[b] }}</td>
                  <td :class="tone(base.stats[b].profit)">{{ signed(base.stats[b].profit, 2) }}</td>
                  <td>{{ money(base.stats[b].costs, 2) }}</td>
                  <td>{{ pct(base.stats[b].drawdown) }}</td>
                  <td>{{ pct(base.stats[b].mean_exposure) }}</td>
                  <td>{{ base.stats[b].buys }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p>与等待第 10 日确认的 S 相比，P 的净差为 {{ signed(base.equal.S.actual, 2) }} 元。其中，第 6 日初筛即买相对等待确认的 I − S 为 {{ signed(base.stats.I.profit - base.stats.S.profit, 2) }} 元，增加前兆筛选的 P − I 为 {{ signed(base.economics.spread, 2) }} 元。仅 P 与 I 是主比较。</p>
          <details><summary>查看六种入场规则</summary>
            <p v-for="b in books" :key="b">{{ b }} · {{ labels[b] }}&emsp;{{ plans[b] }}</p>
          </details>
        </section>
      </template>

      <template v-else>
        <section class="ls-card">
          <h2>扣除个人新增开支，P 比 I 多赚多少？</h2>
          <div class="ls-row">
            <label>账本情景<select v-model="tier" aria-label="账本情景">
              <option v-for="t in tiers" :key="t" :value="t">{{ titles[t] }}</option>
            </select></label>
            <label>个人开支<select v-model.number="expense" aria-label="个人开支">
              <option v-for="(c, i) in scenario.costs.slice(0, 8)" :key="i" :value="i">
                {{ c.upfront ? '首付 ' + c.upfront + ' 元 + ' : '' }}每月 {{ c.monthly }} 元
              </option>
            </select></label>
          </div>
          <div class="ls-grid">
            <div><small>新增开支前 · P − I</small><strong>{{ signed(scenario.economics.spread) }} 元</strong></div>
            <div><small>开支终值</small><strong>{{ money(cost.future) }} 元</strong></div>
            <div><small>扣开支后 · P − I</small><strong :class="tone(cost.edge)">{{ signed(cost.edge, 2) }} 元</strong></div>
            <div><small>滚动一年领先窗口</small><strong>{{ cost.wins }} / {{ scenario.windows.length }}</strong></div>
          </div>
          <p>按 {{ scenario.economics.months }} 个完整月计算，相对 I 新增的现金与时间折价合计 {{ money(cost.nominal) }} 元，按 I 表现折算到期末。个人实际开支和亏损上限仍未确定。</p>
          <div class="ls-table">
            <table aria-label="整月重抽区间">
              <thead><tr><th>重抽块长</th><th>扣开支后净差区间</th><th>同额净差区间 · 零新增开支</th></tr></thead>
              <tbody>
                <tr v-for="(x, i) in scenario.equal.I.intervals" :key="x.block">
                  <td>{{ x.block }} 个月</td>
                  <td>{{ interval(scenario.costs[expense + 8 * i].low, scenario.costs[expense + 8 * i].high) }}</td>
                  <td>{{ interval(x.low, x.high) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
        <section class="ls-card">
          <h2>本金 30 万元，每月提取 3 万元</h2>
          <p>沿用上方交易情景，另按滚动 12 个月重新起算。允许动用本金，不计个人新增开支。窗口相互重叠。</p>
          <div class="ls-grid ls-two">
            <div v-for="b in ['P', 'I'] as const" :key="b">
              <h3>{{ b }} · {{ labels[b] }}</h3>
              <small>全年提款缺口中位数</small>
              <strong>{{ money(scenario.payouts[b].median_gap, 2) }} 元</strong>
              <span>足额 {{ scenario.payouts[b].full }} / {{ scenario.windows.length }} 次，其中保住本金 {{ scenario.payouts[b].preserve }} 次</span>
            </div>
          </div>
        </section>
      </template>
      <footer>历史模拟 · 与第六阶段共用历史 · 独立前瞻样本为零 · 不用于实盘决策</footer>
    </template>
  </article>
</template>

<style scoped>
.precursor-study { overflow-wrap: anywhere }
.pc-metrics, .pc-steps { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px }
.pc-steps { padding: 0; margin: 0; list-style: none }
.pc-steps li { padding: 13px 15px; border-radius: 8px; background: var(--wash); border-left: 3px solid #93aec1 }
.pc-steps li:last-child { background: #e4f4f0; border-color: var(--brand) }
.pc-steps h3 { margin-top: 4px }
.pc-highlight { background: #edf7f5 }
.pc-track { height: 9px; border-radius: 5px; overflow: hidden; background: #dce7ec; margin: 5px 0 }
.pc-track i { display: block; height: 100%; background: var(--brand) }
.pc-track.pc-base i { background: #54728c }
.pc-signal { color: var(--brand); background: #e0f4f0; padding: 4px 8px; border-radius: 5px }
.pc-checks { justify-content: flex-start; gap: 16px }
.pc-checks label { display: flex; gap: 3px; align-items: center }
.precursor-study input[type=checkbox] { accent-color: var(--brand) }
.precursor-study button:disabled { cursor: default; opacity: .45 }
.precursor-study .ls-row > select { margin: 0 }
@media(max-width:760px) {
  .pc-metrics, .pc-steps { grid-template-columns: 1fr; gap: 8px }
  .pc-metrics > div { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; flex-wrap: wrap }
  .pc-steps li { padding: 9px 12px }
  .precursor-study .ls-row label:has(input[type=checkbox]) { display: flex; align-items: center }
}
</style>
