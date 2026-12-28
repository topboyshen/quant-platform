<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { pct, reasons, signed } from './leaders'
import { states } from './rebound'
import { clocks, type Period } from './patience'

const props = defineProps<{ period: Period; initial: string }>()
const focus = ref(props.initial), step = ref(0)
const all = ref(!!props.initial), rated = ref(!props.initial)
const steps = ['十日判断', '十五日确认', '到期揭晓']
const options = computed(() => props.period.events.filter(e =>
  (all.value || e.admission === 'admitted') && (!rated.value || e.eligible)))
const e = computed(() => options.value.find(x => x.event === focus.value) ?? options.value[0])
const at = computed(() => options.value.indexOf(e.value))
const a = computed(() => props.period.cases.standard.attribution.find(x => x.event === e.value?.event))
watch([focus, rated, all], () => { step.value = 0 }, { flush: 'sync' })
const vote = (v: boolean | null) => v === null ? '缺证据' : v ? '通过' : '未通过'
const confirm = (v: boolean | null) => v === null ? '待确认' : v ? '是' : '否'
const when = (v: number | null) => v === null ? (e.value.complete ? '未发生' : '未知') : 't+' + (v + 1)

// Bound the chart and labels only by information inside the currently visible prefix.
const chart = computed(() => {
  const row = e.value
  const visible = !row ? [] : step.value === 0 ? row.prefix : step.value === 1 ? row.later.curve : row.curve
  const values = visible.filter((v): v is number => v !== null)
  const lo = Math.min(-.01, ...values), hi = Math.max(.01, ...values)
  const y = (v: number) => 7 + 156 * (hi - v) / (hi - lo)
  const points = visible.map((v, i) => ({ v, i, x: 6 + i * 34, y: v === null ? null : y(v) }))
  const path = points.map(({ x, y }, i) => y === null ? '' : (i && points[i - 1].v !== null ? 'L' : 'M') + x + ',' + y).join(' ')
  const end = points[points.length - 1]
  return { points, end, path, lo, hi, zero: y(0) }
})
</script>

<template>
  <section class="ls-card">
    <div class="ls-row">
      <div class="ls-switch" aria-label="复查范围">
        <button :aria-pressed="!all" @click="all = false">原分配</button>
        <button :aria-pressed="all" @click="all = true">全部机会</button>
      </div>
      <label class="rated"><input v-model="rated" type="checkbox">仅十日亏损可评分</label>
    </div>
    <div v-if="e && a" class="ls-row">
      <select :value="e.event" aria-label="研究机会" @change="focus = ($event.target as HTMLSelectElement).value">
        <option v-for="x in options" :key="x.event" :value="x.event">{{ x.entry }} · {{ x.name }} · {{ x.etf }}</option>
      </select>
      <div class="ls-switch">
        <button :disabled="!at" @click="focus = options[at - 1].event">上一次</button>
        <button :disabled="at + 1 === options.length" @click="focus = options[at + 1].event">下一次</button>
      </div>
    </div>
    <p v-else>当前范围没有可复查的机会。可切换到全部机会或取消筛选。</p>
    <template v-if="e && a">
      <div class="ls-row">
        <h2>{{ e.name }} · {{ e.signal }} 收盘确认</h2>
        <small>第 {{ at + 1 }} / {{ options.length }} 组 · 原名额{{ reasons[e.admission] }}</small>
      </div>
      <p>{{ e.entry }} 开盘起观察原三席。{{ e.names.map((name, i) => name + ' ' + e.codes[i]).join('、') }}。R {{ a.selected ? '已获配' : '未获配' }}，实际买成 {{ a.buys }} 席。</p>
      <div class="ls-switch" aria-label="逐步揭晓">
        <button v-for="(label, i) in steps" :key="label" :aria-pressed="i === step" :disabled="i > step + 1" @click="step = i">{{ label }}</button>
      </div>
      <div class="ls-after">
        <b>t+11 日后判断 · {{ e.asof ?? '样本未到' }} · 十日 {{ pct(e.ten) }} · {{ states[e.state] }}</b>
        <span v-if="e.eligible">R 与 W 已确定计划在 t+17 开盘尝试退出。第二轮证据只影响 S 与 A。</span>
        <span v-else>未满足十日亏损且可评分条件。R、W、S 与 A 沿用 t+21 到期计划。</span>
        <small>波动收窄 {{ vote(e.tight) }} · 低点抬高或持平 {{ vote(e.floor) }} · 行业延续 {{ vote(e.breadth) }} · 同行有效 {{ e.review.valid }} / {{ e.review.eligible }}</small>
      </div>
      <div v-if="step >= 1" data-testid="second" class="ls-after">
        <b>t+16 日后确认 · {{ e.later.asof ?? '样本未到' }} · 十五日 {{ pct(e.later.curve[15]) }}</b>
        <span>完整路径仍亏 {{ confirm(e.red) }} · 已加速 {{ confirm(e.later.active) }}</span>
        <small>S {{ e.eligible && e.red === true ? '计划 t+17 退出' : '持至到期' }} · A {{ e.eligible && e.later.active === false ? '计划 t+17 退出' : '持至到期' }}。缺证据时不提前退出。</small>
      </div>
      <div class="ls-row">
        <h3>原三席等额涨幅 · 截至 t+{{ chart.points.length }} 开盘</h3>
        <span>{{ pct(chart.end.v) }}</span>
      </div>
      <div class="ls-axis">
        <div><span>{{ pct(chart.hi) }}</span><span>{{ pct(chart.lo) }}</span></div>
        <svg viewBox="0 0 692 170" preserveAspectRatio="none" role="img" :aria-label="'三席路径，仅显示前 ' + chart.points.length + ' 个开盘'">
          <rect v-if="step < 2" :x="chart.end.x + 4" y="0" :width="688 - chart.end.x" height="170" fill="#edf3f6" />
          <line x1="0" x2="692" :y1="chart.zero" :y2="chart.zero" stroke="#8299a8" stroke-dasharray="5 4" vector-effect="non-scaling-stroke" />
          <line v-if="step === 2" x1="550" x2="550" y1="0" y2="170" stroke="#c38c24" vector-effect="non-scaling-stroke" />
          <path :d="chart.path" stroke="#047365" stroke-width="2.5" fill="none" vector-effect="non-scaling-stroke" />
          <template v-for="point in chart.points" :key="point.i">
            <circle v-if="point.y !== null" :cx="point.x" :cy="point.y" r="3" fill="#047365" />
          </template>
        </svg>
      </div>
      <small>横轴为 t+1 至 t+21 的开盘。虚线为入场水平，断开处缺价。{{ step === 2 ? '金线为计划退出开盘。' : '灰区尚未揭晓。' }}</small>
      <details :key="step">
        <summary>逐日查看已揭晓的开盘</summary>
        <div class="ls-table">
          <table aria-label="已知开盘路径">
            <thead><tr><th>开盘</th><th>日期</th><th>等额涨幅</th></tr></thead>
            <tbody><tr v-for="v in chart.points" :key="v.i"><td>t+{{ v.i + 1 }}</td><td>{{ e.dates[v.i] ?? '样本未到' }}</td><td>{{ pct(v.v) }}</td></tr></tbody>
          </table>
        </div>
      </details>
    </template>
  </section>
  <section v-if="e && a && step === 2" data-testid="reveal" class="ls-card">
    <h2>{{ e.clock === 'other' ? '不属于十日亏损可评分组' : clocks[e.clock] }} · 到期 {{ pct(e.whole) }}</h2>
    <div class="ls-grid">
      <div><small>多等 · t+12 → t+17</small><strong>{{ pct(e.waiting) }}</strong></div>
      <div><small>剩余 · t+17 → t+21</small><strong>{{ pct(e.after) }}</strong></div>
      <div><small>全段 · t+12 → t+21</small><strong>{{ pct(e.tail) }}</strong></div>
      <div><small>到期至少上涨 10%</small><strong>{{ confirm(e.big) }}</strong></div>
    </div>
    <p>十日后首次修复 {{ when(e.recover) }} · 首次加速 {{ when(e.burst) }} · 首次达到 10% {{ when(e.reach) }}。中间缺价后停止判定首次时点，可用端点仍单独列示。</p>
    <div class="ls-after">
      <b>R 实际提前卖出 {{ a.exits }} / {{ a.buys }} 席 · {{ a.released ? a.released + ' 起腾位' : '未提前释放名额' }}</b>
      <span>R 净盈亏 {{ signed(a.R, 2) }} 元 · K 净盈亏 {{ signed(a.K, 2) }} 元 · 相对净差 {{ signed(a.total, 2) }} 元</span>
      <small>首次可退就退 {{ signed(a.exit, 2) }} 元 · 再等五日 {{ signed(a.wait, 2) }} 元 · 腾位 {{ signed(a.reuse, 2) }} 元</small>
    </div>
    <p>价格路径按原三席等额计算。账户另受入场资格、实际成交、可用资金和费用影响。未获配或未买成的账户对本组贡献为零。</p>
  </section>
</template>

<style scoped>
.rated {display:flex;gap:6px;align-items:center}
.rated input {accent-color:var(--brand)}
.ls-axis svg {cursor:default}
button:disabled {opacity:.5;cursor:default}
</style>
