<script setup lang="ts">
import { computed, ref } from 'vue'
import { money } from './resultLibrary'
import type { Valuation } from './ledgerValuation'

const props = defineProps<{ series: Valuation['series']; capital: number }>()
const index = ref<number>()
const graph = computed(() => {
  const values = props.series.map(p => p.equity).filter((v): v is number => v !== null)
  const min = Math.min(props.capital, ...values), max = Math.max(props.capital, ...values)
  const pad = Math.max(1, (max - min) * .1)
  const y = (v: number) => 130 * (max + pad - v) / (max - min + 2 * pad)
  let connected = true
  const capitalY = y(props.capital)
  let path = 'M0,' + capitalY
  const points = props.series.map(({ day, equity }, i) => {
    const x = (i + 1) * 1000 / props.series.length
    if (equity === null) {
      connected = false
    } else {
      path += (connected ? 'L' : 'M') + x + ',' + y(equity)
      connected = true
    }
    return { day, x, equity, y: equity === null ? null : y(equity) }
  })
  return { points, capitalY, path, gaps: points.filter(p => p.equity === null).length }
})
const cursor = computed(() => Math.min(index.value ?? props.series.length - 1, props.series.length - 1))
const selected = computed(() => graph.value.points[cursor.value])
function inspect(event: PointerEvent) {
  const box = (event.currentTarget as SVGElement).getBoundingClientRect()
  index.value = Math.max(0, Math.round((event.clientX - box.left) / box.width * props.series.length) - 1)
}
</script>

<template>
  <details class="pub-panel history">
    <summary>核对每日收盘总资产 · {{ series.length }} 个交易日</summary>
    <div class="pub-row">
      <b>{{ selected.day }} · {{ selected.equity === null ? '缺少可用估值' : money(selected.equity) + ' 元' }}</b>
      <small>虚线为本金 {{ money(capital) }} 元</small>
    </div>
    <svg viewBox="0 0 1000 130" preserveAspectRatio="none" role="img" aria-label="每日收盘总资产，缺失处断开，使用下方滑块查看每日金额"
         @pointerdown="inspect" @pointermove="inspect">
      <path :d="'M0,' + graph.capitalY + 'H1000'" stroke="#7a8d9a" stroke-dasharray="5 4" vector-effect="non-scaling-stroke" />
      <path :d="graph.path" fill="none" stroke="#067169" stroke-width="2" vector-effect="non-scaling-stroke" />
      <line :x1="selected.x" :x2="selected.x" y1="0" y2="130" stroke="#27475b" vector-effect="non-scaling-stroke" />
      <circle v-if="selected.y !== null" :cx="selected.x" :cy="selected.y" r="4" fill="#067169" />
    </svg>
    <input :value="cursor" type="range" aria-label="逐日核对收盘资产" min="0" :max="series.length - 1"
           :aria-valuetext="selected.day + ' ' + (selected.equity === null ? '缺数' : money(selected.equity) + ' 元')"
           @input="index = Number(($event.target as HTMLInputElement).value)">
    <div class="pub-row"><small>{{ series[0].day }}</small><small>{{ series[series.length - 1].day }}</small></div>
    <p v-if="graph.gaps" class="pub-status">缺少 {{ graph.gaps }} 个交易日的估值，曲线按缺口断开，不推算回撤。</p>
    <p>当前回撤按本金、历史收盘和本次估值的最高点计算。收盘最大回撤取历史收盘从前高下跌最深的百分比，未计盘中波动。</p>
  </details>
</template>

<style scoped>
.history > summary { cursor:pointer }
.history[open] > summary { margin-bottom:8px }
svg { width:100%; height:145px; background:#f4f8fa; cursor:crosshair; touch-action:pan-y }
input { width:100%; accent-color:var(--accent); cursor:pointer; margin:0 }
</style>
