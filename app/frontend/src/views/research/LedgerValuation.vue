<script setup lang="ts">
import { computed } from 'vue'
import { alerts, type Valuation } from './ledgerValuation'
import { unit, type Ledger } from './signalLedger'
import { gain, money, pct } from './resultLibrary'
import LedgerCurve from './LedgerCurve.vue'

const props = defineProps<{
  ledger: Ledger; marks?: Valuation; warning: string; offline: boolean; busy: boolean
}>()
const emit = defineEmits<{ trace: [event: string] }>()
const labels = { preopen: '盘前', trading: '交易时段', lunch: '午间休市', closed: '已休市', calendar_unknown: '日历待核对' }
const dateTime = (s: string) => s.slice(0, 19).replace('T', ' ')
const yuan = (n: number | null) => n === null ? '待核对' : money(n) + ' 元'
const pnl = (n: number | null) => n === null ? '待核对' : gain(n) + ' 元'
const tone = (n: number | null) => n ? n > 0 ? 'pub-plus' : 'pub-minus' : ''
const holdings = computed(() => {
  const prices = new Map(props.marks?.positions.map(p => [p.event_id, p]))
  return props.ledger.rows.filter(r => r.state === 'holding')
    .map(r => ({ r, p: prices.get(r.event_id), cost: r.buy!.amount + r.buy!.fee }))
    .sort((a, b) => (a.r.expected_exit ?? '').localeCompare(b.r.expected_exit ?? ''))
})
const attention = computed(() => holdings.value.filter(({ p }) => p && p.alert !== 'planned'))
const quoteType = computed(() => {
  const v = props.marks
  if (!v || v.mode === 'unavailable') return '估值不完整'
  if (v.mode === 'live') return props.offline ? '盘中快照' : '盘中估值'
  if (v.phase === 'trading' || v.phase === 'lunch') return '前收盘参考，非盘中价'
  return '收盘参考'
})
</script>

<template>
  <section v-if="marks" class="pub-banner valuation" data-testid="valuation">
    <div class="pub-row">
      <h2>模拟账户 · {{ quoteType }}</h2>
      <span>本金 {{ yuan(ledger.rules.capital) }}</span>
    </div>
    <div class="pub-summary">
      <div>总盈亏估算（元）<strong :class="tone(marks.pnl)">{{ marks.pnl === null ? '待核对' : gain(marks.pnl) }}</strong></div>
      <div>持仓浮盈亏（元）<strong :class="tone(marks.floating)">{{ marks.floating === null ? '待核对' : gain(marks.floating) }}</strong></div>
      <div>持仓市值（元）<strong>{{ marks.market_value === null ? '待核对' : money(marks.market_value) }}</strong></div>
      <div>账户总资产（元）<strong>{{ marks.equity === null ? '待核对' : money(marks.equity) }}</strong></div>
    </div>
    <div v-if="marks.pnl !== null">
      <p>总盈亏 ＝ 已结算净盈亏 ＋ 持仓浮盈亏。已扣买入费用和滑点，未计个人开支。</p>
      <p v-if="marks.liquidation_pnl !== null && holdings.length" class="sale">
        假设按估值全部卖出，再扣卖出费用和滑点，账户总盈亏约 <b :class="tone(marks.liquidation_pnl)">{{ pnl(marks.liquidation_pnl) }}</b>。
      </p>
    </div>
    <p v-if="marks.mode === 'unavailable'" class="pub-status">持仓或价格资料不全，暂不汇总账户估值。仍可查看退出计划。</p>
    <div v-if="marks.issues.length" class="pub-status" role="status">
      <div v-for="(issue, i) in marks.issues" :key="i">{{ issue }}</div>
    </div>
    <div class="losses" data-testid="drawdown">
      <div>当前回撤
        <template v-if="marks.drawdown">
          <b>{{ pct(marks.drawdown.ratio) }} · {{ yuan(marks.drawdown.amount) }}</b>
          <span>相对{{ marks.drawdown.peak_day || '初始本金' }} 高点 {{ yuan(marks.drawdown.peak) }}</span>
        </template>
        <b v-else>暂不能计算</b>
      </div>
      <div>收盘最大回撤
        <template v-if="marks.maximum">
          <b>{{ pct(marks.maximum.ratio) }} · {{ yuan(marks.maximum.amount) }}</b>
          <span v-if="marks.maximum.amount">{{ marks.maximum.peak_day || '初始本金' }} 至 {{ marks.maximum.trough_day }}</span>
          <span v-else>已记录的收盘资产未跌离前高</span>
        </template>
        <b v-else>暂不能计算</b>
      </div>
    </div>
    <div>
      <p><span v-if="marks.basis_day">估值日 {{ marks.basis_day }} · </span>查询时间 {{ dateTime(marks.as_of) }}（上海时间，{{ labels[marks.phase] }}）<span v-if="offline"> · 离线快照</span>
        <span v-else-if="busy"> · 更新中…</span>
        <span v-else-if="marks.refresh_at"> · 页面可见时自动刷新</span>
      </p>
      <p v-if="ledger.rows.some(r => r.reference_basis === 'qfq')">含前复权参考价。部分收盘价只到分，低价 ETF 的浮盈亏可能有较大偏差。</p>
      <p v-if="!ledger.account.complete" class="pub-status">账本资料不全，估值仅供参考。</p>
    </div>
  </section>
  <p v-else-if="warning" class="pub-status" role="alert">{{ warning }}</p>
  <p v-else-if="holdings.length" class="pub-status" role="status">{{ busy ? '正在获取估值…' : '暂无持仓估值，以下仅列退出计划。' }}</p>

  <section v-if="holdings.length" class="pub-panel positions" data-testid="positions">
    <div class="pub-row">
      <h2>持仓与退出提醒 · {{ holdings.length }} 笔</h2>
      <small>按到期日排列 · 仅页面提醒，不下单</small>
    </div>
    <small v-if="!marks">计划以 {{ dateTime(ledger.as_of) }}（上海时间）账本为准。</small>
    <div v-if="attention.length" role="status" class="pub-status">
      <div v-for="{ r, p } in attention" :key="r.event_id">{{ r.name }}（{{ r.code }}）· {{ p!.message }}</div>
    </div>
    <details v-for="{ r, p, cost } in holdings" :key="r.event_id" data-testid="position" :data-alert="p?.alert">
      <summary>
        <span>{{ r.name }} · {{ r.code }}<small>{{ r.asset === 'stock' ? '个股' : 'ETF' }} · {{ r.buy!.shares.toLocaleString('zh-CN') }} {{ unit(r) }}</small></span>
        <span>{{ p?.price ? p.price + ' 元' : '暂无报价' }}<small>{{ p?.at ? dateTime(p.at) : '价格时间待核' }}</small></span>
        <span>市值 {{ yuan(p?.value ?? null) }}<small>成本 {{ yuan(cost) }}</small></span>
        <span :class="p?.floating ? p.floating > 0 ? 'pub-profit' : 'pub-loss' : ''">浮盈亏 {{ pnl(p?.floating ?? null) }}</span>
        <span class="due">{{ p ? alerts[p.alert] : '计划退出' }}
          <small>{{ r.expected_exit || '日期待确认' }}<template v-if="p?.remaining"> · 剩 {{ p.remaining }} 个交易日</template></small>
        </span>
      </summary>
      <div class="detail">
        <p>{{ p?.message || r.reason }}</p>
        <p v-if="p?.price">{{ p.source === 'tencent' ? '腾讯盘中报价' : r.asset === 'stock' ? '个股原始收盘价' : p.outcome_uid ? '同日高精度收盘价' : '定时收盘参考价' }}
          <router-link v-if="p.run_id && r.asset !== 'stock'" :to="{ path: '/signals', query: { run: p.run_id } }">查看运行 #{{ p.run_id }} →</router-link>
        </p>
        <p v-if="p?.outcome_uid">价格来源 {{ p.outcome_uid }}。此记录仅用于核对收盘价，持仓尚未卖出。</p>
        <p v-if="p?.value != null">浮盈亏 {{ pnl(p.floating) }} ＝ {{ r.buy!.shares }} {{ unit(r) }} × {{ p.price }} 元 − 含费买入成本 {{ yuan(cost) }}。</p>
        <p v-if="p?.liquidation_pnl != null">假设本笔卖出，再扣费用和滑点 {{ yuan(p.floating! - p.liquidation_pnl) }}，净盈亏约 {{ pnl(p.liquidation_pnl) }}。</p>
        <button type="button" @click="emit('trace', r.event_id)">查看首次买入明细 →</button>
      </div>
    </details>
    <small>剩余交易日从查询日之后算到计划退出日。到期后以模拟成交记录确认卖出。</small>
  </section>
  <LedgerCurve v-if="marks?.series.length" :series="marks.series" :capital="ledger.rules.capital" />
</template>

<style scoped>
.valuation { gap:14px }
.valuation .sale { color:white; font-size:16px }
.valuation .pub-status { color:#704907 }
.losses { display:grid; grid-template-columns:1fr 1fr; gap:14px; border-block:1px solid #426070; padding:12px 0; font-size:14px; color:#d6e5ed }
.losses b,.losses span,.positions small { display:block }
.losses b { color:white; font-size:18px }
.positions details { border-top:1px solid var(--line) }
.positions summary { width:100%; display:grid; grid-template-columns:1.25fr 1.1fr 1.2fr 1.15fr 1.4fr 16px; align-items:center; gap:10px; padding-top:12px; color:var(--ink) }
.positions small { font-size:13px }
.positions summary::after { content:'＋' }
.positions [open] summary::after { content:'−' }
.due { color:#905411 }
[data-alert=planned] .due { color:var(--accent) }
.detail { margin-top:10px; padding:4px 14px 12px; background:#f2f7f9; border-radius:9px }
.detail button { font-weight:600; margin-top:8px }
@media(max-width:1000px) {
  .positions summary { grid-template-columns:1fr 1fr 17px; gap:8px }
  .positions summary::after { grid-column:3; grid-row:1 }
  .due { grid-column:1 / 3 }
}
@media(max-width:620px) {
  .losses { grid-template-columns:1fr; gap:6px }
  .losses b { font-size:16px }
  .valuation .sale { font-size:14px }
  .valuation .pub-summary strong { font-size:17px }
}
</style>
