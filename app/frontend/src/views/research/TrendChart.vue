<script setup lang="ts">
import { computed, ref } from 'vue'
import { books, colors, labels, type Book, type Day } from './trend'

const props = defineProps<{ days: Day[]; cursor: number }>()
const emit = defineEmits<{ pick: [index: number] }>()
const visible = ref<Book[]>([...books])
const measure = ref<'nav'|'drawdown'>('nav')
function toggle(k: Book) {
  if (!visible.value.includes(k)) visible.value.push(k)
  else if (visible.value.length > 1) visible.value = visible.value.filter(key => key !== k)
}
const point = (v: number) => measure.value === 'nav' ? (v/10000).toFixed(1)+'万' : (v*100).toFixed(1)+'%'
const chart = computed(() => {
  const n = props.days.length
  const values = props.days.flatMap(d => visible.value.map(k=>d[k][measure.value]))
  const asset = measure.value === 'nav'
  const bottom = asset ? Math.min(300000,...values) : 0
  const high = Math.max(asset?300000:0,...values)
  const step = Math.max(1,Math.ceil((high-bottom)/(asset?50000:0.05)))*(asset?10000:0.01)
  const low = Math.floor(bottom/step)*step
  const count = Math.max(1,Math.ceil((high-low)/step))
  const x = (i: number) => 70+794*i/Math.max(1,n-1)
  const y = (v: number) => 18+190*(asset?1-(v-low)/(step*count):(v-low)/(step*count))
  const grid = Array.from({length:count+1},(_,i)=>low+step*i)
  const lines = visible.value.map(k=>({k, points: props.days.map((d,i)=> x(i).toFixed(2)+','+y(d[k][measure.value]).toFixed(2)).join(' ')}))
  const ticks = props.days.map((d,i)=>({i,year:d.day.slice(0,4)})).filter(({year,i})=>!i || year!==props.days[i-1].day.slice(0,4))
  const zones: { left: number; width: number; fill: string }[] = []
  for (const [i,d] of props.days.entries()) {
    const fill = d.T.decision === null ? '#a375bb' : d.T.level === 1 ? '#087a6c' : d.T.level === 0 ? '#d6dddb' : '#e8a538'
    const tail = zones[zones.length-1]
    if (tail && fill === tail.fill) tail.width += 794/n
    else zones.push({left:70+i*794/n,width:794/n,fill})
  }
  return {x,y,lines,ticks,grid,zones}
})
function pick(e: MouseEvent) {
  const bounds = (e.currentTarget as SVGElement).getBoundingClientRect()
  const pos = ((e.clientX-bounds.left)/bounds.width*894-70)/794
  emit('pick',Math.round(Math.min(1,Math.max(0,pos))*(props.days.length-1)))
}
</script>

<template>
  <section class="panel ribbon">
    <div class="between"><h3>四账户逐日对照</h3>
      <div class="switch"><button v-for="v in (['nav','drawdown'] as const)" :key="v" :aria-pressed="measure===v" @click="measure=v">{{ v==='nav'?'净资产':'回撤' }}</button></div>
    </div>
    <div class="legend">
      <button v-for="k in books" :key="k" :aria-pressed="visible.includes(k)" @click="toggle(k)">
        <i :style="{background: colors[k]}"></i>{{ k }} {{ labels[k] }}
        <b>{{ point(days[cursor][k][measure]) }}</b>
      </button>
    </div>
    <svg viewBox="0 0 894 270" role="img" :aria-label="'四账户'+(measure==='nav'?'净资产':'回撤')+'及参与系数'" @click="pick">
      <g v-for="v in chart.grid" :key="v">
        <path :d="'M70 '+chart.y(v)+'h794'" stroke="#dfe6e5"/>
        <text x="60" :y="chart.y(v)+4" text-anchor="end">{{ point(v) }}</text>
      </g>
      <g v-for="t in chart.ticks" :key="t.i">
        <text :x="chart.x(t.i)" y="260" text-anchor="middle">{{ t.year }}</text>
      </g>
      <polyline v-for="line in chart.lines" :key="line.k" :points="line.points" fill="none" :stroke="colors[line.k]" :stroke-width="line.k==='T'?2.6:1.6"/>
      <rect v-for="v in chart.zones" :key="v.left" :x="v.left" y="224" :width="v.width" height="12" :fill="v.fill"/>
      <text x="60" y="236" text-anchor="end">参与</text>
      <line :x1="chart.x(cursor)" :x2="chart.x(cursor)" y1="12" y2="238" stroke="#273d40" stroke-dasharray="4 3"/>
      <circle v-for="k in visible" :key="k" :cx="chart.x(cursor)" :cy="chart.y(days[cursor][k][measure])" r="4" :fill="colors[k]" stroke="white"/>
    </svg>
    <input aria-label="选择开市日" type="range" :min="0" :max="days.length-1" :value="cursor" @input="emit('pick', Number(($event.target as HTMLInputElement).value))"/>
    <div class="between"><b>{{ days[cursor].day }}</b>
      <small><i style="background:#087a6c"></i>满预算 <i style="background:#e8a538"></i>半预算 <i style="background:#d6dddb"></i>目标零 <i style="background:#a375bb"></i>无新决定</small></div>
  </section>
</template>
