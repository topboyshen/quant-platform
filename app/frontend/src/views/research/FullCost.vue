<script setup lang="ts">
import { computed, onMounted, ref, shallowRef } from 'vue'
import { calculate, initial, keys, labels, openEvidence, openReport, policies, tiers, type Evidence, type Input, type Key, type Report, type Tier } from './costs'
import { issueNames, reasons } from './personal'
import SourceChart from './SourceChart.vue'

const props = defineProps<{ embedded?: File; evidence?: File }>()
const report = shallowRef<Report>()
const audit = shallowRef<Evidence>()
const tier = ref<Tier>('standard')
const page = ref(0)
const busy = ref(false)
const error = ref('')
const month = ref(0)
const book = ref<Key>('Mr')
const clean = ref(false)
const selected = ref(1)
const pages = ['账户总览', '外部开支', '月账与成交', '风险与提款', '前向对账']
const receiptStatus: Record<string,string> = { matched_entries: '已提供条目一致', pending: '待结算', mismatch: '存在差异', unverified: '未核实' }
const purpose: Record<string,string> = { risk_trim:'风险降仓', forced_exit:'强制退出', rebalance:'重配', withdrawal:'提款筹款' }
const fields: { key: keyof Input; label: string }[] = [
  { key: 'cash', label: '主动每月现金 · 元' }, { key: 'minutes', label: '主动每月工时 · 分钟' },
  { key: 'rate', label: '机会时薪 · 元' }, { key: 'benchmark', label: '对照每月总成本 · 元' },
  { key: 'upfront', label: '主动期初一次性开发 · 元' },
]
const preset = (monthly = 100, upfront = 0): Input => ({ cash: String(monthly/2), minutes: String(Math.round(monthly*0.3)), rate:'100', benchmark:'0', upfront:String(upfront) })
const inputs = ref(preset())
const s = computed(() => report.value?.costs[tier.value])
const stats = computed(() => s.value?.stats)
const economic = computed(() => s.value?.economics)
const available = computed(() => tiers.filter(t => report.value?.costs[t]))
const marks = computed(() => s.value?.months.map(m => ({ ...m, m_end:m.active_end, e_end:m.reference_end })) ?? [])
const period = computed(() => s.value?.months[month.value])
const row = computed(() => s.value?.ledgers[book.value][month.value])
const expenses = computed(() => s.value?.external.months[month.value])
const checks = computed(() => s.value?.checks[book.value].filter(x => x.day.slice(0,7) === period.value?.month) ?? [])
const windows = computed(() => s.value?.rolling.filter(w => !clean.value || !w.blocked) ?? [])
const calc = computed(() => s.value && calculate(s.value,inputs.value))
const prior = computed(() => audit.value?.diagnostic)
const copyTier = ref<'standard' | 'double'>('standard')
const fmt = new Intl.NumberFormat('zh-CN', {maximumFractionDigits:0})
const yuan = (x: number | null | undefined, digits = 0) => x == null ? '未知' : digits ? x.toLocaleString('zh-CN', {minimumFractionDigits:digits,maximumFractionDigits:digits}) : fmt.format(Math.abs(x)<0.5?0:x)
const delta = (x: number | null | undefined) => (x != null && x >= 0.5 ? '+' : '') + yuan(x)
const pct = (x: number | null, n = 2) => x == null ? '—' : (100*x).toFixed(n)+'%'
const tone = (x?: number | null) => x == null || Math.abs(x)<0.005 ? '' : x<0 ? 'negative' : 'positive'
const current = computed(() => economic.value?.cases[selected.value])
const stop = computed(() => report.value?.costs.double.stats.Mr.drawdown ?? 0)
const today = (x: string) => x === 'initial' ? '起点' : x || '—'
function choose(i: number) {
  selected.value = i
  if (current.value) inputs.value=preset(current.value.monthly,current.value.upfront)
}
function reset() {
  report.value = undefined
  audit.value = undefined
  tier.value = 'standard'
  page.value = 0
  month.value = 0
  clean.value = false
  selected.value = 1
  book.value = 'Mr'
  inputs.value = preset()
  copyTier.value = 'standard'
  error.value = ''
}
async function load(file: File, extra?: File) {
  if (busy.value) return
  busy.value = true
  const onlyEvidence = file.name.endsWith('.json')
  if (onlyEvidence) audit.value = undefined
  else reset()
  error.value = ''
  try {
    if (onlyEvidence) {
      if (!report.value) throw new Error()
      audit.value = await openEvidence(file)
      page.value = 4
    } else {
      const opened = await openReport(file)
      if (extra) audit.value = await openEvidence(extra)
      report.value = opened
      month.value = opened.costs.standard.months.length - 1
    }
  } catch {
    error.value = onlyEvidence ? '请先打开历史账本，再选择通过校验的观察报告。' : '无法核验文件摘要、研究规则或账目。请使用完整的原始报告。'
  } finally { busy.value=false }
}
function select(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value=''
  if (file) void load(file)
}
onMounted(() => { if (props.embedded) void load(props.embedded, props.evidence) })
</script>

<template>
  <main class="costs" :aria-busy="busy">
    <header>
      <div>
        <p class="eyebrow">个人研究 / 历史模拟</p>
        <h1>个人账户全成本 <span>暂停晋级</span></h1>
        <p v-if="report">{{ report.from }} 至 {{ report.through }} · {{ yuan(report.sessions) }} 个开市日 · 各从 30 万元现金起步</p>
        <p v-else>独立核对主动动量与低换手等权的交易成本、外部开支和风险。</p>
      </div>
      <div class="tools">
        <label class="open">{{ busy ? '正在核验…' : '打开本地报告' }}<input :disabled="busy" type="file" accept=".gz,.json" @change="select"></label>
        <button v-if="report" :disabled="busy" @click="reset">清除</button>
      </div>
    </header>
    <p v-if="error" role="alert">{{ error }}</p>
    <div v-if="!report" class="panel empty">
      <h2>{{ busy ? '正在核对账本' : '真实净收益未知' }}</h2>
      <p>选择 costs-摘要.json.gz，在浏览器内核对摘要和账目。随后可载入 observer-摘要.json 检查独立副本。</p>
      <p>页面不上传文件、不保存输入、不访问券商。没有真实费用和交割凭证时，只显示研究情景。</p>
    </div>
    <template v-if="report && s && stats && economic && period && row && expenses">
      <div class="notice">
        <b>真实净收益未知</b>
        <span v-if="stop > 0.15">双倍费用下主动最大回撤 {{ pct(stop,4) }}，超过 15% 研究线。</span>
        <span>实际税费、可成交性、分红到账和个人亏损限额均未核实。</span>
      </div>
      <nav aria-label="账本视图">
        <button v-for="(label,index) in pages" :key="label" :aria-pressed="index===page" @click="page=index">{{ label }}</button>
      </nav>
      <div v-if="page !== 4" class="controls">
        <div class="switch" role="group" aria-label="交易费用">
          <button v-for="t in available" :key="t" :aria-pressed="tier===t" @click="tier=t">{{ policies[t] }}</button>
        </div>
        <small v-if="tier === 'custom'">每边佣金 {{ pct(s.rates.Mr.commission,4) }}，最低 {{ yuan(s.rates.Mr.minimum,2) }} 元，买卖附加费各 {{ pct(s.rates.Mr.buy_extra,4) }} / {{ pct(s.rates.Mr.sell_extra,4) }}</small>
        <small v-else>每边佣金 {{ pct(s.rates.Mr.commission) }}，最低 {{ s.rates.Mr.minimum }} 元 · 主动滑点 {{ pct(s.rates.Mr.slip) }} · 对照滑点 {{ pct(s.rates.L.slip) }}</small>
      </div>

      <template v-if="page === 0">
        <div class="metrics">
          <article class="hero"><span>主动相对 60 日等权 · 元</span><strong>{{ delta(economic.whole.spread) }}</strong><small>交易后，尚未扣外部开支</small></article>
          <article><span>主动累计盈亏 · 元</span><strong>{{ delta(stats.Mr.net) }}</strong><small>含应收分红 {{ yuan(stats.Mr.receivable) }}</small></article>
          <article><span>对照累计盈亏 · 元</span><strong>{{ delta(stats.L.net) }}</strong><small>含应收分红 {{ yuan(stats.L.receivable) }}</small></article>
          <article><span>领先且自身盈利</span><strong>{{ economic.cases[0].both_count }} / {{ s.rolling.length }}</strong><small>逐月起跑的重叠一年窗口</small></article>
        </div>
        <div class="split">
          <section class="panel">
            <SourceChart :key="tier" :rows="marks" :initial="initial" />
            <p>动量每 20 日重配。等权每 60 日重配，中间每 20 日只降风险或强制退出。两边调仓前预测波动预算均为 10%。</p>
          </section>
          <section class="panel">
            <h2>换对照带来多少变化</h2>
            <dl>
              <dt>主动相对原 20 日等权</dt><dd>{{ delta(stats.Mr.net-stats.Er.net) }}</dd>
              <dt>20 日等权减 60 日等权</dt><dd>{{ delta(stats.Er.net-stats.L.net) }}</dd>
              <dt>主动相对 60 日等权</dt><dd>{{ delta(economic.whole.spread) }}</dd>
            </dl>
            <p>对照更换后，等权交易费用变化 {{ delta(stats.L.commission+stats.L.slippage-stats.Er.commission-stats.Er.slippage) }} 元。持仓和风险也变化，不能把收益差全部归为主动能力。</p>
            <button class="link" @click="page=1">扣除现金和时间开支 →</button>
          </section>
        </div>
        <section class="panel">
          <h2>现金与交易成本 <small>全期，金额单位为元</small></h2>
          <div class="scroll"><table>
            <thead><tr><th>账户</th><th>价格盈亏¹</th><th>应收分红</th><th>期末资产</th><th>可取现金</th><th>成交数</th><th>最低收费</th><th>佣金等</th><th>滑点</th><th>双边成交额</th></tr></thead>
            <tbody><tr v-for="k in keys" :key="k"><th>{{ labels[k] }}</th><td>{{ delta(stats[k].price_net) }}</td><td>{{ yuan(stats[k].receivable,2) }}</td><td>{{ yuan(stats[k].end,2) }}</td><td>{{ yuan(stats[k].available,2) }}</td><td>{{ stats[k].fills }}</td><td>{{ stats[k].fills ? pct(stats[k].minimum_hits/stats[k].fills,1) : '—' }}</td><td>{{ yuan(stats[k].commission,2) }}</td><td>{{ yuan(stats[k].slippage,2) }}</td><td>{{ yuan(stats[k].turnover) }}</td></tr></tbody>
          </table></div>
          <p>¹ 价格盈亏保留估算折算，扣除模拟成交费用，剔除未到账分红。应收不能买入或提款。原 20 日等权只用于核对历史。</p>
        </section>
      </template>

      <template v-if="page === 1">
        <div class="split budget">
          <section class="panel">
            <h2>假设每月投入多少</h2>
            <p>仅为情景，金额从账户外支付。选择下方任一预算可重填示例。</p>
            <div class="fields">
              <label v-for="field in fields" :key="field.key">{{ field.label }}
                <input v-model="inputs[field.key]" inputmode="decimal" type="text" maxlength="14" @input="selected=-1">
              </label>
            </div>
            <button class="link" @click="choose(1)">恢复每月 100 元示例</button>
          </section>
          <section class="panel accent">
            <h2>扣除外部开支后 <small>试算，单位元</small></h2>
            <template v-if="calc">
              <div class="answer"><span>相对经济净增</span><strong :class="tone(calc.edge)">{{ delta(calc.edge) }}</strong></div>
              <dl>
                <dt>主动每月时间折价</dt><dd>{{ yuan(calc.time,2) }}</dd>
                <dt>相对每月新增开支</dt><dd>{{ yuan(calc.delta,2) }}</dd>
                <dt>主动只扣现金后盈亏</dt><dd>{{ delta(calc.cashProfit) }}</dd>
                <dt>主动扣现金及时间后盈亏</dt><dd>{{ delta(calc.profit) }}</dd>
                <dt>一年净增中位数</dt><dd>{{ delta(calc.median) }}</dd>
                <dt>领先且盈利的一年窗口</dt><dd>{{ calc.bothCount }} / {{ s.rolling.length }}</dd>
                <dt>剔除两年后合计</dt><dd :class="tone(calc.rest)">{{ delta(calc.rest) }}</dd>
              </dl>
              <p v-if="calc.edge>0 && calc.profit<=0">虽然领先对照，账户自身仍未盈利。</p>
            </template>
            <p v-else role="alert">请填写非负金额和整数分钟。工时大于零时需要时薪，缺项不会按零计算。</p>
          </section>
        </div>
        <section class="panel">
          <h2>预登记预算 <small>每月现金和时间折价各半，示例时薪 100 元</small></h2>
          <div class="scroll"><table>
            <thead><tr><th>每月 / 期初</th><th>主动盈亏</th><th>相对净增</th><th>一年净增中位数</th><th>领先</th><th>领先且盈利</th><th>剔除两年</th><th>配对重抽 95% 区间</th></tr></thead>
            <tbody><tr v-for="(x,i) in economic.cases" :key="i" :class="{ selected: selected===i }">
              <th><button :aria-pressed="selected===i" @click="choose(i)">{{ yuan(x.monthly) }} / {{ yuan(x.upfront) }}</button></th>
              <td>{{ delta(x.profit) }}</td><td :class="tone(x.edge)">{{ delta(x.edge) }}</td><td>{{ delta(x.median) }}</td>
              <td>{{ x.ahead }} / {{ s.rolling.length }}</td><td>{{ x.both_count }} / {{ s.rolling.length }}</td>
              <td :class="tone(x.rest)">{{ delta(x.rest) }}</td><td>{{ delta(x.low) }} 至 {{ delta(x.high) }}</td>
            </tr></tbody>
          </table></div>
          <p>全期 {{ economic.whole.months }} 次完整月末支付，未完月只估值。新增开支按各支付日对照净值折算到终点。全期每月盈亏平衡 {{ yuan(economic.whole.break_even,2) }} 元，剔除 {{ economic.removed.map(x=>x.slice(0,4)).join(' 和 ') }} 后为 {{ yuan(economic.rest_break_even,2) }} 元。两者均为历史测算。</p>
          <p>按年度重置账户，固定剔除交易后领先最多的两年。每个独立起点只扣一次期初开发费。重抽按连续 4 个完整月配对，重复 10,000 次，区间描述完整月期末经济差额。相邻一年窗口重叠 11 个月，次数不能当作未来胜率。</p>
        </section>
        <section class="panel">
          <h2>导入的逐笔开支 <small>与上方情景分开</small></h2>
          <p>已声明完整覆盖 {{ s.external.covered_months }} / {{ s.months.length }} 个月。缺少时薪 {{ s.external.summary.missing_rates }} 项。按填报金额算得的模拟经济净增为 {{ delta(s.external.summary.economic_edge) }}。成交回执{{ receiptStatus[report.receipts.status] }}。</p>
        </section>
      </template>

      <template v-if="page === 2">
        <section class="panel">
          <div class="controls">
            <h2>月末对账</h2>
            <select v-model.number="month" aria-label="账单月份">
              <option v-for="(m,i) in s.months" :key="m.month" :value="i">{{ m.month }}{{ m.complete?'':' · 未完月' }}</option>
            </select>
            <div class="switch">
              <button v-for="k in keys" :key="k" :aria-pressed="book===k" @click="book=k">{{ labels[k] }}</button>
            </div>
          </div>
          <p>截至 {{ period.through }}，当月主动相对 60 日等权 {{ delta(period.spread) }} 元。{{ period.complete ? '完整月份。' : '未完月只估值。' }}</p>
          <div class="scroll"><table>
            <thead><tr><th>账户</th><th>期初</th><th>价格毛损益</th><th>新增应收</th><th>佣金等</th><th>滑点</th><th>当月盈亏</th><th>期末</th><th>现金</th><th>可取</th><th>累计应收</th></tr></thead>
            <tbody><tr v-for="k in keys" :key="k" :class="{ selected: k===book }">
              <th>{{ labels[k] }}</th>
              <td v-for="field in (['opening','gross_ex_dividend','dividend','commission','slippage','net','ending','cash','available','receivable'] as const)" :key="field">{{ yuan(s.ledgers[k][month][field],2) }}</td>
            </tr></tbody>
          </table></div>
          <p>当月外部开支覆盖{{ expenses.coverage_confirmed ? '已声明完整' : '未确认' }}。主动已录现金 {{ yuan(expenses.listed_cash,2) }} 元、工时 {{ expenses.listed_minutes }} 分钟、折价 {{ yuan(expenses.listed_time,2) }} 元。扣除填报成本后模拟净增 {{ delta(expenses.economic_edge) }}。</p>
        </section>
        <section class="panel">
          <h2>{{ labels[book] }} · 决策与成交</h2>
          <p v-if="!checks.length">本月无调仓检查。</p>
          <details v-for="check in checks" :key="check.day">
            <summary>{{ check.signal }} 信号 → {{ check.day }} {{ check.mode==='reduce_only'?'只降风险或强退':'重配' }} · 预测波动 {{ pct(check.forecast) }} · 缩放系数 {{ pct(check.scale) }}</summary>
            <p>合格池 {{ check.eligible.length }} 只。{{ check.mode === 'reduce_only' ? '留存名单' : '重配名单' }}为 {{ check.targets.map(c => report?.names[c]).join('、') || '空' }}。</p>
          </details>
          <div v-if="row.events.some(e=>e.kind!=='rebalance')" class="scroll"><table>
            <thead><tr><th>日期</th><th>品种</th><th>事件</th><th>原因</th><th>份额</th><th>成交价</th><th>费用</th><th>滑点</th><th>现金余额 / 新增应收</th></tr></thead>
            <tbody><tr v-for="(e,i) in row.events.filter(e=>e.kind!=='rebalance')" :key="i">
              <th>{{ e.day }}</th><td>{{ report.names[e.code!] }} · {{ e.code }}</td>
              <td>{{ ({buy:'买入',sell:'卖出',receivable:'应收',conversion:'折算'} as Record<string,string>)[e.kind] }}</td><td>{{ purpose[e.purpose!] || '公司行动' }}</td>
              <td>{{ yuan(e.qty) }}{{ e.after ? ' → '+yuan(e.after) : '' }}</td><td>{{ e.price ? yuan(e.price,6):'—' }}</td><td>{{ e.fee == null?'—':yuan(e.fee,2) }}{{ e.minimum_hit?'*':'' }}</td><td>{{ e.slippage==null?'—':yuan(e.slippage,2) }}</td>
              <td>{{ e.after?'—':yuan(e.cash??e.amount,2) }}</td>
            </tr></tbody>
          </table></div>
          <p v-else>本月没有成交或公司行动。</p>
          <p>* 触发最低佣金。费用及滑点已进入模拟净值，不再外扣。调仓日依据全天交易量与行情事后筛查，开盘成交能力未证实。</p>
          <details><summary>异常 {{ row.issues.length }} 项</summary>
            <p v-for="(i,n) in row.issues" :key="n">{{ i.day }} · {{ i.code }} · {{ issueNames[i.kind] }} {{ reasons[i.reason!] }}</p>
          </details>
          <details><summary>月末持仓 {{ Object.keys(row.positions).length }} 只</summary>
            <p v-for="([quantity,price],code) in row.positions" :key="code">{{ code }} {{ report.names[code] }} {{ yuan(quantity) }} 份 × {{ yuan(price,4) }} = {{ yuan(quantity*price,2) }} 元</p>
          </details>
        </section>
      </template>

      <template v-if="page === 3">
        <section class="panel">
          <h2>实际路径下的风险 <small>连续账户，不提款</small></h2>
          <div class="scroll"><table>
            <thead><tr><th>账户</th><th>年化</th><th>实现波动</th><th>平均仓位</th><th>最大回撤</th><th>回吐金额</th><th>高点 → 低点</th><th>恢复日</th><th>最差 5% 日均收益</th></tr></thead>
            <tbody><tr v-for="k in keys" :key="k"><th>{{ labels[k] }}</th><td>{{ pct(stats[k].cagr) }}</td><td>{{ pct(stats[k].vol) }}</td><td>{{ pct(stats[k].avg_exposure) }}</td><td :class="{negative:stats[k].drawdown>0.15}">{{ pct(stats[k].drawdown,4) }}</td><td>{{ yuan(stats[k].drop,2) }}</td>
              <td>{{ today(stats[k].peak) }} → {{ today(stats[k].trough) }}</td><td>{{ stats[k].recovered || (stats[k].trough?'期末未恢复':'—') }}</td><td>{{ pct(stats[k].tail_5pct) }}</td></tr></tbody>
          </table></div>
          <p>低换手对照有 {{ stats.L.risk_trim }} 笔风险降仓、{{ stats.L.forced_exit }} 笔强退。主动与它同一 ETF 的日均重合权重 {{ pct(s.overlap.mean_shared_weight) }}，单日仓位差最大 {{ pct(s.overlap.largest_exposure_gap) }}。同指数及穿透风险未识别，不能推定风险相同。</p>
        </section>
        <section class="panel">
          <h2>每月取 3 万元 <small>独立的现金流压力测试</small></h2>
          <p>共 {{ s.rolling.length }} 个一年窗口。主动取足 {{ s.withdrawals.Mr.full }} 个，取足且保本 {{ s.withdrawals.Mr.preserved }} 个。60 日等权取足 {{ s.withdrawals.L.full }} 个，取足且保本 {{ s.withdrawals.L.preserved }} 个。</p>
          <p>各自取款时分别报告缺口和剩余资产。共同取款时按当月双方可付的较小金额同步支取，列示相同现金流下的期末差。提款包含本金，未另扣外部开支。</p>
          <label class="filter"><input v-model="clean" type="checkbox">仅看不提款时两边均无调仓未成交的窗口（{{ windows.length }}）</label>
          <div class="scroll windows"><table>
            <thead><tr><th>起始月</th><th>不提款净增</th><th>主动缺口</th><th>主动剩余</th><th>等权缺口</th><th>等权剩余</th><th>共同提款</th><th>共同提款后净增</th></tr></thead>
            <tbody><tr v-for="w in windows" :key="w.start"><th>{{ w.start }}</th><td>{{ delta(w.spread) }}</td>
              <td>{{ yuan(w.Mr_gap,2) }}</td><td>{{ yuan(w.Mr_individual_end,2) }}</td><td>{{ yuan(w.L_gap,2) }}</td><td>{{ yuan(w.L_individual_end,2) }}</td><td>{{ yuan(w.matched_paid,2) }}</td><td>{{ delta(w.matched_spread) }}</td></tr></tbody>
          </table></div>
        </section>
      </template>

      <template v-if="page===4">
        <section v-if="!audit || !prior" class="panel empty"><h2>尚未载入观察报告</h2><p>请使用上方“打开本地报告”选择另行核验的 observer-摘要.json。历史模拟不增加前向期数。</p></section>
        <template v-else>
          <div class="controls">
            <h2>截至 {{ audit.audit.as_of }}</h2>
            <div class="switch">
              <button v-for="x in (['standard','double'] as const)" :key="x" :aria-pressed="copyTier===x" @click="copyTier=x">{{ policies[x] }}</button>
            </div>
          </div>
          <div class="split">
            <section class="panel">
              <h2>原联合研究</h2>
              <div class="answer"><span>评分有效且完整的周期</span><strong>{{ audit.audit.valid_periods }} / {{ audit.audit.required_periods }}</strong></div>
              <p>观察窗 {{ audit.audit.start }} 至 {{ audit.audit.through }}。有 {{ audit.audit.records }} 条观察回执、{{ audit.audit.decisions_sealed }} 份封存决策。每期 {{ audit.audit.sessions_per_period }} 个开市日，首期只对账。月账、旧诊断和个人副本均不增加有效样本。</p>
              <p v-if="!audit.replica">等待第一份事前封存计划执行。当前观察窗内跨年后最多 {{ audit.audit.eligible_weekday_slots_upper_bound }} 个工作日。</p>
              <p v-else>已核对 {{ audit.replica.from }} 至 {{ audit.replica.through }} 的个人副本。只用于检查负担能力。</p>
            </section>
            <section class="panel">
              <h2>旧诊断 · 排除在正式样本外</h2>
              <p>{{ prior.from }} 至 {{ prior.through }}。原动量账户期初 {{ yuan(prior.original_baseline,2) }} 元，已有 {{ prior.original_positions }} 只持仓。标准费期末 {{ yuan(prior.original_g_end,2) }} 元。</p>
              <p>原成交 {{ prior.original_g_fills }} 笔，数量直接乘 0.3 会有 {{ prior.scaled_nonlots }} 笔不满足整手。个人副本从 30 万元空仓起步，按自身份额应用禁增规则。</p>
            </section>
          </div>
          <section v-for="item in (audit.replica ? [prior,audit.replica] : [prior])" :key="item.from" class="panel">
            <h2>{{ item.diagnostic ? '旧诊断复算' : '封存计划副本' }} <small>公司行动缺证时留空</small></h2>
            <div class="scroll"><table>
              <thead><tr><th>账户</th><th>原价格成交数</th><th>价格盈亏</th><th>账户现金</th><th>可取现金</th><th>含公司行动盈亏</th><th>应收分红</th></tr></thead>
              <tbody><tr v-for="(b,k) in item.costs[copyTier].price_only.books" :key="k">
                <th>{{ k==='A'?'联合 A':k==='G'?'原动量 G':'60 日等权' }}</th><td>{{ b.stats.fills }}</td><td>{{ yuan(b.stats.net,2) }}</td><td>{{ yuan(b.stats.cash,2) }}</td><td>{{ yuan(b.stats.available,2) }}</td>
                <td>{{ yuan(item.costs[copyTier].with_actions?.books[k].stats.net,2) }}</td><td>{{ yuan(item.costs[copyTier].with_actions?.books[k].stats.receivable,2) }}</td>
              </tr></tbody>
            </table></div>
            <p>原计划与联合研究各自封存。缺评分的合规回退不增加有效期数。这里沿用原增仓约束，与限波动历史账不同。</p>
          </section>
        </template>
      </template>
      <footer>本地只读 · 无交易指令 · 数据摘要 {{ report.manifest.slice(0,12) }} · 协议 {{ report.protocol_sha256.slice(0,12) }}</footer>
    </template>
  </main>
</template>
<style scoped src="./fullCost.css"></style>
