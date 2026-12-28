<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { type Band } from './industry'
import { money, pct } from './leaders'
import { amount, charge, controls, labels, rolling, tiers, titles, tone, type Control, type Period, type Tier } from './competition'

const props = defineProps<{ tier: Tier; band: Band; bands: Record<Band, Period> }>()
const expense = defineModel<number>('expense', { required: true })
const benchmark = defineModel<Control>('benchmark', { required: true })
const current = computed(() => props.bands[props.band].cases[props.tier])
const refCase = computed(() => current.value.benchmarks[benchmark.value])
const pair = computed(() => current.value.equal[benchmark.value])
const cost = computed(() => refCase.value.costs[expense.value])
const options = computed(() => refCase.value.costs.slice(0, 8))
const max = computed(() => Math.max(1, ...options.value.flatMap(c => [Math.abs(c.edge), Math.abs(c.matched_edge)])))
const rows = computed(() => rolling(current.value, benchmark.value, expense.value))
const index = ref(0), solo = ref(true)
watch(() => props.band, () => { index.value = 0 })
const selected = computed(() => rows.value[index.value] ?? rows.value[0])
const windowMax = computed(() => Math.max(1, ...rows.value.map(w => Math.abs(w.edge))))
const stress = computed(() => (['recent', 'early'] as const).flatMap(band => tiers.map(k => {
  const z = props.bands[band].cases[k]
  return { band, k, fee: z.benchmarks[benchmark.value].costs[expense.value], dd: z.stats.C.drawdown, raw: z.equal[benchmark.value] }
})))
const range = (low: number, high: number) => amount(low) + ' 至 ' + amount(high)
const bar = (v: number) => ({
  left: 50 + Math.min(0, 49 * v / max.value) + '%', width: 49 * Math.abs(v) / max.value + '%',
})
const relative = (x: number) => x > 0 ? '领先' : x < 0 ? '落后' : '持平'
</script>

<template>
  <section class="ls-card">
    <div class="ls-row">
      <h2>把时间也算进去，还能领先吗？</h2>
      <label>经济对照
        <select v-model="benchmark" aria-label="经济对照">
          <option v-for="b in controls" :key="b" :value="b">{{ b }} · {{ labels[b] }}</option>
        </select>
      </label>
      <label>新增个人开支
        <select v-model="expense" aria-label="新增个人开支">
          <option v-for="(c, i) in options" :key="i" :value="i">{{ charge(c) }}</option>
        </select>
      </label>
    </div>
    <div class="cs-three" aria-live="polite" data-testid="cost-results">
      <div>
        <small>实际净差扣开支 · C − {{ benchmark }}</small>
        <strong :class="tone(cost.edge)">{{ amount(cost.edge) }} 元</strong>
        <small>原差 {{ amount(pair.actual) }} − 开支终值 {{ money(cost.future, 2) }}</small>
      </div>
      <div>
        <small>同额净差扣开支 · 静态估算</small>
        <strong :class="tone(cost.matched_edge)">{{ amount(cost.matched_edge) }} 元</strong>
        <small>同额 {{ amount(pair.matched) }} − 同一终值 {{ money(cost.future, 2) }}</small>
      </div>
      <div>
        <small>C 扣名义开支后净盈亏</small>
        <strong :class="tone(cost.profit)">{{ amount(cost.profit) }} 元</strong>
        <small>原盈亏 {{ amount(current.stats.C.profit) }} − 开支 {{ money(cost.nominal, 2) }}</small>
      </div>
    </div>
    <p>名额按确认日信号预留。同一开盘先模拟卖旧仓再买入，能否卖成可能影响可用仓位和预算。当日卖款不可用，集合竞价的实际可执行性未核实。</p>
    <p>{{ refCase.economics.months }} 个完整月，每月现金 {{ money(cost.monthly / 2) }} 元、时间折价 {{ money(cost.monthly / 2) }} 元，期初另计 {{ money(cost.upfront) }} 元。绝对盈亏扣名义总额。相对净差按 {{ benchmark }} 从每笔开支时点到期末的净值变化折算。各口径只扣一次，未完月只计净值。</p>
    <div class="ls-row">
      <h3>点选月费查看影响 · 元</h3>
      <div class="key"><i />实际净差<i />同额净差<span>中线为零</span></div>
    </div>
    <div class="scale" aria-label="月费与扣费后净差">
      <button v-for="(c, i) in options" :key="i" :aria-pressed="expense === i" :aria-label="charge(c)" @click="expense = i">
        <span>{{ c.upfront ? '100＋600' : money(c.monthly) }}</span>
        <span class="track"><i :style="bar(c.edge)" /><i :style="bar(c.matched_edge)" /></span>
        <span>{{ amount(c.edge) }}</span>
      </button>
    </div>
    <p>条形末列显示扣开支后的实际净差。最后一档含期初 600 元。若期初不另付，相对 {{ benchmark }} 的月开支盈亏平衡点为 <b>{{ money(refCase.economics.break_even, 2) }} 元</b>。{{ refCase.economics.break_even < 0 ? '负值表示零新增开支已落后。' : '该点只衡量相对净差，仍需单看 C 是否赚钱。' }}</p>
    <div class="ls-table">
      <table aria-label="三组经济对照">
        <thead><tr><th>同一开支档 · 元</th><th>扣后实际差</th><th>扣后同额差</th><th>月费平衡点</th><th>领先窗口</th><th>非重叠领先</th></tr></thead>
        <tbody>
          <tr v-for="b in controls" :key="b" :class="{ 'cs-focus': benchmark === b }">
            <td><button class="ls-jump" :aria-pressed="benchmark === b" @click="benchmark = b">C − {{ b }}</button></td>
            <td>{{ amount(current.benchmarks[b].costs[expense].edge) }}</td>
            <td>{{ amount(current.benchmarks[b].costs[expense].matched_edge) }}</td>
            <td>{{ money(current.benchmarks[b].economics.break_even, 2) }}</td>
            <td>{{ current.benchmarks[b].costs[expense].wins }} / {{ rows.length }}</td>
            <td>{{ current.benchmarks[b].costs[expense].solo_wins }} / {{ cost.solo_total }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p>以确认收盘为 t。C 和 R 都在 t+11 收盘后检查原三席，十个间隔后仍亏且证据齐全才计划在 t+17 提前卖出。K 持满至 t+21，V 统一在 t+17 尝试退出。R、K、V 均按行业 ETF 六十日涨幅从高到低入场。R 为固定主对照，切换只用于核对。各档是假设开支，个人实际全成本仍未知。</p>
  </section>

  <section class="ls-card">
    <h2>换个起点，还能连续赚到吗？</h2>
    <div class="cs-three">
      <div><small>扣后领先 {{ benchmark }}</small><strong>{{ cost.wins }} / {{ rows.length }} 窗</strong></div>
      <div><small>扣后 C 盈利且领先</small><strong>{{ cost.both_wins }} / {{ rows.length }} 窗</strong></div>
      <div><small>只看非重叠窗口 · 领先</small><strong>{{ cost.solo_wins }} / {{ cost.solo_total }} 窗</strong></div>
    </div>
    <p>每个完整月用 30 万元空仓重新开始，独立重算十二个月的名额和开支。图中每根柱为 C − {{ benchmark }} 扣开支后净差，中线为零。自首月起每隔十二个月取一窗，以金点标出。相邻窗口共享十一个月，不能当成独立样本。</p>
    <div class="windows">
      <button v-for="(w, i) in rows" :key="w.start" :aria-label="w.start + ' 起十二个月，净差 ' + amount(w.edge) + ' 元'" :aria-pressed="selected.start === w.start" @click="index = i" @focus="index = i">
        <i :class="{ loss: w.edge < 0 }" :style="{ height: Math.abs(w.edge) * 42 / windowMax + '%', bottom: 50 + Math.min(w.edge, 0) * 42 / windowMax + '%' }" />
        <span v-if="w.standalone" />
      </button>
    </div>
    <div class="ls-row">
      <small>{{ rows[0].start }}</small>
      <input v-model.number="index" type="range" aria-label="滚动起始月" :aria-valuetext="selected.start" min="0" :max="rows.length - 1">
      <small>{{ rows[rows.length - 1].start }}</small>
    </div>
    <div class="ls-after" aria-live="polite" data-testid="window">
      <b>{{ selected.start }} 至 {{ selected.through }} · {{ selected.standalone ? '非重叠窗口' : '重叠窗口' }}</b>
      <span>扣后实际净差 <b :class="tone(selected.edge)">{{ amount(selected.edge) }} 元</b> · C 扣后盈亏 {{ amount(selected.profit) }} 元</span>
      <small>原净差 {{ amount(selected.spread) }} 元，开支终值 {{ money(selected.future, 2) }} 元。</small>
    </div>
    <div class="ls-row">
      <h3>逐窗核对 · 元</h3>
      <div class="ls-switch">
        <button :aria-pressed="solo" @click="solo = true">仅非重叠</button>
        <button :aria-pressed="!solo" @click="solo = false">全部窗口</button>
      </div>
    </div>
    <div class="ls-table">
      <table aria-label="十二个月窗口">
        <thead><tr><th>开始至结束</th><th>扣后实际差</th><th>C 扣后盈亏</th><th>开支终值</th><th>对照结果</th></tr></thead>
        <tbody>
          <tr v-for="w in rows.filter(w => !solo || w.standalone)" :key="w.start" :class="{ 'cs-focus': w === selected }">
            <td>{{ w.start }} 至 {{ w.through }}</td><td>{{ amount(w.edge) }}</td><td>{{ amount(w.profit) }}</td>
            <td>{{ money(w.future, 2) }}</td><td>{{ relative(w.edge) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
  <section class="ls-card">
    <h2>扣费后的领先，对样本和执行有多敏感？</h2>
    <div class="ls-table">
      <table aria-label="连续月重抽">
        <thead><tr><th>连续月块</th><th>实际差 · 扣个人开支后</th><th>同额差 · 扣个人开支前</th></tr></thead>
        <tbody>
          <tr v-for="(x, i) in pair.intervals" :key="x.block" :class="{ 'cs-focus': !i }">
            <td>{{ x.block }} 个月{{ i ? '' : ' · 主检验' }}</td>
            <td>{{ range(refCase.costs[i * 8 + expense].low, refCase.costs[i * 8 + expense].high) }}</td>
            <td>{{ range(x.low, x.high) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p>C − {{ benchmark }}，单位为元。只取完整月，保留空仓月。每档按连续月份重抽 10,000 次，展示中间 95% 区间。实际差按月复合并重算开支终值，同额差按月合计。{{ cost.low <= 0 && cost.high >= 0 ? '四个月块区间包含零，无法确认稳定领先。' : '区间仅反映历史样本的波动。' }}重抽不会增加独立样本。</p>
    <details>
      <summary>核对两期五个执行情景 · {{ charge(cost) }}</summary>
      <div class="ls-table">
        <table aria-label="两期执行压力">
          <thead><tr><th>时期与情景</th><th>原实际差</th><th>原同额差</th><th>扣后实际差</th><th>扣后同额差</th><th>C 扣后盈亏</th><th>C 回撤</th></tr></thead>
          <tbody>
            <tr v-for="r in stress" :key="r.band + r.k" :class="{ 'cs-focus': band === r.band && tier === r.k }">
              <td>{{ r.band === 'recent' ? '近期' : '早期' }} · {{ titles[r.k] }}</td>
              <td>{{ amount(r.raw.actual) }}</td><td>{{ amount(r.raw.matched) }}</td>
              <td>{{ amount(r.fee.edge) }}</td><td>{{ amount(r.fee.matched_edge) }}</td>
              <td>{{ amount(r.fee.profit) }}</td><td>{{ pct(r.dd) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p>单独对 C 加压时，差值包含执行变化。买入延迟不重新选股，提前退出延迟不改变原到期日。</p>
    </details>
  </section>
  <section class="ls-card">
    <h2>另算提款 · 每月取 3 万元</h2>
    <p>全年拟取 36 万元，允许动用 30 万元本金，应收款不能提款。每窗另起账户，重算名额。提款不算收益，个人开支不从这些账户扣除。</p>
    <div class="ls-grid ls-two">
      <div v-for="b in (['C', benchmark] as const)" :key="b">
        <small>{{ b }} · {{ labels[b] }} · 缺口中位数</small>
        <strong>{{ money(current.payouts[b].median_gap, 2) }} 元</strong>
        <span>足额 {{ current.payouts[b].full }} / {{ rows.length }} 窗 · 足额且保本 {{ current.payouts[b].preserve }} 窗</span>
      </div>
    </div>
    <details>
      <summary>全部提款窗口 · 足额后期末至少 30 万元才算保本</summary>
      <div class="ls-table">
        <table aria-label="提款明细">
          <thead><tr><th>起始月</th><th>C 实取</th><th>C 缺口</th><th>C 期末</th><th>{{ benchmark }} 实取</th><th>{{ benchmark }} 缺口</th><th>{{ benchmark }} 期末</th></tr></thead>
          <tbody>
            <tr v-for="w in current.windows" :key="w.start" :class="{ 'cs-focus': w.standalone }">
              <td>{{ w.start }}{{ w.standalone ? ' · 非重叠' : '' }}</td>
              <td>{{ money(w.C_paid, 2) }}</td><td>{{ money(w.C_gap, 2) }}</td><td>{{ money(w.C_nav, 2) }}</td>
              <td>{{ money(w[`${benchmark}_paid`], 2) }}</td><td>{{ money(w[`${benchmark}_gap`], 2) }}</td><td>{{ money(w[`${benchmark}_nav`], 2) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </details>
  </section>
</template>

<style scoped>
.key {display:flex;align-items:center;gap:6px;color:var(--muted);font-size:13px;flex-wrap:wrap}
.key span {margin-left:7px}
.key i,.track i {border-radius:2px;background:var(--brand);width:18px;height:8px}
.key i+i,.track i+i {background:#596fa1}
.scale button {width:100%;display:grid;grid-template-columns:85px 1fr 115px;align-items:center;background:transparent;gap:10px;
  padding:5px 10px;border-color:transparent;font-size:14px;text-align:right}
.scale button:hover,.windows button:hover {background:var(--wash)}
.scale button[aria-pressed=true],.windows button[aria-pressed=true] {border-color:var(--brand);background:#edfaf6}
.track {position:relative;height:24px}
.track::before {content:'';position:absolute;top:-6px;bottom:-6px;left:50%;border-left:1px solid #a6bbbb}
.track i {position:absolute;top:3px}
.track i+i {top:13px}
.windows {display:flex;height:170px;position:relative}
.windows::after {content:'';position:absolute;top:50%;width:100%;border-top:1px solid #597582;pointer-events:none}
.windows button {position:relative;flex:1;border-color:transparent;padding:0}
.windows i {position:absolute;left:14%;width:72%;background:var(--brand)}
.windows .loss {background:#b75d42}
.windows span {position:absolute;top:3px;width:7px;height:7px;left:50%;transform:translateX(-50%);border-radius:50%;background:#bc7611}
input {flex:1;accent-color:var(--brand);cursor:pointer}
@media(max-width:600px){
  .scale button {grid-template-columns:56px 1fr 87px;gap:4px;font-size:12px;padding:7px 3px}
}
</style>
