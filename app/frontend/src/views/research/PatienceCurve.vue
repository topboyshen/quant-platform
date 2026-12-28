<script setup lang="ts">
import { computed, ref } from 'vue'
import { money, pct, signed } from './leaders'
import { gridTiers, timeline, titles, type GridRow, type GridTier, type Period } from './patience'

const props = defineProps<{ period: Period; other: Period; recent: boolean }>()
const tier = ref<GridTier>('standard'), index = ref(5)
const lines = computed(() => [
  { name: '保留原名额', values: timeline(props.period, tier.value, false), color: '#4e668f' },
  { name: '允许腾位', values: timeline(props.period, tier.value, true), color: '#047365' },
])
const bounds = computed(() => {
  const values = lines.value.flatMap(s => s.values.map(x => x.spread))
  return { hi: Math.max(1, ...values), lo: Math.min(-1, ...values) }
})
const x = (i: number) => 50 + 100 * i
const y = (value: number) => 8 + 184 * (bounds.value.hi - value) / (bounds.value.hi - bounds.value.lo)
const path = (v: GridRow[]) => v.map((g, i) => x(i) + ',' + y(g.spread)).join(' ')
const change = (v: number | null) => v === null ? '无前一档' : signed(v, 2) + ' 元'
const highest = (values: GridRow[]) => {
  const profit = Math.max(...values.map(v => v.profit))
  return values.filter(v => v.profit === profit)
}
const compare = computed(() => [props.period, props.other].flatMap(p => gridTiers.map(k => {
  const r = timeline(p, k, true), w = timeline(p, k, false)
  return {
    period: p.from.slice(0, 4), tier: k, peak: highest(r), locked: highest(w),
    fixed: r[5].spread, before: r[5].increment, after: r[6].increment, wait: w[5].spread - w[0].spread,
  }
})))
const peaks = (rows: GridRow[]) => rows.length === 10 ? '全期并列' : rows.map(v => 't+' + v.offset).join('、')
function probe(ev: PointerEvent) {
  const box = (ev.currentTarget as SVGElement).getBoundingClientRect()
  index.value = Math.min(9, Math.max(0, Math.floor(10 * (ev.clientX - box.left) / box.width)))
}
</script>

<template>
  <section class="ls-card">
    <div class="ls-row">
      <h2>多等一天，账户多赚或少赚多少？</h2>
      <label>等待情景
        <select v-model="tier" aria-label="等待情景">
          <option v-for="k in gridTiers" :key="k" :value="k">{{ titles[k] }}</option>
        </select>
      </label>
    </div>
    <p>行业确认收盘为 t。原三席从 t+1 开盘到 t+11 开盘仍亏且证据齐全，最早可在 t+12 退出。固定方案多等 5 个交易间隔，计划 t+17 退出。两条线都减去同档持满至 t+21 的 K，金额已扣交易费用。</p>
    <div class="ls-row">
      <span v-for="s in lines" :key="s.name" class="legend"><i :style="{ background: s.color }" />{{ s.name }}</span>
      <small>金线为固定方案 · 圆环为历史最高 · 实心点为当前选择</small>
    </div>
    <div class="curve">
      <div class="scale"><span>{{ signed(bounds.hi) }}</span><span>元</span><span>{{ signed(bounds.lo) }}</span></div>
      <div class="plot">
        <svg viewBox="0 0 1000 200" preserveAspectRatio="none" role="img" aria-label="各计划退出日相对持满的净差，水平虚线为零" @pointermove="probe" @pointerdown="probe">
          <line v-for="i in 10" :key="i" :x1="x(i - 1)" :x2="x(i - 1)" y1="0" y2="200" stroke="#e2ebef" vector-effect="non-scaling-stroke" />
          <line x1="0" x2="1000" :y1="y(0)" :y2="y(0)" stroke="#8299a8" stroke-dasharray="4 4" vector-effect="non-scaling-stroke" />
          <line x1="550" x2="550" y1="0" y2="200" stroke="#c38c24" stroke-width="2" vector-effect="non-scaling-stroke" />
          <line v-if="index !== 5" :x1="x(index)" :x2="x(index)" y1="0" y2="200" stroke="#163748" vector-effect="non-scaling-stroke" />
          <polyline v-for="(s, i) in lines" :key="s.name" :points="path(s.values)" :stroke="s.color" :stroke-dasharray="i ? undefined : '6 4'" stroke-width="2.5" fill="none" vector-effect="non-scaling-stroke" />
        </svg>
        <template v-for="s in lines" :key="s.name">
          <i v-for="v in highest(s.values)" :key="v.offset" class="peak" :style="{ left: x(v.extra) / 10 + '%', top: y(v.spread) / 2 + '%', borderColor: s.color }" />
          <i class="point" :style="{ left: x(index) / 10 + '%', top: y(s.values[index].spread) / 2 + '%', background: s.color }" />
        </template>
      </div>
      <div class="ticks">多等</div>
      <div class="days" aria-label="多等交易日数">
        <button v-for="v in lines[0].values" :key="v.offset" :aria-label="'多等 ' + v.extra + ' 日'" :aria-pressed="index === v.extra" @click="index = v.extra">{{ v.extra }}</button>
      </div>
    </div>
    <div class="ls-row" aria-live="polite">
      <b>多等 {{ index }} 日 · 计划 t+{{ index + 12 }} {{ index === 5 ? '· 固定方案' : index === 9 ? '· 持满' : '' }}</b>
      <small>腾位相对保留名额 {{ signed(lines[1].values[index].profit - lines[0].values[index].profit, 2) }} 元</small>
    </div>
    <div class="ls-grid ls-two">
      <div v-for="s in lines" :key="s.name">
        <b :style="{ color: s.color }">{{ s.name }} · 相对 K</b>
        <strong>{{ signed(s.values[index].spread, 2) }} 元</strong>
        <span>比前一档 {{ change(s.values[index].increment) }}</span>
        <small>净盈亏 {{ signed(s.values[index].profit, 2) }} 元 · 费用 {{ money(s.values[index].costs, 2) }} 元</small>
        <small>最大回撤 {{ pct(s.values[index].drawdown) }} · 释放 {{ s.values[index].slot_days }} 个名额日</small>
        <small>历史最高 {{ peaks(highest(s.values)) }} · 相对 K {{ signed(highest(s.values)[0].spread, 2) }} 元</small>
      </div>
    </div>
    <p>仅比较历史敏感性。每档从相同本金独立重放，最高点不参与选期或晋级。延迟情景会推迟买入与提前退出，原到期日不动。</p>
    <details>
      <summary>查看十个开盘的明细</summary>
      <div v-for="s in lines" :key="s.name" class="ls-table">
        <h3>{{ s.name }}</h3>
        <table aria-label="等待明细">
          <thead><tr><th>计划退出</th><th>相对 K／元</th><th>较前一档</th><th>每万元日／元</th><th>平均仓位</th><th>回撤</th><th>获配</th><th>腾位</th><th>买成</th><th>受阻</th><th>重试</th><th>余仓</th></tr></thead>
          <tbody>
            <tr v-for="g in s.values" :key="g.extra" :class="{ 'pt-focus': g.extra === 5 }">
              <td>t+{{ g.offset }}</td><td>{{ signed(g.spread, 2) }}</td><td>{{ g.increment === null ? '—' : signed(g.increment, 2) }}</td>
              <td>{{ g.efficiency === null ? '—' : signed(g.efficiency, 2) }}</td><td>{{ pct(g.mean_exposure) }}</td><td>{{ pct(g.drawdown) }}</td>
              <td>{{ g.admitted }}</td><td>{{ g.freed }}</td><td>{{ g.buys }}</td><td>{{ g.blocked }}</td><td>{{ g.retries }}</td><td>{{ g.open_lots }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </details>
  </section>
  <section class="ls-card">
    <h2>固定方案与两侧相邻日 · 跨期对照</h2>
    <p>先列{{ recent ? '主样本' : '早期反证' }}。左邻列为从 4 日增至 5 日的腾位账户增量，右邻列为从 5 日增至 6 日的增量。金额单位为元。</p>
    <div class="ls-table">
      <table aria-label="跨期对照">
        <thead><tr><th>起始年 · 情景</th><th>R − K</th><th>W − L</th><th>4 → 5 日</th><th>5 → 6 日</th><th>腾位最高</th><th>原名额最高</th></tr></thead>
        <tbody>
          <tr v-for="row in compare" :key="row.period + row.tier" :class="{ 'pt-focus': row.period === compare[0].period && row.tier === tier }">
            <td>{{ row.period }} · {{ row.tier === 'standard' ? '标准' : row.tier === 'double' ? '费用翻倍' : '全部延迟' }}</td>
            <td>{{ signed(row.fixed, 2) }}</td><td>{{ signed(row.wait, 2) }}</td>
            <td>{{ signed(row.before!, 2) }}</td><td>{{ signed(row.after!, 2) }}</td><td>{{ peaks(row.peak) }}</td><td>{{ peaks(row.locked) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<style scoped>
.curve {display:grid;grid-template-columns:auto 1fr;gap:5px}
.scale {display:flex;flex-direction:column;justify-content:space-between;text-align:right}
.scale,.ticks {color:var(--muted);font-size:12px}
.ticks {align-self:center;text-align:right}
.legend {display:inline-flex;align-items:center;gap:7px}
.legend i {height:4px;width:22px;border-radius:5px}
.plot {position:relative}
.plot svg {display:block;cursor:crosshair;touch-action:pan-y;width:100%;height:clamp(155px,22vw,225px)}
.peak,.point {position:absolute;transform:translate(-50%,-50%);background:white;pointer-events:none;border-radius:50%;width:17px;height:17px;border:2px solid}
.point {width:7px;height:7px;border:none}
.days {display:grid;grid-template-columns:repeat(10,1fr)}
.days button {background:none;border-color:transparent;color:var(--muted);padding:4px 0}
.days button:nth-child(6) {border-color:#c38c24}
.days button[aria-pressed=true] {background:var(--brand);color:white}
</style>
