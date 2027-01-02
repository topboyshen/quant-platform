<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { money, pct, type Scenario } from './resultLibrary'

type Curve = Pick<Scenario, 'start' | 'end' | 'curve' | 'peak' | 'trough' | 'recovery' | 'drop'>
const props = defineProps<{ dates: string[]; account: Curve; baseline?: number[]; baselineLabel?: string }>()
const last = computed(() => props.dates.length - 1)
const index = ref(last.value)
watch(() => props.account, () => { index.value = last.value })
const points = computed(() => {
  const values = props.account.curve
  const base = props.baseline ?? []
  const lo = Math.min(300000, ...values, ...base), hi = Math.max(300000, ...values, ...base)
  const pad = Math.max(1000, (hi - lo) * .06)
  const y = (v: number) => 200 * (hi + pad - v) / (hi - lo + 2 * pad)
  let high = 300000
  const line = values.map((v, i) => {
    high = Math.max(high, v)
    return { x: (i + 1) / values.length * 1000, y: y(v), dd: 1 - v / high }
  })
  const path = 'M0,' + y(300000) + line.map(p => 'L' + p.x.toFixed(2) + ',' + p.y.toFixed(2)).join('')
  const fixed = 'M0,' + y(300000) + base.map((v,i) => 'L' + line[i].x.toFixed(2) + ',' + y(v).toFixed(2)).join('')
  const at = (day: string) => (props.dates.indexOf(day) + 1) / values.length * 1000
  return { line, path, fixed, origin: y(300000), peak: at(props.account.peak), trough: at(props.account.trough), hi, lo }
})
const active = computed(() => points.value.line[index.value])
function inspect(e: PointerEvent) {
  const rect = (e.currentTarget as SVGElement).getBoundingClientRect()
  index.value = Math.max(0, Math.min(last.value, Math.round((e.clientX - rect.left) / rect.width * (last.value + 1)) - 1))
}
</script>
<template>
  <section class="pub-panel">
    <div class="pub-row">
      <h2>经济净值走势</h2>
      <span class="pub-caption"><i class="zone" /> 最大回撤区间</span>
    </div>
    <div class="legend">
      <b>{{ dates[index] }}</b>
      <span>净值 <b>{{ money(account.curve[index]) }} 元</b></span>
      <span v-if="baseline">{{ baselineLabel ?? '固定 20 日' }} <b>{{ money(baseline[index]) }} 元</b></span>
      <span>距前高 <b>{{ pct(active.dd) }}</b></span>
    </div>
    <div class="chart">
      <svg viewBox="0 0 1000 200" preserveAspectRatio="none" role="img"
           aria-label="全期经济净值，浅橙色为最大回撤区间，拖动下方滑块可逐日读数"
           @pointerdown="inspect" @pointermove="inspect">
        <rect :x="points.peak" y="0" :width="points.trough - points.peak" height="200" fill="#f9e5c9" />
        <path :d="'M0,' + points.origin + 'H1000'" stroke="#8298ad" stroke-dasharray="5 4" vector-effect="non-scaling-stroke" />
        <path v-if="baseline" :d="points.fixed" fill="none" stroke="#615386" stroke-dasharray="6 4" stroke-width="1.8" vector-effect="non-scaling-stroke" />
        <path :d="points.path" fill="none" stroke="#067169" stroke-width="2" vector-effect="non-scaling-stroke" />
        <line :x1="active.x" :x2="active.x" y1="0" y2="200" stroke="#284a64" vector-effect="non-scaling-stroke" />
      </svg>
      <div class="scale"><span>{{ (points.hi / 10000).toFixed(1) }} 万</span><span>{{ (points.lo / 10000).toFixed(1) }} 万</span></div>
    </div>
    <input :key="last" v-model.number="index" aria-label="逐日核对净值" type="range" min="0" :max="last" :aria-valuetext="dates[index] + ' ' + money(account.curve[index]) + ' 元'">
    <div class="pub-row pub-caption"><span>{{ account.start }}</span><span v-if="baseline">绿实线为所选方案，紫虚线为{{ baselineLabel ?? '固定 20 日' }}</span><span v-else>虚线为初始 30 万元</span><span>{{ account.end }}</span></div>
    <p v-if="account.drop > 0">最大回撤从 {{ account.peak }} 到 {{ account.trough }}，峰谷减少 <b>{{ money(account.drop) }} 元</b>。{{ account.recovery ? account.recovery + ' 回到前高。' : '期末尚未回到前高。' }}</p>
    <p v-else>此段历史的每日净值均未低于前高。</p>
  </section>
</template>
<style scoped>
.legend { display:flex; gap:5px 22px; flex-wrap:wrap; color:#456171 }
.legend b { color:#163748 }
.chart { display:grid; grid-template-columns:minmax(0,1fr) 55px; gap:6px; height:clamp(155px,19vw,235px); margin-right:3px; margin-left:5px }
.chart svg { background:#f4f8fa; width:100%; height:100%; cursor:crosshair; touch-action:pan-y }
.scale { display:flex; flex-direction:column; justify-content:space-between; font-size:12px; color:#526878 }
.zone { display:inline-block; height:11px; width:16px; background:#f9e5c9 }
input { width:calc(100% - 59px); margin:0; cursor:pointer; accent-color:#067169 }
</style>
