<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { pct, signed, type Day } from './leaders'

const props=withDefaults(defineProps<{active:Day[]; reference:Day[]; left?:string; right?:string; pair?:string}>(),
  {left:'先行股',right:'配对同行',pair:'A − M'})
const data=computed(()=>props.active.map((d,i)=>({day:d.day, n:d.nav-props.reference[i].nav, a:d, m:props.reference[i]})))
const index=ref(0)
watch(data, ds=>{ index.value=ds.length-1 }, {immediate:true})
const selected=computed(()=>data.value[index.value])
const bounds=computed(()=>{
  const values=data.value.map(q=>q.n)
  return {lo:Math.min(-1,...values),hi:Math.max(1,...values)}
})
const x=(i:number)=>i*1000/Math.max(1,data.value.length-1)
const y=(v:number)=>10+180*(bounds.value.hi-v)/(bounds.value.hi-bounds.value.lo)
const path=computed(()=>data.value.map((d,i)=>(i?'L':'M')+x(i).toFixed(2)+' '+y(d.n).toFixed(2)).join(' '))
function probe(e:PointerEvent) {
  const box=(e.currentTarget as Element).getBoundingClientRect()
  const at=Math.round((e.clientX-box.left)*(data.value.length-1)/box.width)
  index.value=Math.max(0,Math.min(data.value.length-1,at))
}
</script>

<template>
  <div class="ls-plot">
    <div class="ls-row">
      <h2>逐日净资产差 <small>标准费用 · {{ pair }}</small></h2>
      <b>{{ selected.day }}&emsp;{{ signed(selected.n,2) }} 元</b>
    </div>
    <div class="ls-axis">
      <div><span>{{ signed(bounds.hi) }}</span><span>{{ signed(bounds.lo) }}</span></div>
      <svg viewBox="0 0 1000 200" preserveAspectRatio="none" role="img" :aria-label="left+'与'+right+'每日净资产差，虚线为零'" @pointermove="probe" @pointerdown="probe">
        <path :d="path+' L1000 '+y(0)+' L0 '+y(0)+' Z'" fill="#e0f4f0" />
        <line x1="0" x2="1000" :y1="y(0)" :y2="y(0)" stroke="#698293" stroke-dasharray="5 4" vector-effect="non-scaling-stroke" />
        <path :d="path" fill="none" stroke="#067768" stroke-width="2" vector-effect="non-scaling-stroke" />
        <line :x1="x(index)" :x2="x(index)" y1="0" y2="200" stroke="#b96820" vector-effect="non-scaling-stroke" />
      </svg>
    </div>
    <div class="ls-row"><small>{{ data[0].day }}</small>
      <input v-model.number="index" type="range" min="0" :max="data.length-1" aria-label="逐日比较" :aria-valuetext="selected.day">
      <small>{{ data[data.length-1].day }}</small>
    </div>
    <div class="ls-row ls-muted">
      <span>{{ left }}累计 {{ signed(selected.a.nav-300000,2) }} 元 · 仓位 {{ pct(selected.a.exposure) }}</span>
      <span>{{ right }}累计 {{ signed(selected.m.nav-300000,2) }} 元 · 仓位 {{ pct(selected.m.exposure) }}</span>
    </div>
  </div>
</template>
