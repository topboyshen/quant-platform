<script setup lang="ts">
import { computed, onMounted, ref, shallowRef, watch } from 'vue'
import type { Band } from './industry'
import { money, pct, pp, reasons, signed } from './leaders'
import LeadersChart from './LeadersChart.vue'
import { states } from './rotation'
import { books, labels, openRestart, plans, tiers, titles, type Reference, type Report, type Tier } from './restart'
import './leaders.css'

const props = defineProps<{ embedded?: File }>()
const report = shallowRef<Report>()
const busy = ref(false), error = ref('')
const pages = ['识别结果', '事件复查', '账户比较', '开支与提款']
const page = ref(0), band = ref<Band>('recent'), all = ref(false)
const reference = ref<Reference>('W'), tier = ref<Tier>('standard'), expense = ref(0)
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
const choices = computed(() => candidatesOnly.value ? candidates.value : scope.value)
const event = computed(() => choices.value.find(e => e.event === focus.value) ?? candidates.value[0] ?? choices.value[0])
const contribution = computed(() => base.value?.attribution.find(a => a.event === event.value?.event))
const at = computed(() => choices.value.findIndex(e => e === event.value))
const tone = (n: number | null) => !n ? '' : n > 0 ? 'ls-positive' : 'ls-negative'
const interval = (a: number, b: number) => signed(a) + ' 至 ' + signed(b) + ' 元'
const trigger = computed(() => {
  const e = event.value
  if (!e?.candidate) return '未通过初筛'
  if (e.confirmed === null) return '修复状态未知'
  return e.confirmed ? '确认修复' : '未确认修复'
})

watch([band, all, candidatesOnly], () => { focus.value = '' })
watch([band, all, candidatesOnly, event, page], () => { reveal.value = false })

async function read(file?: File) {
  if (!file || busy.value) return
  busy.value = true
  report.value = undefined
  error.value = ''
  try {
    const next = await openRestart(file)
    page.value = expense.value = 0
    all.value = candidatesOnly.value = reveal.value = false
    focus.value = ''
    band.value = 'recent'
    tier.value = 'standard'
    reference.value = 'W'
    report.value = next
  } catch {
    error.value = '文件核验失败。请在安全环境中使用本机生成、文件名含完整摘要的第六阶段原件。'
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
  <article class="leaders-study restart-study">
    <header class="ls-row">
      <div>
        <span class="ls-kicker">第六阶段&emsp;/&emsp;A 股历史研究</span>
        <h1>主线二次启动，等修复再买有用吗？</h1>
      </div>
      <label v-if="!embedded" class="ls-upload">本机读取报告
        <input type="file" accept=".gz" :disabled="busy" @change="choose">
      </label>
    </header>
    <p v-if="busy" role="status">正在本机核对文件摘要、行业修复判断和六本模拟账户…</p>
    <p v-else-if="error" role="alert" class="ls-alert">{{ error }}</p>
    <section v-else-if="!report" class="ls-card">
      <h2>从本机打开第六阶段研究文件</h2>
      <p>选择原始 <code>restart-&lt;64 位摘要&gt;.json.gz</code> 文件，保留完整文件名，无需解压。数据仅在当前页面读取，不上传，刷新后需重新选择。</p>
      <ol class="rs-steps">
        <li><small>第 5 日 · 初筛</small><h3>分歧或退潮中，谁回调了？</h3></li>
        <li><small>第 10 日 · 复查</small><h3>行业和多数同行是否同涨？</h3></li>
        <li><small>第 11 至 21 日 · 验证</small><h3>等到修复能多赚多少？</h3></li>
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
        <h2>{{ period.verdict.stop ? '停止本版盈利候选' : '证据不足' }} · {{ base.economics.spread > 0 ? '等修复有账面增量' : '等修复未增收' }}</h2>
        <div class="rs-metrics">
          <div><span>同日入场差额 · S − W</span><strong>{{ signed(base.economics.spread, 2) }} 元</strong></div>
          <div><span>拉齐隔夜和日内本金后</span><strong>{{ signed(base.equal.W.matched, 2) }} 元</strong></div>
          <div><span>等修复账户 S 净盈亏</span><strong>{{ signed(base.stats.S.profit, 2) }} 元</strong></div>
        </div>
        <p>两账都等到第 11 日开盘。W 买全部初筛通过的回调股，S 只买行业已修复的。上方固定按原分配、本金 30 万元、标准交易费用、零新增开支计算，全程不提款。三项任一非正即停止。</p>
        <p v-if="base.equal.W.overlap">同额净差由两部分组成。费用前的收益差为 {{ signed(base.equal.W.matched + base.equal.W.fees - base.equal.W.A_fees, 2) }} 元，交易费用差对 S 的贡献为 {{ signed(base.equal.W.A_fees - base.equal.W.fees, 2) }} 元。共同本金占比 {{ pct(base.equal.W.overlap) }}。</p>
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
            <h2>确认修复后，回调股更能跑赢同行吗？</h2>
            <b :class="tone(test.gap)">{{ pp(test.gap) }}</b>
          </div>
          <p>第 5 日行业分歧或退潮，只看原三席中下跌的股票。到第 10 日，行业 ETF 较第 5 日上涨，且剔除三席后严格过半同行上涨，记为修复。至少 5 只同行且覆盖 80%，资料不足的机会单列。</p>
          <div class="ls-grid ls-two">
            <div>
              <small>确认修复 · {{ test.confirmed }} 次有效机会</small>
              <strong :class="tone(test.yes)">{{ pp(test.yes) }}</strong>
              <span>回调股相对同行的平均涨幅差</span>
            </div>
            <div>
              <small>未确认修复 · {{ test.unconfirmed }} 次有效机会</small>
              <strong :class="tone(test.no)">{{ pp(test.no) }}</strong>
              <span>回调股相对同行的平均涨幅差</span>
            </div>
          </div>
          <div class="ls-after">
            <b>确认减未确认 · {{ test.low === null || test.high === null ? '有效重抽不足，区间无法估计' : signed(test.low * 100, 2) + ' 至 ' + pp(test.high) }}</b>
            <span>每 4 个月一块，{{ money(test.defined) }} / 10,000 次重抽可比较。{{ test.unknown }} 次初筛机会修复状态未知，未并入未确认组。</span>
            <span v-if="test.sparse" class="ls-alert">样本稀疏，至少一组少于 10 次或不足 4 个入场月，不能据此认定有效。</span>
          </div>
          <p>统一比较第 11 日开盘至第 21 日开盘的复权涨幅，先在每次机会内等权，再按机会等权。这里衡量相对表现，账户页另计实际模拟成交和费用。</p>
          <details>
            <summary>按退潮、分歧和回调席数拆分，逐一剔除行业或年份</summary>
            <p>两组同日有有效机会的原入场日共 {{ test.paired_days.length }} 天。三席均回调这一分组源自第五阶段观察，缺少独立验证。横线表示无可比较数据。</p>
            <div class="ls-table">
              <table aria-label="分组和剔除检查">
                <thead><tr><th>条件</th><th>确认次数</th><th>未确认次数</th><th>同行超额差</th><th>样本稀疏</th></tr></thead>
                <tbody>
                  <tr v-for="r in checks" :key="r.by + r.value">
                    <td>{{ r.label }}</td><td>{{ r.confirmed }}</td><td>{{ r.unconfirmed }}</td>
                    <td>{{ pp(r.gap) }}</td><td>{{ r.sparse ? '是' : '否' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </details>
          <button class="ls-jump" @click="page = 1"><b>逐次复查</b>&emsp;先看判断，再揭晓后续结果 →</button>
        </section>
        <section class="ls-card">
          <h2>随机选择同样多的回调席位，会怎样？</h2>
          <p>从原分配中第 11 日可行动的 {{ period.random.pool }} 席中随机抽取 {{ period.random.planned }} 席。{{ period.random.paths }} 次重跑得到 {{ period.random.unique }} 种组合，净盈亏中位数为 {{ signed(period.random.median, 2) }} 元。共有 {{ period.random.at_least }} 次达到或超过 S。组合可以重叠，次数占比无法估计未来盈利概率。</p>
        </section>
      </template>

      <section v-else-if="page === 1" class="ls-card">
        <div class="ls-row">
          <h2>按当时信息复查</h2>
          <label><input v-model="candidatesOnly" type="checkbox">只看初筛通过</label>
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
          <ol class="rs-steps">
            <li><small>{{ event.signal }} · 行业确认</small><h3>{{ event.name }} · {{ reasons[event.admission] }}</h3></li>
            <li><small>{{ event.review ?? '未到期' }} · 第 5 日</small><h3>{{ states[event.regime] }} · {{ event.pulls }} 席回调</h3></li>
            <li><small>{{ event.check ?? '未到期' }} · 第 10 日</small><h3>{{ trigger }}</h3></li>
          </ol>
          <p>后五日行业 ETF {{ pct(event.sector) }}，市场 510300 {{ pct(event.market) }}。同行 {{ event.up }} 涨 / {{ event.down }} 跌，有效 {{ event.valid }} / {{ event.eligible }} 只，至少需 {{ event.needed }} 只。行业 ETF 成交额为前五日的 {{ event.volume_ratio === null ? '未知比例' : money(event.volume_ratio, 2) + ' 倍' }}，仅反映活跃度。</p>
          <div v-for="s in event.seats" :key="s.code" class="ls-picks">
            <b>{{ s.name }} <small>{{ s.code }}</small></b>
            <span><small>前五日 </small>{{ pct(s.first) }}</span>
            <span><small>后五日 </small>{{ pct(s.second) }}</span>
            <span><small>计划账户 </small>{{ s.orders.join(' · ') }}</span>
          </div>
          <p>计划仅按当时信号列出，实际模拟买入还受原分配、名额和成交限制。字母对应关系可在账户比较页查看。</p>
          <button class="ls-jump" data-testid="reveal" :aria-expanded="reveal" @click="reveal = !reveal">
            <b>{{ reveal ? '收起后续结果' : '揭晓后续 10 日与模拟成交' }}</b>
          </button>
          <div v-if="reveal" class="ls-after" data-testid="outcomes">
            <h3>{{ event.start ?? '未到期' }} 至 {{ event.end ?? '未到期' }} · 开盘到开盘</h3>
            <span>回调股同行超额 {{ pp(event.relative) }}</span>
            <p>同行 {{ pct(event.peer_return) }}（有效 {{ event.peer_n }} 只） · 行业 {{ pct(event.sector_return) }} · 市场 {{ pct(event.market_return) }}</p>
            <div v-for="s in event.seats" :key="s.code" class="ls-picks">
              <b>{{ s.name }}<small v-if="s.pullback && s.recovered !== null"> {{ s.recovered ? '已' : '未' }}收复确认价</small></b>
              <span><small>涨幅 </small>{{ pct(s.change) }}</span>
              <span><small>相对同行 </small>{{ pp(s.relative) }}</span>
              <span><small>标准 S </small>{{ s.net === null ? '未买入' : signed(s.net, 2) + ' 元' }}</span>
            </div>
            <template v-if="contribution">
              <h3>这次机会的标准账差额</h3>
              <span>修复筛选 S − W 为 {{ signed(contribution.selection, 2) }} 元，等候入场 W − I 为 {{ signed(contribution.waiting, 2) }} 元，合计 S − I 为 {{ signed(contribution.total, 2) }} 元。</span>
              <div class="ls-table">
                <table aria-label="本次机会逐席净盈亏">
                  <thead><tr><th>净盈亏 / 元</th><th>等修复 S</th><th>同日等待 W</th><th>立即参与 I</th></tr></thead>
                  <tbody>
                    <tr v-for="s in event.seats" :key="s.code">
                      <td>{{ s.name }}</td>
                      <td v-for="b in ['S', 'W', 'I'] as const" :key="b">
                        {{ s.by_book[b] !== null ? signed(s.by_book[b], 2) : s.orders.includes(b) ? '未买入' : '无计划' }}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </template>
            <p v-else>该机会未获原分配，模拟账户未参与。</p>
            <small>缺价或未到期用横线表示。S 净盈亏按实际模拟持有期计算，可能与固定端点涨幅不同。</small>
          </div>
        </template>
        <p v-else>当前范围暂无符合条件的事件，可调整筛选范围。</p>
      </section>

      <template v-else-if="page === 2">
        <section class="ls-card">
          <div class="ls-row">
            <h2>等修复与不同入场方式比较</h2>
            <label>对照账户<select v-model="reference" aria-label="对照账户">
              <option v-for="b in books.slice(1)" :key="b" :value="b">{{ b }} · {{ labels[b] }}</option>
            </select></label>
          </div>
          <p>S {{ plans.S }}。{{ reference }} {{ plans[reference] }}。统一第 21 日开盘尝试卖出。</p>
          <LeadersChart :active="base.daily.S" :reference="base.daily[reference]" left="等修复" :right="labels[reference]" :pair="'S − ' + reference" />
          <div class="ls-grid">
            <div><small>实际净差</small><strong>{{ signed(matched.actual) }} 元</strong></div>
            <div><small>同额净差</small><strong>{{ signed(matched.matched) }} 元</strong></div>
            <div><small>未匹配项</small><strong>{{ signed(matched.unmatched) }} 元</strong></div>
            <div><small>共同本金占比</small><strong>{{ pct(matched.overlap) }}</strong></div>
          </div>
          <div class="ls-after" data-testid="fee-bridge">
            <b v-if="matched.overlap">同额费用前收益差 {{ signed(matched.matched + matched.fees - matched.A_fees, 2) }} 元 · 费用差贡献 {{ signed(matched.A_fees - matched.fees, 2) }} 元</b>
            <b v-else>没有共同本金，无法比较费用前收益。</b>
            <span>交易费用合计，S 为 {{ money(matched.fees, 2) }} 元，{{ reference }} 为 {{ money(matched.A_fees, 2) }} 元。</span>
            <span>隔夜和日内分别按双方较小本金缩放收益，保留各自全额交易费用。同额核算仍有行业和风险差异。</span>
          </div>
        </section>
        <section class="ls-card">
          <h2>六本独立账户 · 标准费用</h2>
          <div class="ls-table">
            <table aria-label="六账户标准费用比较">
              <thead><tr><th>账户</th><th>净盈亏 / 元</th><th>交易费 / 元</th><th>最大回撤</th><th>平均仓位</th><th>买入笔数</th></tr></thead>
              <tbody>
                <tr v-for="b in books" :key="b" :class="{ 'rs-highlight': b === 'S' || b === reference }">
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
          <p>S 相对立即入场 I 的 {{ signed(base.equal.I.actual, 2) }} 元差额中，等到第 11 日带来 {{ signed(base.stats.W.profit - base.stats.I.profit, 2) }} 元，增加修复筛选带来 {{ signed(base.economics.spread, 2) }} 元。仅 S 与 W 是主比较。</p>
          <details><summary>查看六种入场规则</summary>
            <p v-for="b in books" :key="b">{{ b }} · {{ labels[b] }}&emsp;{{ plans[b] }}</p>
          </details>
        </section>
      </template>

      <template v-else>
        <section class="ls-card">
          <h2>扣除个人新增开支，S 比 W 多赚多少？</h2>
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
            <div><small>新增开支前 · S − W</small><strong>{{ signed(scenario.economics.spread) }} 元</strong></div>
            <div><small>开支终值</small><strong>{{ money(cost.future) }} 元</strong></div>
            <div><small>扣开支后 · S − W</small><strong :class="tone(cost.edge)">{{ signed(cost.edge, 2) }} 元</strong></div>
            <div><small>滚动一年领先窗口</small><strong>{{ cost.wins }} / {{ scenario.windows.length }}</strong></div>
          </div>
          <p>按 {{ scenario.economics.months }} 个完整月计算，相对 W 新增的现金与时间折价合计 {{ money(cost.nominal) }} 元，按 W 表现折算到期末。个人实际开支和亏损上限仍未确定。</p>
          <div class="ls-table">
            <table aria-label="整月重抽区间">
              <thead><tr><th>重抽块长</th><th>扣开支后净差区间</th><th>同额净差区间 · 零新增开支</th></tr></thead>
              <tbody>
                <tr v-for="(x, i) in scenario.equal.W.intervals" :key="x.block">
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
            <div v-for="b in ['S', 'W'] as const" :key="b">
              <h3>{{ b }} · {{ labels[b] }}</h3>
              <small>全年提款缺口中位数</small>
              <strong>{{ money(scenario.payouts[b].median_gap, 2) }} 元</strong>
              <span>足额 {{ scenario.payouts[b].full }} / {{ scenario.windows.length }} 次，其中保住本金 {{ scenario.payouts[b].preserve }} 次</span>
            </div>
          </div>
        </section>
      </template>
      <footer>历史模拟 · 沿用第五阶段样本 · 独立前瞻样本为零 · 不用于实盘决策</footer>
    </template>
  </article>
</template>

<style scoped>
.restart-study { overflow-wrap: anywhere }
.rs-metrics, .rs-steps { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px }
.rs-steps { padding: 0; margin: 0; list-style: none }
.rs-steps li { padding: 13px 15px; border-radius: 8px; background: var(--wash); border-left: 3px solid #93aec1 }
.rs-steps li:last-child { background: #e4f4f0; border-color: var(--brand) }
.rs-steps h3 { margin-top: 4px }
.rs-highlight { background: #edf7f5 }
.restart-study input[type=checkbox] { accent-color: var(--brand) }
.restart-study button:disabled { cursor: default; opacity: .45 }
.restart-study .ls-row > select { margin: 0 }
@media(max-width:760px) {
  .rs-metrics, .rs-steps { grid-template-columns: 1fr; gap: 8px }
  .rs-metrics > div { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; flex-wrap: wrap }
  .rs-steps li { padding: 9px 12px }
  .restart-study .ls-row label:has(input[type=checkbox]) { display: flex; align-items: center }
}
</style>
