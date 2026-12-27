<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { signed, yuan, type Cycle, type Daily } from './industry'

const props = defineProps<{ daily: Daily[]; cycles: Cycle[] }>()
const cursor=ref(props.daily.length-1)
watch(()=>props.daily, value=>{cursor.value=value.length-1})
const row=computed(()=>props.daily[cursor.value])
const xs=(i:number)=>58+720*i/Math.max(1,props.daily.length-1)
const limits=computed(()=>{
  const values=props.daily.flatMap(r=>[r[1],r[2]])
  const top=Math.max(300000,...values), bottom=Math.min(300000,...values)
  const step=Math.max(5000,Math.ceil((top-bottom)/4/5000)*5000)
  const lo=Math.floor(bottom/step)*step
  return {lo,step,hi:lo+5*step}
})
const ys=(v:number)=>16+158*(limits.value.hi-v)/(limits.value.hi-limits.value.lo)
const ticks=computed(()=>Array.from({length:6},(_,i)=>limits.value.lo+limits.value.step*i))
const line=(n:1|2)=>props.daily.map((d,i)=>(i?'L':'M')+xs(i).toFixed(2)+','+ys(d[n]).toFixed(2)).join('')
const pathD=computed(()=>line(1)), pathP=computed(()=>line(2))
const dates=computed(()=>[0,1,2,3,4].map(i=>Math.round(i*(props.daily.length-1)/4)))
const changes=computed(()=>props.cycles.flatMap((c,i)=>c.added.length?[i*20]:[]))
const spread=computed(()=>props.daily.map(d=>d[1]-d[2]))
const scale=computed(()=>Math.max(1,...spread.value.map(Math.abs)))
const spreadPath=computed(()=>'M58 224 '+spread.value.map((n,i)=>'L'+xs(i).toFixed(2)+' '+(224-n*22/scale.value).toFixed(2)).join(' ')+' L778 224 Z')
function locate(e:PointerEvent) {
  const rect=(e.currentTarget as SVGSVGElement).getBoundingClientRect()
  const part=((e.clientX-rect.left)*800/rect.width-58)/720
  cursor.value=Math.round(Math.min(1,Math.max(0,part))*(props.daily.length-1))
}
</script>
<template>
  <div class="industry-plot">
    <div class="ix-row ix-legend">
      <b>{{ row[0] }}</b><span class="ix-d">D {{ yuan(row[1]) }}</span>
      <span class="ix-p">P {{ yuan(row[2]) }}</span><span>相差 {{ signed(row[1]-row[2]) }} 元</span>
    </div>
    <svg viewBox="0 0 800 282" role="img" aria-label="D 与 P 的每日总资产及差额。阴影表示两份原计划有行业替换。" @pointermove="locate" @pointerdown="locate">
      <g v-for="start in changes" :key="start">
        <rect :x="xs(start)" y="13" :width="xs(Math.min(daily.length-1,start+20))-xs(start)" height="235" fill="#fbe0bf" opacity=".72" />
      </g>
      <g v-for="v in ticks" :key="v">
        <path :d="'M58 '+ys(v)+' H778'" :stroke="v===300000?'#9badae':'#dee6e6'" :stroke-dasharray="v===300000?'4 3':'0'" />
        <text x="48" :y="ys(v)+4" text-anchor="end">{{ v/10000 }}万</text>
      </g>
      <path :d="pathP" stroke="#4d5d9f" stroke-width="2.4" fill="none" />
      <path :d="pathD" stroke="#007665" stroke-width="2" fill="none" />
      <path d="M58 224 H778" stroke="#c3cfcf" />
      <path :d="spreadPath" fill="#859fa3" opacity=".55" />
      <text x="48" y="228" text-anchor="end">D−P</text>
      <path :d="'M'+xs(cursor)+' 13 V248'" stroke="#334e57" stroke-dasharray="3 3" />
      <circle :cx="xs(cursor)" :cy="ys(row[1])" r="4.2" fill="#007665" stroke="white" />
      <circle :cx="xs(cursor)" :cy="ys(row[2])" r="3.4" fill="#4d5d9f" stroke="white" />
      <text v-for="i in dates" :key="i" :x="xs(i)" y="272" :text-anchor="i===0?'start':i===daily.length-1?'end':'middle'">{{ daily[i][0] }}</text>
    </svg>
    <input v-model.number="cursor" type="range" min="0" :max="daily.length-1" aria-label="查看逐日账户" :aria-valuetext="row[0]">
    <p class="ix-note">上图为交易后总资产，含未到账分红。下图为 D−P，橙色带标出原定名单有差异的持有期。可拖动查看每日金额。</p>
  </div>
</template>
