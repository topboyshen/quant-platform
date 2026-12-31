<script setup lang="ts">
import { computed, ref } from 'vue'
import { marketContext, type Daily } from './decision'
import { pct } from './resultLibrary'
import type { LedgerRow } from './signalLedger'

const props = defineProps<{ brief: Daily; held?: string[]; candidates?: LedgerRow[] }>()
const market = computed(() => marketContext(props.brief))
const prices = computed(() => market.value?.prices)
const breadth = computed(() => market.value?.breadth)
const stocks = computed(() => market.value?.stocks)
const leaders = computed(() => prices.value?.sectors.filter(s => s.strong).map(s => s.name))
const incomplete = computed(() => prices.value?.sectors.some(s => {
  const group = stocks.value?.groups[s.code]
  return group?.breadth == null || !group.picks.length
}))
const selected = ref(''), all = ref(false)
const sectors = computed(() => prices.value?.sectors.slice(0, all.value ? 9 : 3) ?? [])
const sector = computed(() => sectors.value.find(s => s.code === selected.value) ?? sectors.value[0])
const group = computed(() => stocks.value?.groups[sector.value?.code])
const change = (v: number) => (v > 0 ? '+' : '') + pct(v)
</script>

<template>
  <section class="pub-panel market" aria-label="市场与行业">
    <div class="pub-row">
      <h2>市场与行业 · {{ brief.close_day }} 收盘</h2>
      <small>9 个研究行业 · 不覆盖全市场行业</small>
    </div>
    <div class="context">
      <div>
        <b v-if="prices">沪深 300 ETF {{ prices.gap > 0 ? '高于' : prices.gap < 0 ? '低于' : '持平于' }} 60 日均线 {{ pct(Math.abs(prices.gap)) }}</b>
        <b v-else>基准或行业日线待更新</b>
        <p v-if="prices">基准近 60 日 {{ change(prices.ret) }}</p>
        <p v-else>缺少连续可比价格时不排行业名次。</p>
      </div>
      <div v-if="breadth">
        <b>上涨 {{ breadth.up }} 家 · 下跌 {{ breadth.down }} 家 · 平盘 {{ breadth.flat }} 家</b>
        <div class="bar" aria-hidden="true"><i :style="{ flex: breadth.up }"></i><i :style="{ flex: breadth.flat }"></i><i :style="{ flex: breadth.down }"></i></div>
        <small>A 股有效行情 {{ breadth.valid }} / {{ breadth.eligible }}</small>
      </div>
      <p v-else>当日 A 股涨跌数据未齐，等待行情更新。</p>
    </div>
    <p v-if="incomplete" role="status" class="pub-status">部分行业的成分资料、行情或合格样本不足，未列出个股排名。</p>
    <details class="industry">
      <summary>行业排名与个股强度<span v-if="leaders"> · 价格强势行业 {{ leaders.join('、') || '暂无' }}</span></summary>
      <div v-if="prices && sector" class="ranks">
        <div>
          <div class="pub-row">
            <h3>行业 ETF · 60 日涨幅</h3>
            <button type="button" :aria-expanded="all" @click="all = !all; selected = ''">{{ all ? '收起至前三' : '看全部 9 个' }}</button>
          </div>
          <button v-for="(row, i) in sectors" :key="row.code" class="rank" type="button" :aria-pressed="row.code === sector.code" @click="selected = row.code">
            <span>{{ i + 1 }}</span>
            <span><b>{{ row.name }}</b> {{ row.code }}<small>{{ row.strong ? '价格强势' : '未确认强势' }} · 近 5 日领先 {{ row.days }} 天</small></span>
            <b>{{ change(row.ret) }}</b>
          </button>
        </div>
        <div class="stock">
          <h3>{{ sector.name }} · 行业内相对强度</h3>
          <p>行业 ETF {{ !held ? '持仓待核对' : held.includes(sector.code) ? '在模拟持仓中' : '未持有' }} · {{ brief.watch.some(s => s.code === sector.code) ? '有收盘提醒' : '无放行信号' }}</p>
          <template v-if="group && group.breadth != null">
            <p>站上 60 日均线 {{ group.above }} / {{ group.n }} 家 · {{ group.eligible }} 家符合个股比较条件</p>
            <table v-if="group.picks.length">
              <thead><tr><th>行业前三</th><th>前 15 日</th><th>近 5 日</th></tr></thead>
              <tbody><tr v-for="pick in group.picks" :key="pick.code">
                <th scope="row">{{ pick.name }}<small>{{ pick.code }}</small>
                  <small v-if="held?.includes(pick.code)" class="pub-profit">模拟持仓</small>
                  <small v-else-if="candidates?.some(r => r.sector === sector.code && r.code === pick.code)">本批候选</small>
                </th>
                <td>{{ change(pick.early) }}</td><td>{{ change(pick.late) }}</td>
              </tr></tbody>
            </table>
            <p v-else>合格样本不足，暂不排名。</p>
          </template>
          <p v-else class="pub-status">同日行情、成分资料或样本覆盖不足，暂不列出个股。</p>
          <small v-if="stocks && group?.picks.length">表内为个股涨跌幅。简称取自 {{ stocks.published }} 的分类资料，当日风险警示需另行核实。</small>
        </div>
      </div>
      <p v-if="prices">按此前 15 个交易日的涨幅选出行业内前三名，再看近 5 日有无延续。只有强势行业的首名可进入模拟候选。实际分配和成交以账本为准。</p>
      <details>
        <summary>排名依据和资料日期</summary>
        <p>行业按 ETF 近 60 个交易日涨幅排序，负收益也可能排在前三。收盘价在 60 日均线上且跑赢同期 510300 算领先一天。当天领先且最近 5 天至少领先 3 天，标记价格强势。使用未复权收盘价，只比较价格，不复刻整套历史入场规则。</p>
        <p v-if="stocks">行业分类 {{ stocks.published }} · 指数权重 {{ stocks.snapshot }} · 个股行情 {{ brief.close_day }}。按第 3 阶段样本规则筛选。</p>
        <p>原始日线、成分有效期或个股覆盖不满足要求时，对应结果留空。个股行情通常晚于收盘信号更新。</p>
      </details>
    </details>
  </section>
</template>

<style scoped>
.context,.ranks { display:grid; grid-template-columns:1fr 1fr; gap:22px }
.context { background:#f3f7fa; padding:15px; border-radius:9px }
.bar { display:flex; gap:2px; height:6px; margin-top:6px }
.bar i { border-radius:3px; background:#bf6344 }
.bar i:nth-child(2) { background:#9aabb5 }
.bar i:last-child { background:#128074 }
.ranks { margin-block:5px }
.ranks button { font-size:14px }
.rank { display:grid; grid-template-columns:auto 1fr auto; width:100%; align-items:center; text-align:left; gap:14px; margin-top:6px }
.rank small,th small { display:block; font-size:12px }
.rank[aria-pressed=true] { background:#e8f5f2; border-color:var(--accent) }
.rank:hover { border-color:var(--accent) }
.rank b { font-size:16px }
.stock { padding:12px 16px; background:#f6f9fb; border-radius:10px }
.stock p { margin:5px 0 }
.stock th,.stock td { padding-inline:2px }
@media(max-width:800px) { .context,.ranks { grid-template-columns:1fr; gap:12px } .stock{padding:12px 9px} }
</style>
