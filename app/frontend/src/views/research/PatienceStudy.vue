<script setup lang="ts">
import { computed, onMounted, ref, shallowRef, watch } from 'vue'
import { industryName, type Band } from './industry'
import { pct, signed } from './leaders'
import { clocks, openPatience, type Report } from './patience'
import PatienceCurve from './PatienceCurve.vue'
import PatienceReview from './PatienceReview.vue'
import PatienceAccounts from './PatienceAccounts.vue'
import './leaders.css'

const props = defineProps<{ embedded?: File }>()
const report = shallowRef<Report>()
const busy = ref(false), error = ref('')
const pages = ['等待时间', '修复时钟', '逐次复查', '名额复用', '账户比较', '开支与提款']
const page = ref(0), band = ref<Band>('recent'), all = ref(false), focus = ref('')
const period = computed(() => report.value?.bands[band.value])
const other = computed(() => report.value?.bands[band.value === 'recent' ? 'early' : 'recent'])
const base = computed(() => period.value?.cases.standard)
const c = computed(() => base.value?.capacity)
const test = computed(() => all.value ? period.value?.all_test : period.value?.test)
const checks = computed(() => period.value?.robustness.filter(r => r.scope === (all.value ? 'all' : 'admitted')))
const events = computed(() => new Map(period.value?.events.map(e => [e.event, e])))
const changes = computed(() => base.value?.attribution.filter(a => a.released || a.original !== a.selected))
const ranked = computed(() => [...(period.value?.influence ?? [])].sort((a, b) => Math.abs(b.difference) - Math.abs(a.difference)))
const tone = (v: number) => v > 0 ? 'ls-positive' : v < 0 ? 'ls-negative' : ''
const eventName = (key: string) => events.value.get(key)?.entry + ' · ' + events.value.get(key)?.name
const omission = (by: string, value: string) => by === 'exclude_year' ? value + ' 年' : industryName(value, period.value!.from)
const range = (x: { low: number | null; high: number | null }) =>
  x.low === null || x.high === null ? '有效重抽不足' : pct(x.low) + ' 至 ' + pct(x.high)
watch([page, band], () => { focus.value = '' }, { flush: 'sync' })
function inspect(key: string) {
  page.value = 2
  focus.value = key
}
async function read(file?: File) {
  if (!file || busy.value) return
  busy.value = true
  report.value = undefined
  error.value = ''
  try {
    const next = await openPatience(file)
    page.value = 0
    band.value = 'recent'
    all.value = false
    focus.value = ''
    report.value = next
  } catch {
    error.value = '文件核验失败。请选择本机生成、文件名含完整摘要的第十二阶段原件。'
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
  <article class="leaders-study patience-study">
    <header class="ls-row">
      <div>
        <span class="ls-kicker">第十二阶段&emsp;/&emsp;A 股历史研究</span>
        <h1>主线等待时间、时间止损与资金效率</h1>
      </div>
      <label v-if="!embedded" class="ls-upload">本机读取报告
        <input type="file" accept=".gz" :disabled="busy" @change="choose">
      </label>
    </header>
    <p v-if="busy" role="status">正在本机核对文件摘要、退出时钟、名额与十本账户…</p>
    <p v-else-if="error" role="alert" class="ls-alert">{{ error }}</p>
    <section v-else-if="!report" class="ls-card">
      <h2>从本机打开第十二阶段研究文件</h2>
      <p>选择原始 <code>patience-&lt;64 位摘要&gt;.json.gz</code> 文件。保留完整文件名，无需解压。仅在当前页面读取，刷新后需重新选择。</p>
      <div class="three">
        <div><small>01 · 时间止损</small><h3>十日仍亏，最早能退就退吗？</h3></div>
        <div><small>02 · 等待时间</small><h3>再等五日，能挽回多少？</h3></div>
        <div><small>03 · 资金效率</small><h3>腾出的名额能赚回来吗？</h3></div>
      </div>
      <p>若已有内嵌数据的本机 HTML 报告，可直接在浏览器中打开。报告含私人研究资料，请妥善保管。</p>
    </section>

    <template v-if="report && period && other && test && base && c">
      <section class="ls-banner">
        <div class="ls-row">
          <div class="ls-switch" aria-label="历史区间">
            <button :aria-pressed="band === 'recent'" @click="band = 'recent'">主样本</button>
            <button :aria-pressed="band === 'early'" @click="band = 'early'">早期反证</button>
          </div>
          <span>{{ period.from }} 至 {{ period.through }} · {{ period.sessions }} 个交易日</span>
        </div>
        <template v-if="page !== 2">
          <h2>{{ band === 'recent' ? (report.verdict.stop ? '停止本版盈利候选' : '证据不足') : (period.verdict.stop ? '早期反证触发停止' : '早期证据不足') }} · 等五日再腾位{{ c.total > 0 ? '领先' : c.total < 0 ? '落后于' : '持平于' }}持满二十日</h2>
          <div class="three">
            <div><span>实际净差 · R − K</span><strong>{{ signed(c.total, 2) }} 元</strong></div>
            <div><span>同额净差 · R − K</span><strong>{{ signed(base.equal.K.matched, 2) }} 元</strong></div>
            <div><span>主账净盈亏 · R</span><strong>{{ signed(base.stats.R.profit, 2) }} 元</strong></div>
          </div>
          <p>本金各 30 万元，扣标准交易费，未提款，新增个人开支按零计算。持满 K 净盈亏 {{ signed(base.stats.K.profit, 2) }} 元。上面三项任一非正即停止该期。{{ band === 'recent' ? (other.verdict.stop ? '早期反证触发停止。' : '早期样本也缺少独立前瞻验证。') : '早期结果只作反证，不能替代主样本。' }}</p>
        </template>
        <h2 v-else>先看当时可见的证据，再逐步揭晓结果</h2>
      </section>
      <nav class="ls-switch" aria-label="研究主题">
        <button v-for="(name, i) in pages" :key="name" :aria-pressed="page === i" @click="page = i">{{ name }}</button>
      </nav>
      <template v-if="page === 0">
        <section class="ls-card">
          <h2>把实际净差拆成三步</h2>
          <div class="three">
            <div>
              <small>① 时间止损 · L − K</small>
              <strong :class="tone(c.exit)">{{ signed(c.exit, 2) }} 元</strong>
              <p>十日亏损且可评分，首次可退就退。</p>
            </div>
            <div>
              <small>② 多等五日 · W − L</small>
              <strong :class="tone(c.wait)">{{ signed(c.wait, 2) }} 元</strong>
              <p>延至 t+17 退出，保留原名额。</p>
            </div>
            <div>
              <small>③ 腾位复用 · R − W</small>
              <strong :class="tone(c.reuse)">{{ signed(c.reuse, 2) }} 元</strong>
              <p>整组卖完的下一个交易日起腾位。</p>
            </div>
          </div>
          <p>前两步合计为统一晚退 W 相对持满 K 的净差 <b :class="tone(c.late)">{{ signed(c.late, 2) }} 元</b>，同额净差 {{ signed(base.locked.matched, 2) }} 元。实际提前释放 {{ c.freed }} 组，新增获配 {{ c.added }} 组，其中 {{ c.filled }} 组买成，挤出原获配 {{ c.lost }} 组。</p>
        </section>
        <PatienceCurve :period="period" :other="other" :recent="band === 'recent'" />
        <section class="ls-card">
          <h2>准入复核 · {{ period.verdict.stop ? '本期停止' : '本期证据不足' }}</h2>
          <div class="ls-grid">
            <div><small>可比价格样本</small><b>{{ period.test.n }} 组 · {{ period.verdict.sparse ? '稀疏' : '达到数量下限' }}</b></div>
            <div><small>随机退出中位数</small><b>{{ period.verdict.above_random ? '超过' : '未超过' }} {{ signed(period.random.median, 2) }} 元</b></div>
            <div><small>简单对照</small><b>{{ period.verdict.above_simple ? '全部超过' : '未全部超过' }}</b></div>
            <div><small>回撤 · 对照 K 和 15% 研究线</small><b>{{ pct(base.stats.R.drawdown) }} · {{ period.verdict.drawdown_flag ? '触发警戒' : '未超线' }}</b></div>
          </div>
          <p>多等五日{{ c.wait > 0 ? '带来正增量' : '未带来正增量' }}，统一晚退{{ c.late > 0 ? '领先持满' : '未领先持满' }}，腾位{{ c.reuse > 0 ? '带来正增量' : '未带来正增量' }}。{{ base.locked.matched <= 0 ? '不复用名额时，统一晚退的同额净差未超过零。' : '' }}</p>
          <p>两段历史均已反复使用，独立前瞻样本为 0。当时可见性与个人实际开支尚未核实。即使三项均为正，结论也至多为证据不足。策略不晋级，继续自然观察。</p>
        </section>
      </template>

      <template v-else-if="page === 1">
        <section class="ls-card">
          <div class="ls-row">
            <h2>计划退出时，多少组已回到起点？</h2>
            <div class="ls-switch" aria-label="研究范围">
              <button :aria-pressed="!all" @click="all = false">原分配</button>
              <button :aria-pressed="all" @click="all = true">全部机会</button>
            </div>
          </div>
          <p>{{ test.events }} 次具备三席的机会中，{{ test.eligible }} 组十日亏损且证据齐全。{{ test.n }} 组可比较 t+12、t+17 和 t+21 三个开盘，分布于 {{ test.months }} 个入场月。{{ all ? '包含原先未获配机会，账户保持不变。' : '只列原名额获配机会。' }}</p>
          <div class="ls-grid">
            <div><small>平均多等涨幅 · t+12 → t+17</small><strong>{{ pct(test.wait) }}</strong><small>上涨 {{ test.wait_positive }} / {{ test.n }} 组</small></div>
            <div><small>平均剩余涨幅 · t+17 → t+21</small><strong>{{ pct(test.after) }}</strong><small>上涨 {{ test.after_positive }} / {{ test.n }} 组</small></div>
            <div><small>平均全段涨幅 · t+12 → t+21</small><strong>{{ pct(test.tail) }}</strong><small>按每组复合后取均值</small></div>
            <div><small>从入场到到期涨幅至少 10%</small><strong>{{ test.big }} / {{ test.n }} 组</strong><small>仅计三端点可比组</small></div>
          </div>
          <div class="ls-after">
            <b>四个月连续块重抽 · 95% 区间</b>
            <span>多等 {{ range(test.wait_interval) }} · 剩余 {{ range(test.after_interval) }}</span>
            <small>保留空月，10,000 次中有效 {{ test.wait_interval.defined }} 次。有效不足 95% 不给区间。价格按原三席等额合成，未计实际成交与费用。</small>
            <span v-if="test.sparse" class="ls-alert">样本稀疏。可比数量少于十组或覆盖不足四个入场月。</span>
          </div>
          <h3>首次修复相对 t+17 的位置</h3>
          <div class="ls-table">
            <table aria-label="首次修复时间">
              <thead><tr><th>修复时间</th><th>组数</th><th>可比</th><th>多等</th><th>剩余</th><th>全段</th><th>到期达标</th></tr></thead>
              <tbody>
                <tr v-for="r in test.clocks" :key="r.clock">
                  <td>{{ clocks[r.clock] }}</td><td>{{ r.events }}</td><td>{{ r.n }}</td><td>{{ pct(r.wait) }}</td><td>{{ pct(r.after) }}</td><td>{{ pct(r.tail) }}</td><td>{{ r.big }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p>修复指十日后首次回到入场水平或更高。首次时点只认连续可见路径，断价前已修复的仍计入。到期达到 10% 单独统计，不能倒推十日决定。</p>
        </section>
        <section class="ls-card">
          <h2>逐个开盘核对修复、仍未修复和未知</h2>
          <div class="ls-table">
            <table aria-label="修复时钟">
              <thead><tr><th>开盘</th><th>已修复</th><th>仍未修复</th><th>未知</th><th>从 t+12 至今</th><th>至到期剩余</th></tr></thead>
              <tbody>
                <tr v-for="r in test.profile" :key="r.offset" :class="{ 'pt-focus': r.extra === 5 }">
                  <td>t+{{ r.offset }}</td><td>{{ r.recovered }}</td><td>{{ r.unrecovered }}</td><td>{{ r.unknown }}</td><td>{{ pct(r.wait) }}</td><td>{{ pct(r.remaining) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p>计数覆盖所有符合资格的组。两列涨幅只对三端点可比且当日有价格的组取平均，缺价不按零收益处理。</p>
          <details>
            <summary>逐入场年和行业剔除后的价格样本</summary>
            <div class="ls-table">
              <table aria-label="逐年逐行业剔除">
                <thead><tr><th>剔除</th><th>可比</th><th>入场月</th><th>多等</th><th>剩余</th><th>全段</th><th>到期达标</th></tr></thead>
                <tbody>
                  <tr v-for="r in checks" :key="r.by + r.value">
                    <td>{{ omission(r.by, r.value) }}</td><td>{{ r.n }}</td><td>{{ r.months }}</td><td>{{ pct(r.wait) }}</td><td>{{ pct(r.after) }}</td><td>{{ pct(r.tail) }}</td><td>{{ r.big }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </details>
        </section>
      </template>
      <PatienceReview v-else-if="page === 2" :key="band" :period="period" :initial="focus" />

      <template v-else-if="page === 3">
        <section class="ls-card">
          <h2>名额实际创造的净差 · R − W {{ signed(c.reuse, 2) }} 元</h2>
          <p>R 与 W 对十日亏损且可评分的组合都计划 t+17 开盘退出。只有 R 允许整组卖完后的下一个交易日提前腾位。买入资格在开盘撮合前确定，当日卖款不能用于接入新机会。</p>
          <div class="ls-grid">
            <div><small>提前释放</small><strong>{{ c.freed }} 组</strong><small>共 {{ c.slot_days }} 个名额日</small></div>
            <div><small>新增获配 · {{ c.added }} 组</small><strong>{{ signed(c.new_net, 2) }} 元</strong><small>实际买成 {{ c.filled }} 组</small></div>
            <div><small>挤出原获配 · {{ c.lost }} 组</small><strong>{{ signed(c.displaced, 2) }} 元</strong><small>取被挤出组 W 盈亏的相反数</small></div>
            <div><small>共同获配净差</small><strong>{{ signed(c.common, 2) }} 元</strong><small>保留资金变化的后续影响</small></div>
          </div>
          <p v-if="!changes?.length">本期没有提前释放或改变分配的机会。</p>
          <div v-else class="ls-table">
            <table aria-label="释放与挤出">
              <thead><tr><th>入场 · 点击复查</th><th>分配变化</th><th>R 买成</th><th>提前卖出</th><th>可再用日</th><th>名额日</th><th>R − W／元</th></tr></thead>
              <tbody>
                <tr v-for="a in changes" :key="a.event">
                  <td><button class="ls-jump" @click="inspect(a.event)">{{ eventName(a.event) }}</button></td>
                  <td>{{ !a.original ? '新增' : !a.selected ? '挤出' : '共同获配' }}</td>
                  <td>{{ a.buys }}</td><td>{{ a.exits }}</td><td>{{ a.released ?? '—' }}</td><td>{{ a.slot_days }}</td><td>{{ signed(a.reuse, 2) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
        <section class="ls-card">
          <h2>换一种退出规则，结果差多少？</h2>
          <div class="ls-table">
            <table aria-label="退出规则比较">
              <thead><tr><th>标准账比较</th><th>差额／元</th></tr></thead>
              <tbody>
                <tr><td>R − X · 都腾位，多等五日</td><td>{{ signed(c.timing, 2) }}</td></tr>
                <tr><td>X − L · 都最早退出，允许腾位</td><td>{{ signed(c.early_reuse, 2) }}</td></tr>
                <tr><td>V − U · 全部 t+17 退出，允许腾位</td><td>{{ signed(c.universal, 2) }}</td></tr>
                <tr><td>S − W · 十五日仍亏才提前退出</td><td>{{ signed(c.red, 2) }}</td></tr>
                <tr><td>A − W · 十五日未加速才提前退出</td><td>{{ signed(c.acceleration, 2) }}</td></tr>
              </tbody>
            </table>
          </div>
          <div class="ls-after">
            <b>随机退出 {{ period.random.paths }} 次，其中 {{ period.random.at_least }} 次净盈亏至少达到 R</b>
            <span>中位数 {{ signed(period.random.median, 2) }} 元 · 95% 范围 {{ signed(period.random.low, 2) }} 至 {{ signed(period.random.high, 2) }} 元</span>
            <small>到期未越界且三票可计算的 {{ period.random.pool }} 次机会中，每次随机抽 {{ period.random.planned }} 次替代提前退出对象。池外保留原规则，完整重放后续分配。共 {{ period.random.unique }} 种组合，{{ period.random.equal }} 次与 R 持平。</small>
          </div>
          <p>简单对照包含 K、L、W、X 及全体统一处理的 U 和 V。B 只按上期走弱判断提前退出，可在账户比较中核对。</p>
        </section>
        <section class="ls-card">
          <h2>只取消一次时间止损</h2>
          <p>将一组恢复到持满，其他规则照旧。总变化为重放后相对原 R 的净差，拆成该组直接变化和后续订单变化。不同重放之间不可加总。</p>
          <div class="ls-table">
            <table aria-label="单次反转">
              <thead><tr><th>入场 · 点击复查</th><th>直接／元</th><th>后续／元</th><th>总变化／元</th><th>重放后相对 K／元</th></tr></thead>
              <tbody>
                <tr v-for="x in ranked" :key="x.event">
                  <td><button class="ls-jump" @click="inspect(x.event)">{{ eventName(x.event) }}</button></td>
                  <td>{{ signed(x.direct, 2) }}</td><td>{{ signed(x.downstream, 2) }}</td><td>{{ signed(x.difference, 2) }}</td><td>{{ signed(x.versus, 2) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <details>
            <summary>逐入场年和行业剔除后，从空仓重放账户</summary>
            <div class="ls-table">
              <table aria-label="剔除重放">
                <thead><tr><th>剔除</th><th>R 盈亏</th><th>K 盈亏</th><th>W 盈亏</th><th>R − K</th><th>R − W</th></tr></thead>
                <tbody>
                  <tr v-for="x in period.omissions" :key="x.by + x.value">
                    <td>{{ omission(x.by, x.value) }}</td><td>{{ signed(x.R, 2) }}</td><td>{{ signed(x.K, 2) }}</td>
                    <td>{{ signed(x.W, 2) }}</td><td>{{ signed(x.spread, 2) }}</td><td>{{ signed(x.reuse, 2) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </details>
        </section>
      </template>

      <PatienceAccounts v-else :period="period" :expenses="page === 5" />

      <section v-if="page !== 2" class="ls-card">
        <details>
          <summary>核对研究范围、协议和数据摘要</summary>
          <p>本期行业启动 {{ period.onsets }} 次，具备三席 {{ period.events.length }} 次，原获配 {{ period.admitted }} 次。两轮判断沿用第十一阶段。页面复核归档摘要、时点和账目关系，原始行情与逐笔成交需配合本机档案复算。</p>
          <p>协议 {{ report.protocol }}</p>
          <p>上期报告 {{ report.source.rebound_digest }}</p>
          <p>上期成交 {{ report.source.trades_digest }}</p>
          <p>十日判断 {{ period.forecast_root }}</p>
          <p>十五日确认 {{ period.confirmation_root }}</p>
          <p>等待曲线 {{ report.table_roots.grid }}</p>
          <p>逐日同额 {{ report.table_roots.matched }}</p>
          <p>原名额同额 {{ report.table_roots.locked }}</p>
        </details>
      </section>
    </template>
    <footer>仅供本机历史研究 · 独立前瞻样本为 0 · 不改变准入门槛，不触发交易</footer>
  </article>
</template>

<style scoped>
.patience-study h1,.patience-study h2 {text-wrap:balance}
.three {display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}
.ls-card .three>div {background:var(--wash);padding:14px;border-radius:9px}
.patience-study :deep(.pt-focus) {background:#eaf6f3}
.patience-study :deep(.ls-table) {overscroll-behavior-inline:contain}
.patience-study :deep(details .ls-table) {margin-top:12px}
.patience-study :deep(.ls-table th:first-child),.patience-study :deep(.ls-table td:first-child) {max-width:245px;white-space:normal}
.patience-study :deep(.ls-jump) {width:auto;font-size:13px;padding:5px 8px;color:var(--brand)}
@media(max-width:750px) {
  .three {grid-template-columns:1fr;gap:7px}
  .ls-banner .three>div {display:flex;gap:5px;justify-content:space-between;flex-wrap:wrap;align-items:center}
  nav.ls-switch {display:grid;grid-template-columns:repeat(3,minmax(0,1fr))}
  nav.ls-switch button {padding-inline:0}
  .patience-study :deep(.ls-table th:first-child),.patience-study :deep(.ls-table td:first-child) {min-width:112px}
}
</style>
