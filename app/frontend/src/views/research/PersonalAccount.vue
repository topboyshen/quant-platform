<script setup lang="ts">
import { computed, onMounted, ref, shallowRef } from 'vue'
import {
  balance, book, issueNames, kinds, labels, openStatement, overhead, reasons, rolling, strategies, total,
  type Basis, type Entry, type Mode, type Report,
} from './personal'

const props = defineProps<{ embedded?: File }>()
const data = shallowRef<Report>()
const start = ref('full')
const basis = ref<Basis>('raw')
const cost = ref(1)
const mode = ref<Mode>('hold')
const index = ref(0)
const fixed = ref('')
const time = ref('')
const busy = ref(false)
const error = ref('')
const money = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const yuan = (x: number) => money.format(Math.abs(x) < 0.005 ? 0 : x)
const signed = (x: number) => (x >= 0.005 ? '+' : '') + yuan(x)
const tone = (x: number) => Math.abs(x) < 0.005 ? '' : x > 0 ? 'gain' : 'loss'
const percent = (x: number) => (100 * x).toFixed(2) + '%'
const when = (x: string) => x === 'initial' ? '期初' : x
const fee = computed(() => overhead(fixed.value, time.value))
const overview = computed(() => data.value && rolling(data.value, basis.value, cost.value))
const books = computed(() => data.value && book(data.value, start.value, basis.value, cost.value, mode.value))
const selection = computed(() => {
  const b = books.value, d = data.value, i = index.value
  if (!b || !d || !b.c13[i]) return
  const row = b.c13[i]
  const period = b.c13.slice(0, i + 1)
  const cumulative = balance(period, d.initial)
  const vs = row.paired_net - b.ew20[i].paired_net
  const both = (price: Basis) => book(d, start.value, price, cost.value, mode.value).c13[i]
  const raw = both('raw'), old = both('legacy')
  const delta = raw.net - old.net
  const rounding = raw.rounding - old.rounding
  const gross = raw.gross_ex_dividend - old.gross_ex_dividend
  const codes = Object.keys(row.attribution).sort((a, b) => Math.abs(row.attribution[b]) - Math.abs(row.attribution[a]))
  const limits = new Map<string, string>()
  for (const r of b.c13) for (const issue of r.issues) {
    if (issue.kind.endsWith('_unfilled') || issue.kind === 'stale_close') {
      limits.set(r.month, issue.reason ? reasons[issue.reason] : issueNames[issue.kind])
    }
  }
  const check = row.issues.find(x => x.kind.endsWith('_unfilled') || x.kind === 'stale_close')
  const next = check ? '核对 ' + check.day + ' 的 ' + check.code + ' 报价和成交记录'
    : row.receivable > 0 ? '核对分红到账凭证，应收款尚未计入可取现金'
    : row.gap > 0 ? '核对月末卖出、资金到账和提款缺口'
    : '用脱敏交割单核对成交价、费用及实际到账日'
  return { row, vs, cumulative, raw, old, delta, rounding, gross,
    codes, limits, next, max: Math.max(1, ...b.c13.map(r => Math.abs(r.net))),
    vsTotal: row.paired_ending - b.ew20[i].paired_ending, commonPaid: total(period, 'paired_paid') }
})
function changeStart(value: string, withdrawal: Mode = mode.value) {
  start.value = value
  mode.value = withdrawal
  const rows = books.value!.c13
  const last = rows.filter(r => r.complete).pop()
  index.value = last ? rows.indexOf(last) : rows.length - 1
}
function jump(month: string) {
  index.value = books.value!.c13.findIndex(r => r.month === month)
}
function detail(e: Entry) {
  if (e.kind === 'rebalance') return e.signal + ' 收盘选出 ' + e.targets?.join('、')
  if (e.kind === 'buy' || e.kind === 'sell') return e.qty + ' 份 × ' + e.price + (e.purpose === 'withdrawal' ? ' · 筹款' : ' · 调仓')
  if (e.kind === 'conversion') return e.qty + ' → ' + e.after + ' 份'
  return yuan(e.amount!) + ' 元' + (e.kind === 'receivable' ? ' · 未到账' : '')
}
async function read(file: File) {
  if (busy.value) return
  data.value = undefined
  error.value = ''
  busy.value = true
  fixed.value = time.value = ''
  try {
    const checked = await openStatement(file)
    basis.value = 'raw'
    cost.value = 1
    data.value = checked
    changeStart('full', 'hold')
  } catch {
    error.value = '无法核验月结文件。请使用原名未改的 personal-摘要.json.gz，检查文件、日期和账目，或在新版浏览器中重试。'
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
  <main class="personal" :aria-busy="busy">
    <header>
      <div>
        <div class="eyebrow"><i></i> HISTORICAL SIMULATION &nbsp; / &nbsp; C13</div>
        <h1>个人账户月结</h1>
        <p v-if="data">初始 {{ yuan(data.initial) }} 元 · {{ data.from }} 至 {{ data.through }} · 人民币</p>
        <p v-else>本机读取模拟账单，数据仅在当前页面使用</p>
      </div>
      <div class="actions">
        <span class="badge">实盘对账未验证</span>
        <label class="file">{{ data ? '更换文件' : '打开本地月结' }}
          <input type="file" accept=".gz,application/gzip" :disabled="busy" @change="choose" />
        </label>
      </div>
    </header>
    <p v-if="error" class="message" role="alert">{{ error }}</p>
    <section v-if="!data" class="empty" role="status">
      <h2>{{ busy ? '正在核验逐月流水与文件摘要…' : '从研究数据生成月结单' }}</h2>
      <template v-if="!busy">
        <p>在本地运行 <code>python -m qp.research.personal build</code>，然后打开生成的 <code>personal-摘要.json.gz</code> 文件。</p>
        <p>可以查看当月损益、提款缺口、回撤和交易流水。原始交割单仅由本地 <code>reconcile</code> 命令核对，请勿在这里选择交割单。</p>
      </template>
    </section>
    <template v-if="data && books && selection && overview">
      <section class="toolbar" aria-label="模拟条件">
        <label>窗口起点
          <select id="start" :value="start" @change="changeStart(($event.target as HTMLSelectElement).value)">
            <option value="full">整段历史</option>
            <option v-for="s in data.starts" :key="s" :value="s">{{ s }} 起 12 个月{{ overview.missing.includes(s) ? ' · 缺价' : '' }}</option>
          </select>
        </label>
        <label>资金计划
          <select id="mode" v-model="mode">
            <option value="hold">不提款</option>
            <option value="draw">月取 3 万元</option>
          </select>
        </label>
        <label>成交与估值
          <select id="basis" v-model="basis">
            <option value="raw">原价模拟</option>
            <option value="legacy">旧复权对照</option>
          </select>
        </label>
        <label>交易成本
          <select id="cost" v-model.number="cost">
            <option :value="1">标准</option>
            <option :value="2">双倍</option>
          </select>
        </label>
        <label>结算月
          <select id="month" v-model.number="index">
            <option v-for="(r,i) in books.c13" :key="r.month" :value="i">{{ r.month }}{{ r.complete ? '' : ' · 未完' }}</option>
          </select>
        </label>
      </section>

      <div class="bar-title">
        <h2>{{ selection.row.month }} <span>{{ selection.row.complete ? '月结' : '截至 ' + selection.row.through + ' · 未结算' }}</span></h2>
        <span>{{ basis === 'raw' ? '按原价估算，含应收分红' : '旧口径使用复权价，卖款即取' }} · 交易费用已扣</span>
      </div>
      <section class="metrics" aria-live="polite">
        <article>
          <small>当月投资净损益</small>
          <strong id="net" :class="tone(selection.row.net)">{{ signed(selection.row.net) }}</strong>
          <span>本窗口至今 {{ signed(selection.cumulative.net) }}</span>
        </article>
        <article>
          <small>相对 20 日等权净增</small>
          <strong id="excess" :class="tone(selection.vs)">{{ signed(selection.vs) }}</strong>
          <span>同额提款对照 · 未扣项目开支</span>
        </article>
        <article>
          <small>策略最大回撤 · 至本月</small>
          <strong id="dd">{{ percent(selection.row.drawdown) }}</strong>
          <span>对应回吐 {{ yuan(selection.row.drawdown_amount) }}</span>
        </article>
        <article>
          <small>月末模拟可取现金</small>
          <strong id="available">{{ yuan(selection.row.available) }}</strong>
          <span>账面资产 {{ yuan(selection.row.ending) }}</span>
        </article>
      </section>
      <div class="notice">
        <div><b>本月提款</b> {{ yuan(selection.row.paid) }} <span> / 缺 {{ yuan(selection.row.gap) }}</span></div>
        <div><b>下一项核对</b> {{ selection.next }}</div>
      </div>
      <section class="main-grid">
        <article class="panel">
          <div class="bar-title"><h2>每月净损益</h2><span>点选柱形切换月份</span></div>
          <div class="plot" role="group" aria-label="各月投资损益">
            <button v-for="(r,i) in books.c13" :key="r.month"
              type="button" :title="r.month + '  ' + signed(r.net) + ' 元'"
              :aria-label="r.month + ' 净损益 ' + signed(r.net)" :aria-pressed="i === index"
              @click="index = i">
              <i :class="tone(r.net)" :style="{ height: Math.max(1, Math.abs(r.net) / selection.max * 46) + '%', [r.net < 0 ? 'top' : 'bottom']: '50%' }"></i>
            </button>
          </div>
          <div class="axis">
            <span>{{ books.c13[0].month }}</span>
            <b>{{ selection.row.month }} &nbsp; {{ signed(selection.row.net) }}</b>
            <span>{{ books.c13[books.c13.length-1].month }}</span>
          </div>
          <div class="bar-title"><h3>本窗口累计到所选月</h3><span>{{ index+1 }} 个月 · 含入金 {{ yuan(selection.cumulative.deposit) }}</span></div>
          <div class="flow three">
            <div>已取出<b>{{ yuan(selection.cumulative.paid) }}</b></div>
            <div>未取足<b>{{ yuan(selection.cumulative.gap) }}</b></div>
            <div>取足并保留投入还差<b>{{ yuan(selection.cumulative.combined) }}</b></div>
          </div>
          <p v-if="mode === 'draw'">{{ selection.cumulative.first ? selection.cumulative.first + ' 首次未取足' : '截至所选月，已结算月份均取足' }}。提款含本金，应收款不计入可取现金。</p>
          <p v-else>本情景不提款。保留投入的差额按期初本金及累计入金计算。</p>
          <div v-if="selection.limits.size" class="warning">
            <b>本窗口需复核的月份</b>
            <button v-for="[month,why] in selection.limits" :key="month" class="link" @click="jump(month)">{{ month }} {{ why }}</button>
          </div>
        </article>
        <article class="panel statement">
          <div class="bar-title"><h2>当月资金核对</h2><span>截至 {{ selection.row.through }}</span></div>
          <dl>
            <dt>期初资产</dt><dd>{{ yuan(selection.row.opening) }}</dd>
            <dt>加 投资净损益</dt><dd>{{ signed(selection.row.net) }}</dd>
            <dt>加 账户入金</dt><dd>{{ yuan(selection.row.deposit) }}</dd>
            <dt>减 实际提款</dt><dd>{{ yuan(selection.row.paid) }}</dd>
            <dt class="sum">期末资产</dt><dd class="sum" id="ending">{{ yuan(selection.row.ending) }}</dd>
            <dt>持仓市值</dt><dd>{{ yuan(selection.row.invested) }}</dd>
            <dt>现金余额</dt><dd>{{ yuan(selection.row.cash) }}</dd>
            <dt>其中尚不可取</dt><dd>{{ yuan(selection.row.cash - selection.row.available) }}</dd>
            <dt>累计应收分红</dt><dd>{{ yuan(selection.row.receivable) }}</dd>
          </dl>
          <p>按未舍入金额核算，显示到分。提款、入金单独入账。</p>
        </article>
      </section>

      <section class="panel rolling">
        <div class="bar-title"><h2>每月取 3 万，能持续一年吗</h2>
          <button class="shortcut" @click="changeStart(overview.middle, 'draw')">查看保本缺口居中的窗口 ↗</button>
        </div>
        <div class="flow four">
          <div>全年取满 36 万<b id="paid-count">{{ overview.paid }} / {{ data.starts.length }} 个窗口</b></div>
          <div>取满且保留投入<b id="kept-count">{{ overview.kept }} / {{ data.starts.length }} 个窗口</b></div>
          <div>全年提款缺口中位数<b id="median-gap">{{ yuan(overview.medianGap) }}</b></div>
          <div>取足并保留投入的缺口中位数<b>{{ yuan(overview.combined) }}</b></div>
        </div>
        <p>按当前成本和价格口径，单独从每个月初投入 30 万元，连续回放 12 个月。窗口互相重叠，次数不能推算为未来概率。两项缺口各自取中位数。</p>
        <div v-if="overview.missing.length" class="warning">
          C13 调仓缺报价的起点
          <button v-for="s in overview.missing" :key="s" class="link" @click="changeStart(s,'draw')">{{ s }}</button>
        </div>
      </section>

      <section class="main-grid">
        <article class="panel">
          <div class="bar-title"><h2>策略多赚了多少</h2><span>所选月 · 同额提款对照</span></div>
          <div class="scroll">
            <table>
              <thead><tr><th>方案</th><th>当月净损益</th><th>较 20 日等权</th><th>累计最大回撤</th></tr></thead>
              <tbody><tr v-for="s in strategies" :key="s">
                <td>{{ labels[s] }}</td><td>{{ signed(books[s][index].paired_net) }}</td>
                <td>{{ s === 'ew20' ? '基准' : signed(books[s][index].paired_net - books.ew20[index].paired_net) }}</td>
                <td>{{ percent(books[s][index].paired_drawdown) }}</td>
              </tr></tbody>
            </table>
          </div>
          <p>截至所选月，C13 累计比 20 日等权增减 <b>{{ signed(selection.vsTotal) }} 元</b>。三组使用相同本金、入金和现金仓位上限。各自筹款后每月按三组都能支付的金额提取，当月 {{ yuan(selection.row.paired_paid) }} 元，累计 {{ yuan(selection.commonPaid) }} 元。60 日组仅作低换手参考。</p>
          <p v-if="Math.abs(selection.commonPaid - selection.cumulative.paid) > 0.0001" class="warning">此处提款与独立账户不同，所以损益也可能不同。</p>
          <div class="inputs">
            <label>新增固定开支 / 元<input id="fixed" v-model.trim="fixed" inputmode="decimal" placeholder="未填" maxlength="12" autocomplete="off" /></label>
            <label>新增时间折价 / 元<input id="time" v-model.trim="time" inputmode="decimal" placeholder="未填" maxlength="12" autocomplete="off" /></label>
          </div>
          <div class="economic">扣新增开支后相对基准净增
            <b id="after-cost">{{ fee === null ? '待核算' : signed(selection.vs - fee) + ' 元' }}</b>
          </div>
          <p>仅填该月比简单等权多花的钱和时间折价，可填 0，最多两位小数。只作本地测算，账户余额不变。</p>
        </article>
        <article class="panel">
          <div class="bar-title"><h2>从高点回吐了多少</h2><span>截至所选月</span></div>
          <h3>策略回撤 · 剔除外部现金流</h3>
          <strong>{{ percent(selection.row.drawdown) }} <span> / {{ yuan(selection.row.drawdown_amount) }} 元</span></strong>
          <p v-if="selection.row.drawdown_to">{{ when(selection.row.drawdown_from) }} → {{ selection.row.drawdown_to }} · 按初始本金归一化</p>
          <h3>账户资产回撤 · 含入金和提款</h3>
          <strong>{{ percent(selection.row.asset_drawdown) }} <span> / {{ yuan(selection.row.asset_drop) }} 元</span></strong>
          <p v-if="selection.row.asset_to">{{ when(selection.row.asset_from) }} → {{ selection.row.asset_to }} · 取走本金也会拉低余额</p>
          <div class="stress">
            <div v-for="pct in [5,10,15]" :key="pct" :class="{ exceeded: selection.row.drawdown * 100 >= pct }">
              {{ pct }}% · {{ (data.initial * pct / 100).toLocaleString('zh-CN') }}
              <b>{{ selection.row.drawdown * 100 >= pct ? '策略曾触及' : '未触及' }}</b>
            </div>
          </div>
          <p>压力档金额按期初本金折算，触及按相对高点的策略回撤判断。个人可承受上限待定。</p>
        </article>
      </section>

      <section class="panel ledger">
        <div class="bar-title"><h2>账目明细</h2><span>{{ selection.row.month }} · 展开逐笔复核</span></div>
        <details>
          <summary>逐月结余 · {{ books.c13.length }} 期</summary>
          <div class="scroll">
            <table>
              <thead><tr><th>月份</th><th>期初</th><th>投资净损益</th><th>入金</th><th>已取</th><th>未取足</th><th>期末</th><th>可取现金</th></tr></thead>
              <tbody><tr v-for="(r,i) in books.c13" :key="r.month" :class="{ selected: i===index }">
                <td><button class="link" @click="index = i">{{ r.month }}{{ r.complete ? '' : ' 未完' }}</button></td>
                <td>{{ yuan(r.opening) }}</td><td :class="tone(r.net)">{{ signed(r.net) }}</td><td>{{ yuan(r.deposit) }}</td>
                <td>{{ yuan(r.paid) }}</td><td>{{ yuan(r.gap) }}</td><td>{{ yuan(r.ending) }}</td><td>{{ yuan(r.available) }}</td>
              </tr></tbody>
            </table>
          </div>
        </details>
        <details>
          <summary>当月持仓和收益来源 · 佣金 {{ yuan(selection.row.commission) }} 元 · 滑点 {{ yuan(selection.row.slippage) }} 元</summary>
          <div v-if="selection.codes.length" class="scroll">
            <table>
              <thead><tr><th>证券</th><th>期末份额</th><th>估值价</th><th>期末市值</th><th>当月毛损益</th></tr></thead>
              <tbody><tr v-for="code in selection.codes" :key="code">
                <td>{{ data.names[code] }} {{ code }}</td><td>{{ selection.row.positions[code]?.[0] ?? 0 }}</td>
                <td>{{ selection.row.positions[code]?.[1] ?? '已清仓' }}</td>
                <td>{{ yuan((selection.row.positions[code]?.[0] ?? 0) * (selection.row.positions[code]?.[1] ?? 0)) }}</td>
                <td>{{ signed(selection.row.attribution[code]) }}</td>
              </tr></tbody>
            </table>
          </div>
          <p>毛损益含本月新增应收 {{ yuan(selection.row.dividend) }} 元。扣除佣金和滑点，加上尾差 {{ selection.row.rounding.toFixed(6) }} 元，得投资净损益 {{ signed(selection.row.net) }} 元。</p>
        </details>
        <details>
          <summary>当月调仓、成交和资金流水 · {{ selection.row.events.length }} 条</summary>
          <div v-if="selection.row.events.length" class="scroll">
            <table>
              <thead><tr><th>日期</th><th>类别</th><th>证券</th><th>内容</th><th>佣金</th><th>滑点</th><th>操作后现金</th></tr></thead>
              <tbody><tr v-for="(e,i) in selection.row.events" :key="i">
                <td>{{ e.day }}</td><td>{{ kinds[e.kind] }}</td><td>{{ e.code || '—' }}</td><td class="wrap">{{ detail(e) }}</td>
                <td>{{ e.fee == null ? '—' : yuan(e.fee) }}</td>
                <td>{{ e.slippage == null ? '—' : yuan(e.slippage) }}</td>
                <td>{{ e.cash == null ? '—' : yuan(e.cash) }}</td>
              </tr></tbody>
            </table>
          </div>
          <p>模拟成交价已包含滑点，操作后现金已扣佣金。买入每手 100 份，折算后可在清仓时处理零股。</p>
        </details>
        <details>
          <summary>当月异常与待确认事项 · {{ selection.row.issues.length }} 条</summary>
          <ul v-if="selection.row.issues.length">
            <li v-for="(issue,i) in selection.row.issues" :key="i">
              {{ issue.day }} · {{ data.names[issue.code] }} {{ issue.code }} · {{ issueNames[issue.kind] }}
              {{ issue.reason ? ' / ' + reasons[issue.reason] : '' }}
            </li>
          </ul>
          <p v-else>未记录额外异常，实际成交和到账仍缺少券商凭证。</p>
        </details>
        <details>
          <summary>当月原价与旧复权对照 · 投资净损益相差 {{ signed(selection.delta) }} 元</summary>
          <div class="scroll">
            <table>
              <thead><tr><th>项目</th><th>原价</th><th>旧复权</th><th>原价减旧复权</th></tr></thead>
              <tbody>
                <tr v-for="[name,now,before] in [
                  ['期初资产',selection.raw.opening,selection.old.opening],
                  ['不含分红的毛损益',selection.raw.gross_ex_dividend,selection.old.gross_ex_dividend],
                  ['应收分红',selection.raw.dividend,0],
                  ['佣金',selection.raw.commission,selection.old.commission],
                  ['滑点',selection.raw.slippage,selection.old.slippage],
                  ['净损益',selection.raw.net,selection.old.net],
                  ['实际提款',selection.raw.paid,selection.old.paid],
                  ['期末资产',selection.raw.ending,selection.old.ending],
                ]" :key="name"><td>{{ name }}</td><td>{{ yuan(+now) }}</td><td>{{ yuan(+before) }}</td><td>{{ signed(+now - +before) }}</td></tr>
              </tbody>
            </table>
          </div>
          <p>扣除应收的毛损益差 {{ signed(selection.gross) }} 元，包含成交价、份额、估值及提前筹款的影响。加应收差、减两项费用差，再加舍入差 {{ selection.rounding.toFixed(6) }} 元，得到净损益差。</p>
        </details>
      </section>
      <footer>
        <p>本地历史模拟 · 未接入下单。固定证券池存在幸存者偏差。信号按上一开市日复权收盘价排序，原价模拟用开盘价估算成交，不保证成交深度。卖出款按下一开市日可取估算，分红和折算未经历券商核验。</p>
        <p>标准单边佣金 0.03%，最低 5 元，滑点 0.05%。双倍情景将三者同时加倍后重新模拟。个人税费未核定。</p>
        <p>冻结数据清单 SHA-256 <code>{{ data.manifest }}</code></p>
      </footer>
    </template>
  </main>
</template>
<style scoped>
.personal {
  --ink: #172e3c; --muted: #526976; --line: #d9e3e6; --paper: #fff; --light: #f3f7f8;
  --accent: #006b64; --up: #ae402c; --down: #00756b; --warn: #814711;
  max-width: 1232px; min-width: 0; margin: 0 auto; color: var(--ink); line-height: 1.6;
  font: 14px/1.6 -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
  font-variant-numeric: tabular-nums;
}
.personal *, .personal *::before { box-sizing: border-box; }
h1,h2,h3,p,dd,dl { margin: 0; }
h1 { font-size: 26px; letter-spacing: .02em; }
h2 { font-size: 17px; font-weight: 650; }
h3 { font-size: 14px; margin: 14px 0 2px; }
p,small,span { color: var(--muted); font-size: 13px; }
p { margin-top: 7px; overflow-wrap: anywhere; }
b { font-weight: 600; }
code { overflow-wrap: anywhere; }
button,input,select,.file { font: inherit; color: inherit; border-radius: 7px; }
input,select,.file { background: var(--paper); border: 1px solid #b8c9cd; min-height: 38px; padding: 6px 10px; }
button,.file,select,summary { cursor: pointer; }
button { background: none; border: 0; padding: 0; }
button:focus-visible,summary:focus-visible,input:focus-visible,select:focus-visible,.file:focus-within { outline: 3px solid #ab7906; outline-offset: 2px; }
button:hover { color: var(--accent); }
header,.actions,.bar-title,.notice,.axis,.economic { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px 14px; }
header { padding: 4px 0 20px; }
header p { margin-top: 1px; }
.eyebrow { font-size: 11px; color: var(--accent); font-weight: 700; letter-spacing: .14em; }
.eyebrow i { display: inline-block; width: 8px; height: 8px; border-radius: 2px; background: var(--accent); margin-right: 5px; }
.file { position: relative; overflow: hidden; font-weight: 600; color: white; background: #153d49; border-color: #153d49; padding-inline: 17px; }
.file input { position: absolute; inset: 0; width: 100%; opacity: 0; cursor: pointer; }
.file:hover { background: var(--accent); }
.badge,.message,.warning,.stress .exceeded { color: var(--warn); background: #fff4df; border-radius: 6px; }
.badge { padding: 4px 10px; }
.message,.warning { padding: 7px 12px; margin-top: 10px; font-size: 13px; }
.empty { border-radius: 12px; padding: 38px 25px; background: var(--light); }
.toolbar,.metrics,.main-grid,.flow,.stress,.inputs { display: grid; gap: 14px; }
.toolbar { grid-template-columns: 1.4fr 1fr 1fr .8fr 1.2fr; padding: 16px 18px; border-radius: 12px; background: #e9f1f3; }
.toolbar label,.inputs label { display: flex; flex-direction: column; min-width: 0; gap: 4px; font-size: 13px; color: #3a5660; }
select,input { width: 100%; color: var(--ink); font-size: 14px; min-width: 0; }
.personal > .bar-title { margin: 20px 0 10px; }
.bar-title span { font-weight: 400; }
.metrics,.four { grid-template-columns: repeat(4,minmax(0,1fr)); }
.metrics article { min-width: 0; border-right: 1px solid var(--line); padding: 10px 15px; }
.metrics { border-radius: 12px 12px 0 0; background: var(--paper); border: 1px solid var(--line); padding: 9px 0; gap: 0; }
.metrics article:last-child { border: 0; }
strong,.flow b { display: block; font-size: clamp(18px,2vw,25px); line-height: 1.45; font-weight: 650; letter-spacing: -.02em; overflow-wrap: anywhere; }
.gain { color: var(--up); }
.loss { color: var(--down); }
.notice { border-radius: 0 0 12px 12px; background: #153d49; color: #fff; padding: 12px 16px; font-size: 13px; }
.notice b { color: #afe5d8; margin-right: 10px; }
.notice span { color: #c5d5dd; }
.main-grid { grid-template-columns: minmax(0,1.35fr) minmax(0,1fr); }
.panel { background: var(--paper); margin-top: 16px; border-radius: 12px; padding: 18px 20px; border: 1px solid var(--line); min-width: 0; }
.panel > .bar-title:first-child { margin-bottom: 9px; }
.plot { display: flex; height: 135px; border-block: 1px dashed var(--line); position: relative; }
.plot::before { content: ''; position: absolute; height: 1px; background: #8fa2ab; width: 100%; top: 50%; }
.plot button { flex: 1; position: relative; border-radius: 1px; }
.plot button:hover, .plot button[aria-pressed="true"] { background: #71889322; box-shadow: inset 0 0 0 1px #6e879e; }
.plot i { position: absolute; left: 50%; width: 78%; max-width: 42px; background: currentColor; transform: translateX(-50%); }
.axis { font-size: 12px; margin: 4px 0 8px; }
.three,.stress { grid-template-columns: repeat(3,minmax(0,1fr)); }
.flow { margin-top: 10px; font-size: 13px; color: var(--muted); }
.flow b { font-size: 17px; color: var(--ink); margin-top: 3px; }
dl { display: grid; grid-template-columns: 1fr 1fr; margin: 4px 0; }
dt,dd { padding: 5px 0; }
dt { color: var(--muted); }
dd { text-align: right; }
.sum { border-block: 1px solid var(--line); font-weight: 700; color: var(--ink); margin-block: 3px; }
.shortcut,.link { color: #006764; font-size: 13px; font-weight: 600; }
.shortcut { background: #e3f3ef; padding: 6px 10px; }
.link { text-decoration: underline; text-underline-offset: 3px; margin: 1px 4px; }
.link:hover,.shortcut:hover { color: #002f2d; }
.inputs { grid-template-columns: minmax(0,1fr) minmax(0,1fr); margin: 16px 0 10px; }
.economic { padding: 10px 12px; background: var(--light); border-radius: 7px; }
.stress { gap: 6px; margin-top: 16px; }
.stress div { background: var(--light); border-radius: 6px; text-align: center; font-size: 12px; padding: 9px 2px; }
.stress b { display: block; }
details { border-top: 1px solid var(--line); }
details[open] { padding-bottom: 12px; }
summary { padding: 13px 0; font-weight: 550; }
summary:hover { color: var(--accent); }
.scroll { max-height: 345px; overflow: auto; }
table { border-collapse: separate; border-spacing: 0; width: 100%; text-align: right; white-space: nowrap; font-size: 13px; }
td,th { padding: 7px 8px; border-bottom: 1px solid var(--line); }
td:first-child,th:first-child { text-align: left; }
th { position: sticky; top: 0; color: var(--muted); background: var(--light); font-weight: 600; }
.selected { background: #e3f3ef; }
.wrap { min-width: 190px; max-width: 390px; white-space: normal; overflow-wrap: anywhere; text-align: left; }
ul { padding-left: 20px; }
footer { margin: 18px 0; }
footer p { font-size: 12px; }
@media (max-width: 950px) {
  .main-grid { grid-template-columns: minmax(0,1fr); gap: 0; }
  .toolbar { grid-template-columns: repeat(3,minmax(0,1fr)); }
  .metrics,.four { grid-template-columns: repeat(2,minmax(0,1fr)); }
  .metrics article:nth-child(2) { border: 0; }
}
@media (max-width: 580px) {
  h1 { font-size: 23px; }
  h2 { font-size: 16px; }
  .toolbar { grid-template-columns: 1fr 1fr; gap: 9px; padding: 12px; }
  .toolbar label:first-child { grid-column: span 2; }
  .metrics article { padding: 7px 9px; }
  small,span,.flow { font-size: 12px; }
  .file { min-height: 34px; padding-block: 5px; }
  select,input { padding: 6px; font-size: 16px; }
  .flow,.inputs { gap: 10px; }
  .three { grid-template-columns: repeat(2,minmax(0,1fr)); }
  .panel { padding: 13px; margin-top: 12px; }
  .notice { padding: 11px; }
  .bar-title { align-items: flex-start; }
  .flow b { font-size: 16px; }
  .plot { height: 110px; }
  .axis { gap: 3px; }
}
@media print {
  .file,.shortcut { display: none; }
  .panel,.metrics { break-inside: avoid; }
  .scroll { max-height: none; overflow: visible; }
  .notice,.notice span,.notice b { color: #172e3c; }
}
</style>
