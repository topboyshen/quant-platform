<script setup lang="ts">
import { computed, onMounted, ref, shallowRef } from 'vue'
import SourceChart from './SourceChart.vue'
import { costs, labels, levels, openSources, reasons, type Level, type Peak, type Report } from './sources'

const props = defineProps<{ embedded?: File }>()
const data = shallowRef<Report>()
const busy = ref(false)
const error = ref(false)
const level = ref<Level>('1')
const pages = ['收益与风险', '年度与区间', '开支与提款', 'ETF 与月账']
const page = ref(0)
const cash = ref('')
const time = ref('')
const period = ref<'total' | Peak>('total')
const peaks: Peak[] = ['Mr', 'Er', 'M']
const showAll = ref(false)
const cleanOnly = ref(false)
const tags = { 1: '标准费用', 2: '双倍费用' }
const conclusion = { pause_candidate: '暂停晋级', insufficient: '样本不足', research_only: '仅限研究' }
const num = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 0 })
const yuan = (n: number) => num.format(Math.abs(n) < 0.5 ? 0 : n)
const signed = (n: number) => (n >= 0.5 ? '+' : '') + yuan(n)
const pct = (n: number) => (n * 100).toFixed(2) + '%'
const pp = (n: number) => (n >= 0 ? '+' : '') + (n * 100).toFixed(2)
const tone = (n: number) => Math.abs(n) < 0.005 ? '' : n < 0 ? 'loss' : 'gain'
const date = (s: string) => s === 'initial' ? '期初' : s || '—'
const s = computed(() => data.value?.costs[level.value])
const books = computed(() => s.value?.continuous)
const w = computed(() => s.value?.windows)
const years = computed(() => s.value?.rolling.filter(r => r.start.endsWith('-01')) ?? [])
const yearLimit = computed(() => Math.max(1, ...years.value.map(r => Math.abs(r.spread))))
const windows = computed(() => s.value?.rolling.filter(r => !cleanOnly.value || !r.blocked))
const custom = computed(() => s.value && costs(s.value, cash.value, time.value))
const stops = computed(() => {
  const d = data.value
  return d ? levels.flatMap(k => d.costs[k].screen.stop.map(flag => tags[k] + '下' +
    (flag === 'drawdown_stress' ? '动量回撤 ' + pct(d.costs[k].continuous.Mr.drawdown) + '，超过 15% 研究压力档' : reasons[flag]))) : []
})
const detail = computed(() => {
  const selected = period.value
  const obj = selected === 'total' ? s.value?.total : s.value?.drawdowns[selected]
  if (!obj) return
  const rows = obj.securities.map(r => ({ ...r, value: selected === 'total' ? r.spread : r[selected] }))
    .sort((a, b) => b.value - a.value)
  const max = Math.max(1, ...rows.map(r => Math.abs(r.value)))
  return { max, obj, rows: showAll.value || rows.length <= 10 ? rows : [...rows.slice(0, 5), ...rows.slice(-5)] }
})

async function read(file: File) {
  if (busy.value) return
  busy.value = true
  error.value = false
  data.value = undefined
  level.value = '1'
  period.value = 'total'
  cash.value = time.value = ''
  cleanOnly.value = showAll.value = false
  page.value = 0
  try {
    data.value = await openSources(file)
  } catch {
    error.value = true
  } finally {
    busy.value = false
  }
}
function choose(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (file) void read(file)
}
onMounted(() => { if (props.embedded) void read(props.embedded) })
</script>

<template>
  <main class="sources" :aria-busy="busy">
    <header>
      <div>
        <div class="eyebrow">C13 &nbsp; / &nbsp; 仅供历史研究</div>
        <h1>收益来源验证</h1>
        <p>{{ data ? data.from + ' 至 ' + data.through + ' · 初始 30 万元 · 不追加本金' : '在本机核验报告，关闭页面即清除' }}</p>
      </div>
      <label class="upload">
        {{ data ? '更换报告' : '打开本地报告' }}
        <input type="file" accept=".gz,application/gzip" :disabled="busy" @change="choose" />
      </label>
    </header>
    <p v-if="error" class="warning" role="alert">核验失败。请检查文件名、摘要、费用情景和账目，或重新生成报告。</p>
    <section v-if="!data" role="status" class="panel empty">
      <h2>{{ busy ? '正在核验摘要、资金流水与归因…' : '比较动量前八与同池等权' }}</h2>
      <template v-if="!busy">
        <p>选取本地研究命令生成的 <code>sources-…json.gz</code> 原文件。浏览器只在内存中解压，数据不会上传。</p>
        <p>两组均以过去 60 日估算波动率，按相同 10% 预测波动率上限调仓。另用同仓位对照核验选券差异。</p>
      </template>
    </section>
    <template v-if="data && s && books && w">
      <aside :class="{ warning: stops.length }" aria-live="polite">
        <b>{{ conclusion[data.status] }}</b>
        <span>{{ stops.join('。') || (data.status === 'insufficient' ? '完整自然年不足三年' : '两档历史筛选均未触发暂停条件') }}。个人亏损上限待定。</span>
      </aside>
      <div class="controls">
        <div class="segment" aria-label="交易费用">
          <button v-for="l in levels" :key="l" :aria-pressed="level === l" @click="level = l; period = 'total'">{{ tags[l] }}</button>
        </div>
        <p>每边佣金 {{ level === '1' ? '0.03%，最低 5 元，滑点 0.05%' : '0.06%，最低 10 元，滑点 0.10%' }}</p>
      </div>
      <section class="metrics panel">
        <div><span>动量累计净增 · 元</span><strong :class="tone(s.total.spread)">{{ signed(s.total.spread) }}</strong><small>相对等权，已扣交易费用</small></div>
        <div><span>动量年化收益</span><strong>{{ pct(books.Mr.cagr) }}</strong><small>等权 {{ pct(books.Er.cagr) }} <span class="unit">差 {{ pp(books.Mr.cagr-books.Er.cagr) }} 个百分点</span></small></div>
        <div><span>动量最大回撤</span><strong :class="{ loss: books.Mr.drawdown > 0.15 }">{{ pct(books.Mr.drawdown) }}</strong><small>从高点回吐 {{ yuan(books.Mr.drop) }} 元</small></div>
        <div><span>取足且保留本金</span><strong>{{ w.m_kept }}<em> / {{ w.count }}</em></strong><small>每月 3 万元，连续 12 个月</small></div>
      </section>
      <nav aria-label="报告分栏">
        <button v-for="(label, i) in pages" :key="label" :aria-pressed="page === i" @click="page = i">{{ label }}</button>
      </nav>
      <template v-if="page === 0">
        <div class="pair">
          <section class="panel">
            <SourceChart :rows="s.months" :initial="data.initial" />
          </section>
          <section class="panel bridge">
            <h2>净增来自哪里</h2>
            <p>连续账户 · 不提款 · 人民币元</p>
            <dl>
              <div><dt>共同目标仓位下的组合差</dt><dd>{{ signed(s.total.selection) }}</dd></div>
              <div><dt>各自缩放仓位带来的差额</dt><dd>{{ signed(s.total.sizing) }}</dd></div>
              <div class="subtotal"><dt>累计净增</dt><dd>{{ signed(s.total.spread) }}</dd></div>
            </dl>
            <p>同仓对照使用两组目标仓位的较小值。组合差包含持仓集中、整手、换手和历史复利的影响。</p>
            <button class="link" @click="page = 3">查看证券贡献与费用拆分 →</button>
          </section>
        </div>
        <section class="panel">
          <h2>风险约束与实际结果</h2>
          <p>每 20 个开市日调仓，使用前一收盘可见的 60 日收益估算年化波动率。预测上限 10%，最高满仓。实际持仓会随价格变化。<span class="hint"> 表格可左右滑动。</span></p>
          <div class="table">
            <table>
              <thead><tr><th>账户</th><th>期末资产</th><th>年化收益</th><th>实现波动</th><th>平均仓位</th><th>最大回撤</th><th>回吐金额</th><th>佣金＋滑点</th><th>年换手¹</th></tr></thead>
              <tbody><tr v-for="key in (['Mr','Er','Mc','Ec','M','E'] as const)" :key="key" :class="{ main: key === 'Mr' || key === 'Er' }">
                <th>{{ labels[key] }} <small>{{ key }}</small></th><td>{{ yuan(books[key].end) }}</td>
                <td>{{ pct(books[key].cagr) }}</td><td>{{ pct(books[key].vol) }}</td><td>{{ pct(books[key].avg_exposure) }}</td>
                <td>{{ pct(books[key].drawdown) }}</td><td>{{ yuan(books[key].drop) }}</td>
                <td>{{ yuan(books[key].commission + books[key].slippage) }}</td><td>{{ books[key].annual_turnover.toFixed(2) }} 倍</td>
              </tr></tbody>
            </table>
          </div>
          <p>动量取前八，等权持有全部合格标的。原组合以满仓为目标。¹ 每日买卖成交额之和除以前收资产，再按持有年数折算。</p>
          <div class="notes">
            <div v-for="k in (['Mr', 'Er'] as const)" :key="k">
              <h3>{{ labels[k] }} · 目标低于满仓 {{ books[k].scaled }} / {{ books[k].rebalances }} 次</h3>
              <p>最大回撤从 {{ date(books[k].peak) }} 到 {{ date(books[k].trough) }}。最差完整月 {{ books[k].worst_month }}，收益 {{ pct(books[k].worst_return) }}。</p>
              <p class="stress"><span v-for="t in books[k].stress" :key="t.level">{{ Math.round(t.level * 100) }}% {{ t.first ?? '未触及' }}</span></p>
              <small>各压力档首次触及日 · 期末应收分红 {{ yuan(books[k].receivable) }} 元 · 沿用前收 {{ books[k].stale }} 笔</small>
            </div>
          </div>
        </section>
      </template>
      <template v-else-if="page === 1">
        <div class="pair">
          <section class="panel">
            <h2>每年重新投入 30 万元</h2>
            <p>不重叠的完整自然年，动量在 {{ w.years }} 年中领先 {{ w.positive_years }} 年。以下为扣交易费用后的净增，单位元。</p>
            <div v-for="r in years" :key="r.start" class="year">
              <b>{{ r.start.slice(0, 4) }}</b>
              <div class="track"><i :class="{ negative: r.spread < 0 }" :style="{ width: Math.abs(r.spread) / yearLimit * 50 + '%' }"></i></div>
              <b :class="tone(r.spread)">{{ signed(r.spread) }}</b>
              <small>{{ w.removed.includes(r.start.slice(0, 4)) ? '剔除' : '保留' }}</small>
            </div>
            <div class="subtotal">剔除领先最多的两年后，合计 {{ w.remaining === null ? '证据不足' : signed(w.remaining) + ' 元' }}</div>
            <p>年度重置本金和调仓时钟。每年差额的总和与连续复利结果口径不同。</p>
          </section>
          <section class="panel bridge">
            <h2>年化收益差的不确定性</h2>
            <strong class="interval">{{ pp(s.interval.low) }} 至 {{ pp(s.interval.high) }}</strong> 个百分点
            <p>取 {{ s.interval.months }} 个完整月，每次同步抽取连续 4 个月的成对收益，复合年化后相减。共重抽 10,000 次，展示 2.5% 和 97.5% 分位。</p>
            <p v-if="s.interval.low <= 0 && s.interval.high >= 0">区间包含零，现有历史不足以确定动量能持续领先。</p>
            <dl><div><dt>12 个月窗口净增为正</dt><dd>{{ w.positive }} / {{ w.count }}</dd></div>
              <div><dt>剔除调仓未成交后</dt><dd>{{ w.clean_positive }} / {{ w.clean_count }}</dd></div></dl>
            <small>任一组出现折算冻结、缺价等调仓未成交就剔除该窗口。其余窗口仍可能包含沿用前收估值。</small>
          </section>
        </div>
        <section class="panel">
          <div class="line"><h2>滚动 12 个月 · 不提款</h2><label><input v-model="cleanOnly" type="checkbox" /> 剔除调仓未成交</label></div>
          <p>窗口相互重叠，仅描述起点差异。净增中位数 {{ cleanOnly ? (w.clean_median === null ? '无样本' : signed(w.clean_median) + ' 元') : signed(w.median) + ' 元' }}。</p>
          <div class="table scroll">
            <table><thead><tr><th>起始月</th><th>动量净收益</th><th>等权净收益</th><th>同仓组合差</th><th>仓位差额</th><th>累计净增</th><th>调仓未成交</th></tr></thead>
              <tbody><tr v-for="r in windows" :key="r.start">
                <th>{{ r.start }}</th><td>{{ signed(r.Mr) }}</td><td>{{ signed(r.Er) }}</td>
                <td>{{ signed(r.selection) }}</td><td>{{ signed(r.sizing) }}</td><td :class="tone(r.spread)">{{ signed(r.spread) }}</td><td>{{ r.blocked ? '有' : '无' }}</td>
              </tr></tbody>
            </table>
          </div>
        </section>
      </template>
      <template v-else-if="page === 2">
        <div class="pair">
          <section class="panel">
            <h2>相对等权的每月新增开支</h2>
            <p>合计 {{ s.expenses.months }} 个完整月，费用于月末从账户外支付。按等权折算时，另计相同资金留在等权账户到期末的价值变化。</p>
            <div class="table"><table>
              <thead><tr><th>每月现金＋时间</th><th>名义净增</th><th>按等权折算后净增</th></tr></thead>
              <tbody><tr v-for="r in s.expenses.cases" :key="r.cash">
                <th>{{ yuan(r.cash) }} ＋ {{ yuan(r.time) }}</th><td :class="tone(r.nominal_net)">{{ signed(r.nominal_net) }}</td><td :class="tone(r.opportunity_net)">{{ signed(r.opportunity_net) }}</td>
              </tr></tbody>
            </table></div>
            <p>按本段历史，月均开支盈亏平衡点约为 {{ yuan(s.expenses.nominal_break_even) }} 元，按等权折算约为 {{ yuan(s.expenses.opportunity_break_even) }} 元。</p>
            <small>年化差 × 30 万元 ÷ 12 约为 {{ signed(s.expenses.annualized_equivalent) }} 元。此换算不代表每月可取现金。</small>
          </section>
          <section class="panel bridge">
            <h2>自定义情景</h2>
            <p>两项均需填写，未确定时保留空白。试算仅在本页生效，单位元。</p>
            <div class="inputs">
              <label>每月新增现金<input v-model.trim="cash" inputmode="decimal" placeholder="待定" maxlength="12" /></label>
              <label>每月时间折价<input v-model.trim="time" inputmode="decimal" placeholder="待定" maxlength="12" /></label>
            </div>
            <dl v-if="custom" aria-live="polite">
              <div><dt>合计每月投入</dt><dd>{{ custom.fee.toFixed(2) }}</dd></div>
              <div><dt>全期名义净增</dt><dd :class="tone(custom.nominal)">{{ signed(custom.nominal) }}</dd></div>
              <div><dt>按等权折算后净增</dt><dd :class="tone(custom.opportunity)">{{ signed(custom.opportunity) }}</dd></div>
            </dl>
            <p v-else role="status">{{ cash && time ? '请输入非负金额，最多两位小数。' : '实际开支未确定，经济净增未知。' }}</p>
            <button class="link" @click="cash = time = ''">清空试算</button>
          </section>
        </div>
        <section class="panel">
          <h2>如果每月取 3 万元</h2>
          <p>从每个起点独立尝试取款。取足要求 12 个月每月都取满，保本还要求期末资产至少 30 万元。提款可能动用本金。</p>
          <div class="table">
            <table><thead><tr><th>账户</th><th>全年取足</th><th>取足且保本</th><th>全年缺口中位数</th></tr></thead>
              <tbody>
                <tr><th>动量</th><td>{{ w.m_paid }} / {{ w.count }}</td><td>{{ w.m_kept }} / {{ w.count }}</td><td>{{ yuan(w.median_gap_m) }}</td></tr>
                <tr><th>等权</th><td>{{ w.e_paid }} / {{ w.count }}</td><td>{{ w.e_kept }} / {{ w.count }}</td><td>{{ yuan(w.median_gap_e) }}</td></tr>
              </tbody></table>
          </div>
          <h3>同额提款时，动量净增中位数 <span class="unit">{{ signed(w.median_paired) }} 元</span></h3>
          <p>同额提款逐月按双方可取金额的较小值执行，另行重算持仓。项目开支未从交易账户扣除。</p>
          <div class="table scroll">
            <table><thead><tr><th>起始月</th><th>动量缺口</th><th>等权缺口</th><th>动量独立提款后资产</th><th>等权独立提款后资产</th><th>同额各取</th><th>同额提款净增</th></tr></thead>
              <tbody><tr v-for="r in s.rolling" :key="r.start">
                <th>{{ r.start }}</th><td>{{ yuan(r.m_gap) }}</td><td>{{ yuan(r.e_gap) }}</td><td>{{ yuan(r.m_end_draw) }}</td>
                <td>{{ yuan(r.e_end_draw) }}</td><td>{{ yuan(r.matched_paid) }}</td><td :class="tone(r.draw_spread)">{{ signed(r.draw_spread) }}</td>
              </tr></tbody>
            </table>
          </div>
        </section>
      </template>
      <template v-else>
        <section class="panel">
          <div class="line">
            <h2>证券贡献 · 含应收分红的毛损益</h2>
            <select v-model="period" aria-label="选择归因区间">
              <option value="total">全段 · 动量减等权</option>
              <option v-for="k in peaks.filter(k => s?.drawdowns[k])" :key="k" :value="k">{{ labels[k] }} · 最大回撤段</option>
            </select>
          </div>
          <template v-if="detail">
            <p v-if="period !== 'total'">{{ date(books[period].peak) }} 高点收盘后至 {{ books[period].trough }} 低点收盘，按{{ labels[period] }}账户自身毛损益排序。各账户对照使用同一时段。</p>
            <p v-else>按动量减等权的毛损益差排序。正值也可能来自少亏。证券贡献包含历次仓位和资金规模变化。</p>
            <div class="table">
              <table><thead><tr><th>证券</th><th>动量</th><th>等权</th><th>原动量</th><th>同仓组合差</th><th>{{ period === 'total' ? '相对毛增益' : '该账户毛损益' }}</th><th class="bars">贡献方向</th></tr></thead>
                <tbody><tr v-for="r in detail.rows" :key="r.code">
                  <th>{{ data.names[r.code] }} <small>{{ r.code }}</small></th>
                  <td>{{ signed(r.Mr) }}</td><td>{{ signed(r.Er) }}</td><td>{{ signed(r.M) }}</td><td>{{ signed(r.selection) }}</td>
                  <td :class="tone(r.value)">{{ signed(r.value) }}</td>
                  <td><div class="track"><i :class="{ negative: r.value < 0 }" :style="{ width: Math.abs(r.value)/detail.max*50+'%' }"></i></div></td>
                </tr></tbody>
              </table>
            </div>
            <button v-if="detail.obj.securities.length > 10" class="link" @click="showAll = !showAll">{{ showAll ? '仅看前五和后五' : '展开全部 ' + detail.obj.securities.length + ' 只' }}</button>
            <div class="notes">
              <div><h3>同一时段 · 动量相对等权</h3>
                <dl><div><dt>毛损益差</dt><dd>{{ signed(detail.obj.gross) }}</dd></div>
                  <div><dt>佣金影响</dt><dd>{{ signed(-detail.obj.commission_delta) }}</dd></div>
                  <div><dt>滑点影响</dt><dd>{{ signed(-detail.obj.slippage_delta) }}</dd></div>
                  <div><dt>现金舍入差</dt><dd>{{ detail.obj.rounding_delta.toFixed(4) }}</dd></div>
                  <div class="subtotal"><dt>扣费后净增</dt><dd>{{ signed(detail.obj.spread) }}</dd></div>
                </dl></div>
              <div><h3>同一时段 · 各账户损益</h3>
                <dl><div v-for="k in (['Mr', 'Er', 'Mc', 'Ec', 'M', 'E'] as const)" :key="k">
                  <dt>{{ labels[k] }}</dt><dd>{{ signed(detail.obj.books[k].net) }}</dd>
                </div></dl></div>
            </div>
          </template>
        </section>
        <section class="panel">
          <h2>连续账户月账 · 不提款</h2>
          <p>下表始终列出全段。未完月计入期末估值，排除在完整月统计与项目开支之外。</p>
          <div class="table scroll">
            <table><thead><tr><th>月份</th><th>动量净收益</th><th>等权净收益</th><th>组合差</th><th>仓位差</th><th>当月净增</th><th>动量资产</th><th>等权资产</th></tr></thead>
              <tbody><tr v-for="m in [...s.months].reverse()" :key="m.month">
                <th>{{ m.month }}{{ m.complete ? '' : ' · 未完' }}</th><td>{{ signed(m.Mr) }}</td><td>{{ signed(m.Er) }}</td>
                <td>{{ signed(m.selection) }}</td><td>{{ signed(m.sizing) }}</td><td :class="tone(m.spread)">{{ signed(m.spread) }}</td>
                <td>{{ yuan(m.m_end) }}</td><td>{{ yuan(m.e_end) }}</td>
              </tr></tbody>
            </table>
          </div>
        </section>
      </template>
      <footer>
        <b>仅供历史研究 · 禁止自动晋级</b>
        <p>固定证券池存在幸存者偏差。折算与开盘成交为估算，应收分红未计作可取现金。金额显示至元，核对以原始明细为准。</p>
        <p>AI 增益单独前向观察。首期只对账，每期 20 个开市日，完成 12 个有效且互不重叠的周期后首次评审。历史回放不计入有效期数。</p>
        <small>行情摘要 {{ data.manifest.slice(0, 16) }} · 协议摘要 {{ data.protocol_sha256.slice(0, 16) }} · {{ data.sessions }} 个开市日</small>
      </footer>
    </template>
  </main>
</template>

<style scoped>
.sources {
  --ink: #153246; --dim: #536a79; --line: #dbe5e9; --teal: #076d61; --hot: #ad402a;
  color:var(--ink); font:14px/1.6 system-ui,"PingFang SC","Microsoft YaHei",sans-serif; font-variant-numeric:tabular-nums;
  margin:auto; max-width:1180px; display:grid; grid-template-columns:minmax(0,1fr); gap:16px
}
.sources * { box-sizing:border-box }
header, .controls, .line { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:12px }
header { position:relative; padding:4px 0 2px }
.unit { display:inline-block; white-space:nowrap }
.eyebrow { color:var(--teal); font-size:12px; letter-spacing:.12em; font-weight:700 }
h1,h2,h3,p,dl,dd { margin:0 }
h1 { letter-spacing:.01em; font-size:clamp(24px,3vw,32px); font-weight:720 }
h2 { font-size:17px }
h3 { font-size:15px; margin-top:16px }
p { color:var(--dim); font-size:13px; line-height:1.8 }
h2+p, h3+p, p+p, .line+p { margin-top:7px }
small { font-size:12px; color:var(--dim); font-weight:400 }
button,input,select { font:inherit; color:inherit; accent-color:var(--teal) }
button,.upload,select { cursor:pointer }
button { padding:6px 14px; border:none; background:none; color:var(--dim) }
button:hover { color:var(--teal) }
button:focus-visible,.upload:focus-within,select:focus-visible,input:focus-visible { outline:3px solid #4bb7aa; outline-offset:3px }
.upload,select,.inputs input { border:1px solid #b8cbd1; border-radius:8px; background:white; padding:8px 14px }
.upload { color:var(--teal); position:relative; overflow:hidden; font-size:13px; font-weight:600 }
.upload input { opacity:0; inset:0; width:100%; position:absolute; cursor:pointer }
aside, .warning { border-radius:10px; display:flex; gap:14px; align-items:center; font-size:14px; padding:12px 18px; color:#1c6259; background:#e6f4f0 }
aside b { white-space:nowrap }
.warning { color:#8b421c; background:#fff3e2; border:1px solid #f4d9af }
.segment { padding:3px; border-radius:9px; background:#e8eef1; display:flex; font-size:13px }
.segment button[aria-pressed=true] { border-radius:7px; background:white; color:var(--ink); font-weight:650; box-shadow:0 1px 3px #1932441a }
.panel { background:white; min-width:0; padding:22px; border:1px solid var(--line); border-radius:14px }
.empty { padding:36px }
.metrics { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); padding:22px 0 }
.metrics div { padding:0 clamp(14px,2vw,26px); border-right:1px solid var(--line) }
.metrics div:last-child { border:0 }
.metrics div>span { color:var(--dim); font-size:13px }
.metrics strong { display:block; margin:5px 0; font-size:clamp(24px,2.5vw,32px); line-height:1.3; letter-spacing:-.025em }
em { color:var(--dim); font:normal 18px system-ui }
.gain { color:var(--teal) }
.loss { color:var(--hot) }
nav { display:flex; border-bottom:1px solid #cfdce1; gap:24px }
nav button { padding:7px 2px 12px; border-bottom:3px solid transparent }
nav button[aria-pressed=true] { border-color:var(--teal); color:var(--teal); font-weight:700 }
.pair, .notes, .inputs { display:grid; gap:16px; grid-template-columns:minmax(0,1.7fr) minmax(334px,1fr) }
.bridge { background:#f0f7f6; border-color:#d3e6e3 }
dl { margin:14px 0 10px }
dl div,.subtotal { display:flex; align-items:center; gap:6px; justify-content:space-between; padding:7px 0 }
dd, .subtotal { font-size:16px; font-weight:650 }
.subtotal { border-top:1px solid #c9dedd; margin-top:6px; padding-top:13px; color:var(--teal) }
.link { color:var(--teal); padding:10px 0 0; font-weight:600 }
.notes, .inputs { grid-template-columns:repeat(2,minmax(0,1fr)); margin-top:14px }
.notes>div { background:#f6f9fa; padding:16px; border-radius:10px }
.notes h3 { margin:0 }
.stress { display:flex; gap:6px 15px; flex-wrap:wrap; margin:10px 0 }
.stress span { color:var(--ink); font-size:12px }
.inputs input { display:block; width:100%; padding:9px 10px; margin:6px 0 10px }
.interval { display:inline-block; font-size:24px; margin:16px 0 10px }
.table { overflow:auto; margin:14px 0; max-width:100% }
.scroll { max-height:420px }
table { width:100%; text-align:right; border-collapse:collapse; font-size:13px; white-space:nowrap }
th,td { border-bottom:1px solid #e4ebee; padding:10px 12px; font-weight:450 }
thead th { position:sticky; top:0; z-index:2; background:#eff4f6; font-size:12px; font-weight:550; color:var(--dim) }
tr th:first-child { text-align:left; font-weight:600; left:0; position:sticky; z-index:1 }
thead th:first-child { z-index:3 !important }
tbody th { background:white }
tbody .main,tbody .main th { background:#f0f8f6 }
tbody tr:hover,tbody tr:hover th { background:#eff4f6 }
.bars { width:18%; min-width:125px }
.year { display:grid; grid-template-columns:42px 1fr 84px 36px; align-items:center; gap:8px; padding:11px 0 }
.year b:nth-child(3) { text-align:right }
.year small { text-align:right }
.track { height:12px; position:relative; background:linear-gradient(90deg,transparent 49.5%, #b6c8d2 49.5% 50.5%, transparent 50.5%) }
.track i { position:absolute; left:50%; top:1px; height:10px; background:#20877b; border-radius:0 3px 3px 0 }
.track .negative { left:auto; right:50%; background:#ca6847; border-radius:3px 0 0 3px }
.hint { display:none }
@media (max-width:1100px) { .hint { display:inline } }
footer { padding:6px 2px 12px; color:var(--dim); font-size:13px }
footer p { margin:4px 0 }
@media (max-width:980px) {
  .metrics { grid-template-columns:1fr 1fr; row-gap:22px }
  .metrics div:nth-child(2) { border:0 }
  .pair, .notes { grid-template-columns:minmax(0,1fr) }
}
@media (max-width:600px) {
  .sources { gap:12px }
  header { align-items:flex-start }
  header p { font-size:12px }
  .upload { position:absolute; top:17px; right:0; padding:5px 10px }
  aside { align-items:flex-start; padding:12px; font-size:13px; gap:9px }
  .controls { gap:6px }
  .panel { padding:14px }
  .metrics { padding:14px 0; gap:16px 0 }
  .metrics div { padding:0 11px }
  .metrics div>span { font-size:12px }
  .metrics strong { font-size:22px }
  .metrics small { display:block; font-size:11px }
  .metrics small .unit { display:block }
  nav { justify-content:space-between; gap:3px }
  nav button { font-size:clamp(11px,3.2vw,13px); padding:6px 0 9px }
  .notes>div { padding:12px }
  .year { grid-template-columns:35px 1fr 78px 28px; gap:4px }
  th,td { padding:8px }
  .interval { font-size:21px }
}
</style>
