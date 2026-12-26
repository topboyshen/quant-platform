<script setup lang="ts">
import { computed, ref } from 'vue'
import type { Scenario } from './sources'

type Mark = Pick<Scenario['months'][number], 'm_end' | 'e_end' | 'month' | 'through' | 'complete'>
const props = defineProps<{ rows: Mark[]; initial: number }>()
const index = ref(props.rows.length - 1)
const row = computed(() => props.rows[index.value])
const path = computed(() => {
  const pairs = [[props.initial, props.initial], ...props.rows.map(m => [m.m_end, m.e_end])]
  const values = pairs.flat()
  const step = Math.max(1000, Math.ceil((Math.max(...values) - Math.min(...values)) / 40000) * 10000)
  const low = Math.floor(Math.min(...values) / step) * step
  const count = Math.max(1, Math.ceil((Math.max(...values) - low) / step))
  const x = (i: number) => 59 + i / props.rows.length * 654
  const y = (n: number) => 208 - (n - low) / (step * count) * 186
  const ticks = Array.from({ length: count + 1 }, (_, i) => low + i * step)
  const lines = [0, 1].map(k => pairs.map((p, i) => x(i) + ',' + y(p[k])).join(' '))
  const years = props.rows.map((m, i) => ({ text: m.month.slice(0, 4), x: x(i + 1), month: m.month }))
    .filter(t => t.month.endsWith('-01'))
  return { ticks, lines, years, x, y }
})
const money = (n: number) => n.toLocaleString('zh-CN', { maximumFractionDigits: 0 })
function point(event: MouseEvent) {
  const rect = (event.currentTarget as SVGElement).getBoundingClientRect()
  const relative = ((event.clientX - rect.left) / rect.width * 740 - 59) / 654
  index.value = Math.max(0, Math.min(props.rows.length - 1, Math.round(relative * props.rows.length) - 1))
}
</script>

<template>
  <figure>
    <figcaption>
      <strong>期末资产走势</strong>
      <span><i></i>动量 <i class="ew"></i>等权</span>
    </figcaption>
    <svg viewBox="0 0 740 242" role="img" aria-label="同一风险规则下，动量与等权账户月末资产，单位万元" @click="point">
      <g v-for="n in path.ticks" :key="n">
        <line x1="59" x2="713" :y1="path.y(n)" :y2="path.y(n)" stroke="#dbe6e8" />
        <text x="49" :y="path.y(n)+5" text-anchor="end">{{ n / 10000 }}万</text>
      </g>
      <text v-for="t in path.years" :key="t.month" :x="t.x" y="232" text-anchor="middle">{{ t.text }}</text>
      <polyline :points="path.lines[1]" fill="none" stroke="#6579a5" stroke-width="2.8" stroke-linejoin="round" />
      <polyline :points="path.lines[0]" fill="none" stroke="#08776c" stroke-width="3.5" stroke-linejoin="round" />
      <line :x1="path.x(index+1)" :x2="path.x(index+1)" y1="16" y2="212" stroke="#517073" stroke-dasharray="4 3" />
      <circle :cx="path.x(index+1)" :cy="path.y(row.e_end)" r="5" fill="#6579a5" stroke="white" />
      <circle :cx="path.x(index+1)" :cy="path.y(row.m_end)" r="5" fill="#08776c" stroke="white" />
    </svg>
    <input v-model.number="index" aria-label="选择估值月份" type="range" min="0" :max="rows.length-1" />
    <output>
      <span>{{ row.through }}{{ row.complete ? '' : ' · 未完月' }}</span>
      <span>动量 <b>{{ money(row.m_end) }}</b></span>
      <span>等权 <b>{{ money(row.e_end) }}</b></span>
      <span>累计差 <b>{{ money(row.m_end-row.e_end) }}</b> 元</span>
    </output>
  </figure>
</template>

<style scoped>
figure { margin:0; min-width:0 }
figcaption, output { display:flex; flex-wrap:wrap; gap:8px 16px; align-items:center; justify-content:space-between }
figcaption strong { font-size:17px }
figcaption span, output { font-size:13px; color:#486073 }
i { display:inline-block; width:14px; height:3px; border-radius:2px; background:#08776c; margin:0 6px 3px 16px }
i.ew { background:#6579a5 }
svg { width:100%; display:block; cursor:crosshair; margin:8px 0 0 }
text { fill:#53677b; font:14px system-ui,sans-serif }
input { width:88.38%; margin:4px 0 12px 8%; accent-color:#08776c; cursor:pointer }
output b { color:#153446 }
@media (max-width:640px) { text {font-size:19px} output {display:grid;grid-template-columns:auto auto; font-size:12px} }
</style>
