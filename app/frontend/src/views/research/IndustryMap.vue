<script setup lang="ts">
import { computed, ref } from 'vue'
import { industryName, mapping, pct, type Report, type Sector } from './industry'

const props=defineProps<{ report:Report; start?:string }>()
const days=props.report.market.history
const initial=days.findIndex(f=>f.day===props.start)
const cursor=ref(initial>=0?initial:days.length-1)
const frame=computed(()=>days[cursor.value])
const cutoff=props.report.bands.recent.through
const active=ref(''), onlyProxy=ref(false)
const reason:Record<string,string>={
  no_current_classification:'缺有效分类',no_current_index:'截面过期',index_coverage:'指数覆盖不足',label_coverage:'分类不足',
  too_few:'不足 8 只',low_count_coverage:'人数覆盖不足',low_weight_coverage:'权重覆盖不足',no_turnover:'缺成交额',
}
const groupCode=Object.fromEntries(Object.entries(mapping).map(([c,g])=>[g,c]))
const available=computed(()=>frame.value.industry.filter(g=>!g[1] && g[0]!=='09+32'))
const known=computed(()=>frame.value.industry.filter(g=>onlyProxy.value?groupCode[g[0]]:g[0]!=='09+32')
  .sort((a,b)=>Number(b[14])-Number(a[14]) || (b[7]??-1)-(a[7]??-1) || a[0].localeCompare(b[0])))
const sector=computed(()=>known.value.find(q=>q[0]===active.value)??known.value[0])
const code=computed(()=>sector.value && groupCode[sector.value[0]])
const signal=computed(()=>frame.value.etf[code.value])
function status(q:Sector) {
  if(q[1]) return reason[q[1]] ?? '未知'
  if(q[14]) return '扩散 '+q[13]+' 天'
  if(q[15]) return '权重支撑'
  return q[7]!>.5?'过半未确认':'未过半'
}
function jump(day:string) {
  const i=days.findIndex(d=>d.day===day)
  if (i>=0) cursor.value=i
}
function changeDate(e:Event) {
  const input=e.target as HTMLInputElement
  const i=days.findIndex(f=>f.day>input.value)
  cursor.value=i===-1?days.length-1:Math.max(0,i-1)
  input.value=frame.value.day
}
const state:Record<string,string>={onset:'首次确认',first:'初见',continue:'持续',lapse:'退出',off:'未确认',interrupted:'数据中断',unknown:'未知'}
const changes=computed(()=>days.slice(Math.max(0,cursor.value-39),cursor.value+1).map(d=>({
  day:d.day, breadth:d.industry.find(g=>g[0]===sector.value?.[0])?.[7],
})))
</script>
<template>
  <section class="ix-card ix-map">
    <div class="ix-row">
      <div>
        <div class="ix-kicker">行业横截面 · {{ frame.day }}</div>
        <h2 v-if="frame.reason">当日未知，{{ reason[frame.reason] }}</h2>
        <h2 v-else>{{ available.length }} 个可比较大类中，{{ available.filter(q=>q[14]).length }} 个出现扩散</h2>
      </div>
      <div class="ix-actions">
        <button @click="jump(cutoff)">ETF 截止日</button><button @click="cursor=days.length-1">个股截止日</button>
        <input aria-label="行业行情日期，休市日回到上一开市日" type="date" :min="days[0].day" :max="days[days.length-1].day" :value="frame.day" @change="changeDate">
      </div>
    </div>
    <input v-model.number="cursor" aria-label="浏览行业历史行情" type="range" :min="0" :max="days.length-1" :aria-valuetext="frame.day">
    <p class="ix-note">分类发布于 {{ frame.published??'未知' }} · 权重截面 {{ frame.snapshot??'未知' }} · 有效 {{ frame.valid }} / 已分类 {{ frame.classified }} / 截面 {{ frame.total }} 只。休市日期回到此前最后一个开市日。</p>
    <p v-if="frame.day>cutoff" class="ix-alert">ETF 行情止于 {{ cutoff }}。此处只展示股票内部扩散，无法判断当天的 ETF 主线。</p>
    <div class="ix-row ix-space">
      <div class="ix-switch">
        <button :aria-pressed="!onlyProxy" @click="onlyProxy=false">原始大类</button>
        <button :aria-pressed="onlyProxy" @click="onlyProxy=true">九组代理</button>
      </div>
      <small>色条表示站上 60 日均线的比例 · 点选查看详情</small>
    </div>
    <div v-if="!frame.reason && sector" class="ix-map-grid">
      <div class="ix-tiles">
        <button v-for="q in known" :key="q[0]" :aria-pressed="sector[0]===q[0]" :class="{'ix-yes':q[14], 'ix-no':q[15], 'ix-missing':q[1]}" @click="active=q[0]">
          <b>{{ industryName(q[0],frame.day) }}</b><span>{{ pct(q[7],0) }}</span>
          <i><em :style="{width:pct(q[7]??0)}"></em></i>
          <small>{{ status(q) }}</small>
        </button>
      </div>
      <aside>
        <div class="ix-row"><h2>{{ industryName(sector[0],frame.day) }} <small>{{ sector[0] }}</small></h2><b>{{ status(sector) }}</b></div>
        <p>有效 {{ sector[3] }} / {{ sector[2] }} 只 · 权重覆盖 {{ pct(sector[18]?sector[17]/sector[18]:null,1) }}</p>
        <template v-if="!sector[1]">
          <div class="ix-spark" role="img" aria-label="最近至多四十个开市日的过线占比，灰底短柱为缺资料">
            <i v-for="r in changes" :key="r.day" :title="r.day+' · '+pct(r.breadth)" :class="{missing:r.breadth==null}" :style="{height:pct(r.breadth??.05)}"></i>
          </div>
          <small>近 {{ changes.length }} 日过线比例 · 虚线为 50%</small>
          <dl>
            <dt>涨 / 跌 / 平</dt><dd>{{ sector[4] }} / {{ sector[5] }} / {{ sector[6] }}</dd>
            <dt>过线占比</dt><dd>{{ pct(sector[8],1) }} → {{ pct(sector[7],1) }}</dd>
            <dt>等权 / 加权</dt><dd>{{ pct(sector[9]) }} / {{ pct(sector[10]) }}</dd>
            <dt>成交额占比</dt><dd>{{ pct(sector[12]) }} → {{ pct(sector[11]) }}</dd>
          </dl>
          <p>{{ sector[19]*2>sector[3]?'过线者过半':'过线者未过半' }}，{{ sector[19]>sector[20]?'较 20 日前增加':'较 20 日前未增加' }}。等权收益{{ (sector[9]??0)>0?'为正':'未为正' }}，{{ (sector[9]??0)>=(sector[10]??0)?'不低于':'低于' }}加权收益。</p>
        </template>
        <p v-if="signal" class="ix-note">{{ code }} · {{ state[signal.transition] }} · {{ signal.common?'共同池内':'未入共同池' }}<br>五日内价格领先 {{ signal.price_days??'—' }} 天，同时扩散 {{ signal.joint_days??'—' }} 天，连续主线 {{ signal.streak }} 天。</p>
        <p v-else class="ix-note">没有当日对应的 ETF 证据。</p>
      </aside>
    </div>
    <p v-else class="ix-alert">资料中断期间不沿用过期分类，不将缺失记为下跌或横盘。</p>
    <p class="ix-note">均线比例按所选交易日的同一批股票回看。涨跌为当日，等权与加权为过去 20 日。成交额比较两个相邻的 20 日窗口，不能据此推断资金流入。九组代理中的有色合并 09 与 32，原始大类分别列示。</p>
  </section>
</template>
