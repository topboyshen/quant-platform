<script setup lang="ts">
import { computed, onMounted, ref, shallowRef, watch } from 'vue'
import type { Band } from './industry'
import { money, pct, pp, reasons, signed } from './leaders'
import LeadersChart from './LeadersChart.vue'
import { states } from './rotation'
import { books, labels, names, openRelay, plans, switchStates, tiers, titles, type Reference, type Report, type Seat, type Tier } from './relay'
import './leaders.css'

const props = defineProps<{ embedded?: File }>()
const report = shallowRef<Report>()
const busy = ref(false), error = ref('')
const pages = ['接力结果', '事件复查', '账户比较', '开支与提款']
const page = ref(0), band = ref<Band>('recent'), all = ref(false)
const reference = ref<Reference | 'switch'>('O'), tier = ref<Tier>('standard'), expense = ref(0)
const focus = ref(''), reveal = ref(false), switchesOnly = ref(false)
const period = computed(() => report.value?.bands[band.value])
const base = computed(() => period.value?.cases.standard)

const left = computed(() => reference.value === 'switch' ? 'D' : 'H')
const right = computed(() => reference.value === 'switch' ? 'K' : reference.value)
const matched = computed(() => reference.value === 'switch' ? base.value?.switch_equal : base.value?.equal[reference.value])
const scenario = computed(() => period.value?.cases[tier.value])
const cost = computed(() => scenario.value?.costs[expense.value])
const test = computed(() => all.value ? period.value?.all_test : period.value?.test)
const scope = computed(() => period.value?.events.filter(e => all.value || e.admission === 'admitted') ?? [])
const groups = computed(() => test.value?.roles.map(g => ({ ...g, share: test.value![`${g.role}_share`] })))
const checks = computed(() => period.value?.robustness.filter(r => r.scope === (all.value ? 'all' : 'admitted')).map(r => {
  const tags: Record<string, string> = { ...states, yes: '符合第七阶段初筛', no: '未通过初筛' }
  let label = tags[r.value]
  if (r.by === 'exclude_group') label = '剔除 ' + scope.value.find(e => e.group === r.value)?.name
  if (r.by === 'exclude_year') label = '剔除 ' + r.value + ' 年'
  return { ...r, label }
}))
const allocated = computed(() => period.value?.events.filter(e => e.admission === 'admitted') ?? [])
const switches = computed(() => allocated.value.reduce((n, e) => n + e.swaps, 0))
const exits = computed(() => allocated.value.reduce((n, e) => n + e.exits, 0))
const choices = computed(() => scope.value.filter(e => !switchesOnly.value || e.trigger))
const event = computed(() => choices.value.find(e => e.event === focus.value) ?? choices.value.find(e => e.trigger) ?? choices.value[0])
const seats = computed(() => [...event.value?.seats ?? []].sort((a, b) => a.rank - b.rank))
const seatsByCode = computed(() => new Map(seats.value.map(s => [s.code, s])))
const seat = (code: string) => seatsByCode.value.get(code)!
const pairs = computed(() => event.value?.pairs.map(p => [seat(p.out), seat(p.into)]) ?? [])
const inPlan = computed(() => seats.value.filter(s => event.value?.orders.O.includes(s.code) || event.value?.orders.H.includes(s.code)))
const day7 = computed(() => {
  const days = base.value?.daily.D
  return days && event.value ? days[days.findIndex(d => d.day === event.value!.entry) + 6]?.day : undefined
})
function bookResult(s: Seat, b: 'D' | 'K' | 'H' | 'O') {
  if (s.by_book[b] !== null) return signed(s.by_book[b], 2)
  if (b === 'D' && event.value?.pairs.some(p => p.into === s.code)) return '未换入'
  return event.value?.orders[b].includes(s.code) ? '未买入' : '无计划'
}
const settlement = computed(() => base.value?.switches.filter(s => s.event === event.value?.event) ?? [])
const contribution = computed(() => base.value?.attribution.find(a => a.event === event.value?.event))
const at = computed(() => choices.value.findIndex(e => e === event.value))
const tone = (n: number | null) => !n ? '' : n > 0 ? 'ls-positive' : 'ls-negative'
const interval = (a: number, b: number) => signed(a, 2) + ' 至 ' + signed(b, 2) + ' 元'
watch([band, all, switchesOnly], () => { focus.value = '' })
watch([band, all, switchesOnly, event, page], () => { reveal.value = false })

async function read(file?: File) {
  if (!file || busy.value) return
  busy.value = true
  report.value = undefined
  error.value = ''
  try {
    const next = await openRelay(file)
    page.value = expense.value = 0
    all.value = switchesOnly.value = reveal.value = false
    focus.value = ''
    band.value = 'recent'
    tier.value = 'standard'
    reference.value = 'O'
    report.value = next
  } catch {
    error.value = '文件核验失败。请选择本机生成、文件名含完整摘要的第八阶段原件。'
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
  <article class="leaders-study relay-study">
    <header class="ls-row">
      <div>
        <span class="ls-kicker">第八阶段&emsp;/&emsp;A 股历史研究</span>
        <h1>主线内部的资金接力与领涨股切换</h1>
      </div>
      <label v-if="!embedded" class="ls-upload">本机读取报告
        <input type="file" accept=".gz" :disabled="busy" @change="choose">
      </label>
    </header>
    <p v-if="busy" role="status">正在本机核对文件摘要、成交份额和模拟账户…</p>
    <p v-else-if="error" role="alert" class="ls-alert">{{ error }}</p>
    <section v-else-if="!report" class="ls-card">
      <h2>从本机打开第八阶段研究文件</h2>
      <p>选择原始 <code>relay-&lt;64 位摘要&gt;.json.gz</code> 文件。保留完整文件名，无需解压。数据仅在当前页面读取，不上传。刷新后需重新选择。</p>
      <ol class="relay-steps">
        <li><small>01 · 固定范围</small><h3>按行业确认前的涨幅固定原三席</h3></li>
        <li><small>02 · 观察接力</small><h3>比较五日涨幅与成交额份额变化</h3></li>
        <li><small>03 · 复查收益</small><h3>核对切换后的表现与成本</h3></li>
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
        <template v-if="page !== 1">
          <h2>{{ period.verdict.stop ? '停止本版盈利候选' : '证据不足' }} · {{ base.economics.spread > 0 ? '接力名单在本段历史中领先' : '接力名单未能跑赢原三席' }}</h2>
          <div class="relay-metrics">
            <div><span>新资金净差 · H − O</span><strong>{{ signed(base.economics.spread, 2) }} 元</strong></div>
            <div><span>同额净差 · H − O</span><strong>{{ signed(base.equal.O.matched, 2) }} 元</strong></div>
            <div><span>原有持仓换股净差 · D − K</span><strong>{{ signed(base.switch_equal.actual, 2) }} 元</strong></div>
          </div>
          <p>按第 6 日开盘入场，接力名单 H 期末净盈亏 {{ signed(base.stats.H.profit, 2) }} 元，原三席 O 为 {{ signed(base.stats.O.profit, 2) }} 元。另从第 1 日已有持仓出发，比较中途换股 D 与持有到期 K。各账本金 30 万元，标准费用，不提款，新增个人开支按零计算。</p>
        </template>
        <h2 v-else>用第 5 日收盘时的信息判断该换谁</h2>
      </section>
      <nav class="ls-switch" aria-label="研究主题">
        <button v-for="(name, i) in pages" :key="name" :aria-pressed="page === i" @click="page = i">{{ name }}</button>
      </nav>
      <div v-if="page < 2" class="ls-row">
        <div class="ls-switch" aria-label="研究范围">
          <button :aria-pressed="!all" @click="all = false">原分配</button>
          <button :aria-pressed="all" @click="all = true">全部机会</button>
        </div>
        <small>{{ scope.length }} 次机会 · {{ test.ready }} 次可重排 · {{ test.triggered }} 次计划换股{{ all ? ' · 含未获配机会，账户不变' : '' }}</small>
      </div>

      <template v-if="page === 0">
        <section class="ls-card">
          <div class="ls-row">
            <h2>接力股跑赢了被换下的股票吗？</h2>
            <b :class="tone(test.gap)">{{ pp(test.gap) }}</b>
          </div>
          <p>行业确认后第 5 日，在涨幅前三中找出上涨且成交份额增加的新面孔，匹配原三席中跌出前三且份额下降的股票。成交额份额仅反映相对交易活跃度，无法识别净流入、交易者身份或跨股资金流向。</p>
          <div class="ls-grid">
            <div><small>计划换股</small><strong>{{ test.pairs }} 对</strong><span>{{ test.triggered }} 次机会涉及换股</span></div>
            <div><small>第 6 → 21 日平均差</small><strong>{{ pp(test.gap) }}</strong><span>{{ test.wins }} / {{ test.n }} 次领先 · {{ pct(test.win_rate) }}</span></div>
            <div><small>第 6 → 21 日中位差</small><strong>{{ pp(test.median) }}</strong><span>覆盖 {{ test.months }} 个原入场月</span></div>
            <div><small>第 6 → 11 日平均差</small><strong>{{ pp(test.short) }}</strong><span>{{ test.short_n }} 次可比较</span></div>
          </div>
          <div class="ls-after">
            <b>第 6 → 21 日平均差的 95% 区间 · {{ test.low === null || test.high === null ? '有效重抽不足' : signed(test.low * 100, 2) + ' 至 ' + pp(test.high) }}</b>
            <span>按原第 1 日入场月，每四个月一块，{{ money(test.defined) }} / 10,000 次重抽可比较。</span>
            <span v-if="test.sparse" class="ls-alert">样本稀疏，有效机会少于 10 次或少于 4 个原入场月。</span>
          </div>
          <p>用复权开盘涨幅计算，未扣费用。每次先平均所有配对的换入减换出差，再让各次机会等权。任一配对缺价，该次机会不计入对应窗口。价格差与账户净差分开核对。</p>
          <details>
            <summary>按行业状态和原初筛分组，逐年、逐行业剔除</summary>
            <div class="ls-table">
              <table aria-label="分组和剔除检查">
                <thead><tr><th>条件</th><th>计划换股次数</th><th>有效次数</th><th>领先次数</th><th>第 6 → 21 日差</th><th>第 6 → 11 日差</th><th>样本稀疏</th></tr></thead>
                <tbody>
                  <tr v-for="r in checks" :key="r.by + r.value">
                    <td>{{ r.label }}</td><td>{{ r.triggered }}</td><td>{{ r.n }}</td><td>{{ r.wins }}</td>
                    <td>{{ pp(r.gap) }}</td><td>{{ pp(r.short) }}</td><td>{{ r.sparse ? '是' : '否' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </details>
          <button class="ls-jump" @click="page = 1"><b>逐次复查</b>&emsp;查看原股和候补的涨幅、成交份额与换股理由 →</button>
        </section>

        <section class="ls-card">
          <h2>第 6 至 21 日的涨幅第一名来自哪一组？</h2>
          <p>按行业确认前第 20 个交易日至前第 5 个交易日的涨幅分组。前三名为原三席，前半区其余股票为新锐组，后半区为补涨候选。组别仅反映原排名。第一名是事后结果，候选较多的组也更容易出现第一名。</p>
          <div class="relay-roles">
            <div v-for="g in groups" :key="g.role">
              <h3>{{ names[g.role] }}</h3>
              <strong>{{ g.winners }} / {{ test.winners }} 次</strong>
              <small>第一名占比&emsp;{{ pct(g.share) }}</small>
              <div class="relay-bar" aria-hidden="true"><i :style="{ width: pct(g.share ?? 0) }" /></div>
              <small>平均席位占比&emsp;{{ pct(g.base) }}</small>
              <div class="relay-bar relay-base" aria-hidden="true"><i :style="{ width: pct(g.base ?? 0) }" /></div>
              <small>累计 {{ money(g.count) }} 次个股观察</small>
            </div>
          </div>
          <div class="ls-table">
            <table aria-label="原始角色的后续涨幅">
              <thead><tr><th>初始组别</th><th>第 6 → 21 日</th><th>相对全池</th><th>组涨幅为正</th><th>第 6 → 11 日</th><th>相对全池</th><th>短窗次数</th></tr></thead>
              <tbody>
                <tr v-for="g in groups" :key="g.role">
                  <td>{{ names[g.role] }}</td><td>{{ pct(g.mean) }}</td><td>{{ pp(g.relative) }}</td><td>{{ g.positive }} / {{ g.n }}</td>
                  <td>{{ pct(g.short) }}</td><td>{{ pp(g.short_relative) }}</td><td>{{ g.short_n }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p>只统计可重排且窗口两端有效股票达到覆盖门槛、三组均有有效价格的机会。先对组内个股等权，再按机会等权。同涨幅按代码升序。横线表示无法计算。</p>
        </section>
      </template>

      <section v-else-if="page === 1" class="ls-card">
        <div class="ls-row">
          <h2>当时的换股计划</h2>
          <label><input v-model="switchesOnly" type="checkbox">只看计划换股</label>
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
          <ol class="relay-steps">
            <li><small>{{ event.signal }} · 行业确认</small><h3>{{ event.name }} · {{ reasons[event.admission] }}</h3></li>
            <li><small>{{ event.entry }} · 第 1 日</small><h3>{{ event.admission === 'admitted' ? 'D 与 K 尝试买原三席' : '未获配，仅观察' }}</h3></li>
            <li><small>{{ event.review ?? '未到期' }} · 第 5 日</small><h3>{{ states[event.regime] }} · {{ !event.ready ? '沿用原三席' : event.trigger ? '计划替换 ' + event.pairs.length + ' 席' : '没有配对' }}</h3></li>
          </ol>
          <p>原名单 {{ event.eligible }} 只，连续十日资料有效 {{ event.valid }} 只，至少需 {{ event.needed }} 只，且原三席全部有效、补涨组至少 3 只有效。{{ event.ready ? '本次可以重排。' : '证据不足，H、M、N、L 都保留原三席。' }}</p>
          <h3>原三席与第 5 日接力名单</h3>
          <div class="relay-roster">
            <div v-for="(c, i) in event.orders.O" :key="c" :class="{ 'relay-highlight': c !== event.orders.H[i] }">
              <small>第 {{ i + 1 }} 席 · {{ c === event.orders.H[i] ? '保留' : '计划替换' }}</small>
              <b>{{ seat(c).name }} {{ c === event.orders.H[i] ? '' : '→ ' + seat(event.orders.H[i]).name }}</b>
            </div>
          </div>
          <template v-if="pairs.length">
            <h3>为什么换股？</h3>
            <div v-for="(pair, i) in pairs" :key="pair[0].code" class="relay-pair">
              <div v-for="(s, j) in pair" :key="s.code">
                <small>{{ j ? '换入' : '换出' }} · {{ names[s.role] }} · {{ s.code }}</small>
                <b>{{ s.name }}</b>
                <span>排名 {{ s.rank }} → {{ s.place }}&emsp;五日涨幅 {{ pct(s.rise) }}</span>
                <span>份额 {{ pct(s.pre) }} → {{ pct(s.post) }}</span>
                <b :class="tone(s.post! - s.pre!)">{{ pp(s.post! - s.pre!) }}</b>
              </div>
              <small>第 {{ i + 1 }} 对</small>
            </div>
          </template>
          <p>按涨幅从高到低找出前三名中上涨、份额增加的非原三席，再由弱到强匹配跌出前三且份额下降的原股。候补须严格跑赢原股，同涨幅按代码升序排列，失效的配对不补位。</p>
          <details :key="event.event">
            <summary>查看完整候选池和八套初始买入计划</summary>
            <p>份额分母使用两段都有完整资料的同一批股票。前段为确认日及之前四个交易日，后段为确认后五个交易日。成交额单位为万元。份额上升不能推断有净资金流入。</p>
            <div class="ls-table relay-long" tabindex="0">
              <table aria-label="第五日候选池">
                <thead><tr><th>股票</th><th>初始名次</th><th>第五日名次</th><th>五日涨幅</th><th>前段成交额</th><th>后段成交额</th><th>前段份额</th><th>后段份额</th></tr></thead>
                <tbody>
                  <tr v-for="s in seats" :key="s.code" :class="{ 'relay-highlight': event.orders.H.includes(s.code) }">
                    <td>{{ s.name }} {{ s.code }}</td><td>{{ s.rank }}</td><td>{{ s.place ?? '—' }}</td><td>{{ pct(s.rise) }}</td>
                    <td>{{ s.before === null ? '—' : money(s.before / 10000, 2) }}</td><td>{{ s.after === null ? '—' : money(s.after / 10000, 2) }}</td>
                    <td>{{ pct(s.pre) }}</td><td>{{ pct(s.post) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p v-for="b in books" :key="b"><b>{{ b }} · {{ labels[b] }}</b>&emsp;{{ event.orders[b].map(c => seat(c).name).join('、') || '没有入选' }}</p>
          </details>
          <p>H 在第 6 日尝试买入接力名单。D 对已有的原三席持仓只在第 6 日尝试换出一次，卖成后才在第 7 日尝试换入。未获配机会只供价格比较。</p>
          <button class="ls-jump" data-testid="reveal" :aria-expanded="reveal" @click="reveal = !reveal">
            <b>{{ reveal ? '收起后续结果' : '揭晓涨幅、第一名和模拟换仓' }}</b>
          </button>
          <div v-if="reveal" class="ls-after relay-outcome" data-testid="outcomes">
            <h3>从第 6 日开盘起，换入比换出多涨多少？</h3>
            <p>第 6 日 {{ event.start ?? '未到期' }} · 第 11 日 {{ event.late ?? '未到期' }} · 第 21 日 {{ event.end ?? '未到期' }}</p>
            <div class="ls-table">
              <table aria-label="配对涨幅与基准">
                <thead><tr><th>标的</th><th>至第 11 日开盘</th><th>至第 21 日开盘</th></tr></thead>
                <tbody>
                  <tr v-for="s in inPlan" :key="s.code">
                    <td>{{ s.name }} · {{ event.orders.H.includes(s.code) ? event.orders.O.includes(s.code) ? '保留' : '换入' : '换出' }}</td>
                    <td data-label="至第 11 日开盘">{{ pct(s.change) }}</td><td data-label="至第 21 日开盘">{{ pct(s.whole) }}</td>
                  </tr>
                  <tr class="relay-highlight"><td>配对平均差</td><td data-label="至第 11 日开盘">{{ pp(event.short) }}</td><td data-label="至第 21 日开盘">{{ pp(event.gap) }}</td></tr>
                </tbody>
              </table>
            </div>
            <b v-if="event.winner">至第 21 日涨幅第一名 · {{ seat(event.winner).name }} {{ seat(event.winner).code }} · {{ names[seat(event.winner).role] }} · {{ pct(seat(event.winner).whole) }}</b>
            <b v-else>第一名无法判定</b>
            <p>第 6 至 21 日全池等权 {{ pct(event.runner) }}，行业 ETF {{ pct(event.sector) }}，市场 510300 {{ pct(event.market) }}。复权涨幅未扣费用，横线表示无配对、缺价或未到期。</p>
            <template v-if="contribution">
              <h3>这次机会的标准账户净盈亏</h3>
              <b>新资金 H − O 为 {{ signed(contribution.selection, 2) }} 元，已有持仓 D − K 为 {{ signed(contribution.switch, 2) }} 元</b>
              <p>D 第 6 日卖出旧股 {{ event.exits }} 席，第 7 日（{{ day7 ?? '未到期' }}）换入 {{ event.swaps }} 席。未卖成则保留原股到期，卖成但未买成则留现金。</p>
              <div v-if="settlement.length" class="ls-table">
                <table aria-label="持仓换股资金核对">
                  <thead><tr><th>换股计划</th><th>模拟执行</th><th>净卖款 / 元</th><th>含费买入 / 元</th></tr></thead>
                  <tbody>
                    <tr v-for="s in settlement" :key="s.out">
                      <td>{{ seat(s.out).name }} → {{ seat(s.into).name }}</td>
                      <td data-label="模拟执行">{{ switchStates[s.status] }}</td>
                      <td data-label="净卖款 / 元">{{ s.funding === null ? '—' : money(s.funding, 2) }}</td>
                      <td data-label="含费买入 / 元">{{ s.paid === null ? '—' : money(s.paid, 2) }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <div class="ls-table">
                <table aria-label="本次机会逐股盈亏">
                  <thead><tr><th>股票</th><th>接力 H / 元</th><th>原三席 O / 元</th><th>换股 D / 元</th><th>持有 K / 元</th></tr></thead>
                  <tbody>
                    <tr v-for="s in inPlan" :key="s.code">
                      <td>{{ s.name }}</td>
                      <td v-for="b in ['H', 'O', 'D', 'K'] as const" :key="b" :data-label="labels[b] + ' ' + b + ' / 元'">{{ bookResult(s, b) }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </template>
            <p v-else>未获原分配，模拟账户没有参与本次机会。</p>
          </div>
        </template>
        <p v-else>当前范围没有符合条件的机会，可调整筛选条件。</p>
      </section>

      <template v-else-if="page === 2">
        <section class="ls-card">
          <div class="ls-row">
            <h2>同日选择和中途换股分别核算</h2>
            <label>对照账户<select v-model="reference" aria-label="对照账户">
              <option value="O">H − O · 同日买原三席</option>
              <option value="switch">D − K · 原仓换股与不动</option>
              <option v-for="b in books.slice(2)" :key="b" :value="b">H − {{ b }} · {{ labels[b] }}</option>
            </select></label>
          </div>
          <p>{{ left }} {{ plans[left] }}。{{ right }} {{ plans[right] }}。统一第 21 日开盘尝试退出，受阻逐日重试。</p>
          <LeadersChart :active="base.daily[left]" :reference="base.daily[right]" :left="labels[left]" :right="labels[right]" :pair="left + ' − ' + right" />
          <div class="ls-grid">
            <div><small>实际净差</small><strong>{{ signed(matched.actual, 2) }} 元</strong></div>
            <div><small>同额净差</small><strong>{{ signed(matched.matched, 2) }} 元</strong></div>
            <div><small>未匹配差额</small><strong>{{ signed(matched.unmatched, 2) }} 元</strong></div>
            <div><small>共同本金占较大累计投入</small><strong>{{ pct(matched.overlap) }}</strong></div>
          </div>
          <div class="ls-after" data-testid="fee-bridge">
            <b v-if="matched.overlap">同额费用前收益差 {{ signed(matched.matched + matched.fees - matched.A_fees, 2) }} 元 · 费用差贡献 {{ signed(matched.A_fees - matched.fees, 2) }} 元</b>
            <b v-else>没有共同本金，无法比较费用前收益。</b>
            <span>交易费用合计，{{ left }} 为 {{ money(matched.fees, 2) }} 元，{{ right }} 为 {{ money(matched.A_fees, 2) }} 元。</span>
            <span v-if="reference === 'switch'">D − K 同额净差 95% 区间为 {{ interval(base.switch_equal.intervals[0].low, base.switch_equal.intervals[0].high) }}，按四个月块重抽。</span>
            <span>隔夜和日内分别用两账较小本金缩放收益，保留两边全部交易费用。共同本金占比以两账中较大的累计分段本金为分母。</span>
          </div>
          <p v-if="reference === 'switch'">标准账 D 在原分配中计划换股 {{ period.test.pairs }} 对，卖出 {{ exits }} 席，完成 {{ switches }} 席换入。每次换入受该席净卖款和可用预算限制。没有卖成就保留原仓，没有买成就留现金。</p>
          <p v-else-if="reference === 'D' || reference === 'K'">H 第 6 日才入场，D 和 K 第 1 日已尝试买入。对照间的差异也来自入场时间。若只看已有持仓，请选 D − K。</p>
          <p v-else>同日重排 M − O 为 {{ signed(base.stats.M.profit - base.stats.O.profit, 2) }} 元，加上接力约束 H − M 为 {{ signed(base.equal.M.actual, 2) }} 元，合计 H − O 为 {{ signed(base.economics.spread, 2) }} 元。H 与 M 还存在正涨幅、保留原席等规则差异，不能将差额全归于成交份额。</p>
        </section>
        <section class="ls-card">
          <h2>八本独立账户 · 标准费用</h2>
          <div class="ls-table">
            <table aria-label="八账户标准费用比较">
              <thead><tr><th>账户</th><th>净盈亏 / 元</th><th>交易费 / 元</th><th>最大回撤</th><th>平均仓位</th><th>买入笔数</th><th>买入受阻</th></tr></thead>
              <tbody>
                <tr v-for="b in books" :key="b" :class="{ 'relay-highlight': b === left || b === right }">
                  <td>{{ b }} · {{ labels[b] }}</td>
                  <td :class="tone(base.stats[b].profit)">{{ signed(base.stats[b].profit, 2) }}</td>
                  <td>{{ money(base.stats[b].costs, 2) }}</td><td>{{ pct(base.stats[b].drawdown) }}</td>
                  <td>{{ pct(base.stats[b].mean_exposure) }}</td><td>{{ base.stats[b].buys }}</td><td>{{ base.stats[b].blocked }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <details><summary>查看八套入场规则</summary>
            <p v-for="b in books" :key="b">{{ b }} · {{ labels[b] }}&emsp;{{ plans[b] }}</p>
            <p>无法重排时 H、M、N、L 全部沿用原三席。I 按第七阶段单独筛选，不受重排条件影响。</p>
          </details>
          <div class="ls-after">
            <b>随机换入 {{ period.random.paths }} 次，净盈亏中位数 {{ signed(period.random.median, 2) }} 元</b>
            <span>每次固定要换出的股票，从符合要求的非原三席股票中随机等量换入。共 {{ period.random.planned }} 席计划换入，出现 {{ period.random.unique }} 种组合。{{ period.random.at_least }} 次重跑的盈亏达到或超过 H。不同组合可能重叠，次数无法估计未来盈利概率。</span>
          </div>
        </section>
      </template>

      <template v-else>
        <section class="ls-card">
          <h2>扣除新增个人开支后，接力名单还有优势吗？</h2>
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
            <div><small>开支前 · H − O</small><strong>{{ signed(scenario.economics.spread, 2) }} 元</strong></div>
            <div><small>新增开支终值</small><strong>{{ money(cost.future, 2) }} 元</strong></div>
            <div><small>扣开支后 · H − O</small><strong :class="tone(cost.edge)">{{ signed(cost.edge, 2) }} 元</strong></div>
            <div><small>滚动一年领先窗口</small><strong>{{ cost.wins }} / {{ scenario.windows.length }}</strong></div>
          </div>
          <p>按 {{ scenario.economics.months }} 个完整月计算，H 相对 O 新增现金与时间折价合计 {{ money(cost.nominal) }} 元，按 O 表现折算到期末。个人实际开支和可承受亏损上限待定。H 单独延迟或提高费用时，差额也反映入场时点或费用差异。</p>
          <div class="ls-table">
            <table aria-label="整月重抽区间">
              <thead><tr><th>重抽块长</th><th>扣开支后净差区间</th><th>同额净差区间 · 零新增开支</th></tr></thead>
              <tbody>
                <tr v-for="(x, i) in scenario.equal.O.intervals" :key="x.block">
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
                <thead><tr><th>情景</th><th>H − O / 元</th><th>D − K / 元</th><th>D 完成换股</th></tr></thead>
                <tbody>
                  <tr v-for="t in tiers" :key="t" :class="{ 'relay-highlight': t === tier }">
                    <td>{{ titles[t] }}</td><td>{{ signed(period.cases[t].economics.spread, 2) }}</td><td>{{ signed(period.cases[t].switch_equal.actual, 2) }}</td>
                    <td>{{ period.cases[t].switches.filter(s => s.paid !== null).length }} / {{ period.cases[t].switches.length }}</td>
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
            <div v-for="b in ['H', 'O', 'D', 'K'] as const" :key="b">
              <h3>{{ b }} · {{ labels[b] }}</h3>
              <small>全年提款缺口中位数</small>
              <strong>{{ money(scenario.payouts[b].median_gap, 2) }} 元</strong>
              <span>足额 {{ scenario.payouts[b].full }} / {{ scenario.windows.length }} 次，其中保住本金 {{ scenario.payouts[b].preserve }} 次</span>
            </div>
          </div>
        </section>
      </template>
      <footer>历史模拟 · 沿用前七阶段历史 · 独立前瞻样本为零 · 不用于实盘决策</footer>
    </template>
  </article>
</template>

<style scoped>
.relay-study { overflow-wrap: anywhere }
.relay-study .ls-row > select { margin: 0 }
.relay-study button:disabled { cursor: default; opacity: .45 }
.relay-study input[type=checkbox] { accent-color: var(--brand) }
.relay-study label:has(input[type=checkbox]) { display: flex; gap: 5px; align-items: center }
.relay-metrics, .relay-steps, .relay-roles, .relay-roster {
  display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px;
}
.relay-steps { padding: 0; margin: 0; list-style: none }
.relay-steps li { padding: 13px 15px; border-radius: 8px; background: var(--wash); border-left: 3px solid #93aec1 }
.relay-steps li:last-child, .relay-highlight { background: #e6f5f1; border-color: var(--brand) }
.relay-steps h3 { margin-top: 4px }
.relay-study .ls-table th:first-child, .relay-study .ls-table td:first-child {
  position: sticky; left: 0; background: var(--wash);
}
.relay-study .ls-table td:first-child { background: white }
.relay-study .ls-table .relay-highlight td:first-child { background: #e6f5f1 }
.relay-study summary { font-weight: 600 }
.relay-study details[open] summary { margin-bottom: 10px }
.relay-study .ls-row > label { max-width: 100% }
.relay-study .ls-banner h2 { font-size: clamp(19px, 2.3vw, 23px) }
.relay-roster > div, .relay-roles > div, .relay-pair > div {
  display: grid; gap: 4px; border-radius: 8px; border: 1px solid var(--light); padding: 12px 16px;
}
.relay-roles > div { gap: 8px }
.relay-bar { border-radius: 4px; height: 9px; overflow: hidden; background: var(--wash) }
.relay-bar i { height: 100%; background: #087e71; display: block }
.relay-base i { background: #537591 }
.relay-pair {
  display: grid; align-items: center; gap: 12px; grid-template-columns: 1fr auto 1fr;
}
.relay-pair > div:first-child { background: var(--wash) }
.relay-pair > div:nth-child(2) { grid-column: 3; background: #e6f5f1 }
.relay-pair > small { grid-column: 2; grid-row: 1; text-align: center }
.relay-pair > small::after { display: block; content: '→'; font-size: 23px; line-height: 1; color: var(--brand) }
.relay-long { max-height: 350px; margin: 12px 0 }
.relay-long thead { position: sticky; top: 0; z-index: 1 }
.relay-outcome { gap: 10px }
.relay-outcome .ls-table { background: white }
@media(max-width:600px) {
  .relay-study .ls-table th, .relay-study .ls-table td { padding: 8px; font-size: 13px }
  .relay-study .ls-table td:first-child, .relay-study .ls-table th:first-child {
    white-space: normal; min-width: 78px; max-width: 112px;
  }
  .relay-outcome table, .relay-outcome tbody, .relay-outcome tr { display: block }
  .relay-outcome .ls-table thead { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%) }
  .relay-outcome .ls-table tr { padding: 9px 12px; border-bottom: 1px solid var(--light) }
  .relay-outcome .ls-table td { display: flex; justify-content: space-between; border: 0; padding: 2px 0 }
  .relay-study .relay-outcome .ls-table td:first-child { position: static; font-weight: 650; max-width: none }
  .relay-outcome td[data-label]::before { content: attr(data-label); color: var(--muted) }
  .relay-study .ls-card:has(.ls-table) > .ls-table:not(.relay-long)::before {
    content: '左右滑动表格查看更多'; color: var(--muted); font-size: 12px;
  }
}
@media(max-width:760px) {
  .relay-metrics, .relay-steps, .relay-roles, .relay-roster { grid-template-columns: 1fr; gap: 8px }
  .relay-metrics > div { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; flex-wrap: wrap }
  .relay-steps li { padding: 9px 12px }
  .relay-pair { grid-template-columns: 1fr; gap: 3px }
  .relay-pair > div:nth-child(2), .relay-pair > small { grid-column: 1 }
  .relay-pair > small { grid-row: 2 }
  .relay-pair > small::after { display: inline; content: ' ↓'; font-size: 18px }
  .relay-study nav.ls-switch { display:grid; grid-template-columns: repeat(2,minmax(0,1fr)) }
}
</style>
