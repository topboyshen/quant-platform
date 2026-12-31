<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { alerts, type Valuation } from './ledgerValuation'
import { gain, money, pct } from './resultLibrary'
import { unit, type Ledger } from './signalLedger'
import LedgerAssets from './LedgerAssets.vue'

const props = defineProps<{ ledger: Ledger; marks?: Valuation; warning: string }>()
// Only use the feed's checked, unexpired marks. The raw ledger can outlive them.
const prices = computed(() => props.marks?.as_of === props.ledger.as_of ? props.marks : undefined)
const holdings = computed(() => {
  const positions = new Map(prices.value?.positions.map(p => [p.event_id, p]))
  return props.ledger.rows.filter(r => r.state === 'holding').map(row => {
    const mark = positions.get(row.event_id)
    return { row, mark, attention: mark?.alert !== 'planned', cost: row.buy!.amount + row.buy!.fee }
  }).sort((a, b) => Number(b.attention) - Number(a.attention)
    || (a.row.expected_exit ?? '').localeCompare(b.row.expected_exit ?? ''))
})
const basis = computed(() => {
  const v = prices.value
  if (!v || v.mode === 'unavailable') return '估值不完整'
  if (v.mode === 'live') return '盘中估值'
  return v.phase === 'trading' || v.phase === 'lunch' ? '前收盘参考' : '收盘参考'
})
const amount = (value?: number | null) => value == null ? '待核对' : money(value)
const profit = (value?: number | null) => value == null ? '待核对' : gain(value)
const tone = (value?: number | null) => value ? value > 0 ? 'pub-profit' : 'pub-loss' : ''
const settled = computed(() => props.ledger.counts.settled ? props.ledger.account.net : null)
// The liquidation total already includes all settled trades and both sides' costs.
const net = computed(() => holdings.value.length || props.ledger.coverage.invalid_sources
  ? prices.value?.liquidation_pnl : settled.value)
const cash = ref(''), time = ref('')
watch(() => props.ledger.as_of.slice(0, 10), () => { cash.value = time.value = '' })
const expenses = computed(() => [cash.value, time.value].every(s => /^\d{1,8}(\.\d{1,2})?$/.test(s))
  ? Number(cash.value) + Number(time.value) : null)
</script>

<template>
  <section class="pub-panel account" aria-label="模拟账户与退出提醒">
    <div class="pub-row">
      <h2>{{ ledger.rules.capital / 10000 }} 万元模拟账户 · 持仓 {{ holdings.length }} 笔</h2>
      <router-link to="/research/ledger">查看信号账本 →</router-link>
    </div>
    <small>{{ basis }} {{ prices?.basis_day }} · 账本时间 {{ ledger.as_of.slice(0, 19).replace('T', ' ') }}（北京）· 金额单位为元<span v-if="holdings.some(h => h.row.reference_basis === 'qfq')"> · 含前复权参考价</span></small>
    <p v-if="warning" class="pub-status" role="alert">{{ warning }}</p>
    <p v-if="!ledger.account.complete" class="pub-status" role="status">账本未核齐，金额暂计。请先核对成交、到期记录和数据覆盖。</p>
    <p v-for="issue in prices?.issues" :key="issue" class="pub-status">{{ issue }}</p>
    <div class="figures">
      <div>账户总权益<strong>{{ amount(prices?.equity) }}</strong></div>
      <div>可用现金<strong>{{ money(ledger.account.cash) }}</strong></div>
      <div>持仓市值<strong>{{ amount(prices?.market_value) }}</strong></div>
      <div>持仓浮盈亏<strong :class="tone(prices?.floating)">{{ profit(prices?.floating) }}</strong></div>
    </div>
    <div class="pub-links risk">
      <span v-if="ledger.account.reserved">另有暂留资金 <b>{{ money(ledger.account.reserved) }}</b></span>
      <span>当前回撤 <b>{{ prices?.drawdown ? pct(prices.drawdown.ratio) + ' · ' + money(prices.drawdown.amount) : '待核对' }}</b></span>
      <span>收盘最大回撤 <b>{{ prices?.maximum ? pct(prices.maximum.ratio) + ' · ' + money(prices.maximum.amount) : '暂无数据' }}</b></span>
    </div>
    <ul v-if="holdings.length" aria-label="持仓与退出提醒">
      <li v-for="{ row, mark, cost, attention } in holdings" :key="row.event_id">
        <div><b>{{ row.name }}</b><small>{{ row.asset === 'stock' ? '个股' : 'ETF' }} {{ row.code }} · {{ row.buy!.shares.toLocaleString('zh-CN') }} {{ unit(row) }}</small></div>
        <div>
          <b :class="{ attention }">{{ mark ? alerts[mark.alert] : '提醒待核对' }}</b>
          <small v-if="mark?.alert !== 'unknown' && row.expected_exit">
            计划 {{ row.expected_exit }}<template v-if="mark?.remaining"> · 还剩 {{ mark.remaining }} 个交易日</template>
          </small>
        </div>
        <div>含费成本 <b>{{ money(cost) }}</b></div>
        <div>浮盈亏 <b :class="tone(mark?.floating)">{{ profit(mark?.floating) }}</b>
          <small v-if="mark?.at && prices?.mode === 'unavailable'">{{ mark.source === 'tencent' ? '盘中报价' : '收盘参考' }} {{ mark.at.slice(11, 16) }}</small>
        </div>
        <p v-if="attention && (mark?.message || row.reason)" class="pub-status">{{ mark?.message || row.reason }}</p>
      </li>
    </ul>
    <div class="pub-links totals">
      <span>已结算净盈亏 <b :class="tone(settled)">{{ settled === null ? '暂无结算' : gain(settled) }}</b></span>
      <template v-if="holdings.length">
        <span>累计盈亏 <b :class="tone(prices?.pnl)">{{ profit(prices?.pnl) }}</b></span>
        <span>假设全部卖出，累计净盈亏 <b :class="tone(net)">{{ profit(net) }}</b></span>
      </template>
    </div>
    <details v-if="ledger.rules.stock" class="breakdown">
      <summary>分别查看 ETF 和个股的成本、税费与盈亏</summary>
      <LedgerAssets :ledger="ledger" :marks="prices" />
    </details>
    <details>
      <summary>扣除个人开支后还剩多少？</summary>
      <p v-if="holdings.length">按估值卖出全部持仓，累计净盈亏含已结算收益，已扣买卖费用和滑点。仅作估算，实际成交价格可能不同。</p>
      <p>填写从 {{ ledger.coverage.first_day || '期初' }} 到查询日的合计金额。仅在本页试算，不修改账本。</p>
      <div class="inputs">
        <label>现金开支（元）<input v-model.trim="cash" inputmode="decimal" autocomplete="off"></label>
        <label>时间折价（元）<input v-model.trim="time" inputmode="decimal" autocomplete="off"></label>
      </div>
      <p aria-live="polite">
        <template v-if="net == null">暂无可核算的累计净盈亏。</template>
        <template v-else-if="expenses === null">请填写两项非负金额，最多两位小数。没有开支请填 0。</template>
        <template v-else>{{ ledger.account.complete ? '' : '暂计 · ' }}{{ holdings.length ? '假设全部卖出' : '已结算' }}，扣除 {{ money(expenses) }} 元后净盈亏约
          <b :class="tone(net - expenses)">{{ gain(net - expenses) }} 元</b>。
        </template>
      </p>
    </details>
  </section>
</template>

<style scoped>
.account { overflow-wrap:anywhere; gap:9px }
.figures,.inputs,li { display:grid; align-items:center; gap:10px }
.figures { grid-template-columns:repeat(4,1fr); background:#f1f7f8; border-radius:9px; padding:12px }
.figures,.risk,.totals,li { font-size:14px }
.figures strong,li small,li div:nth-child(n+3) b { display:block }
.figures strong { font-size:clamp(17px,2vw,23px) }
.risk { color:var(--muted); column-gap:24px }
ul { padding:0; margin:0; list-style:none; border-bottom:1px solid var(--line) }
li { grid-template-columns:1.3fr 1.6fr 1fr 1fr; border-top:1px solid var(--line); padding:9px 0 }
li small { font-size:13px }
.account .pub-status,.attention { color:#80500c }
li p { grid-column:1/-1 }
.inputs { margin-top:8px; grid-template-columns:repeat(2,minmax(0,180px)) }
input { width:100%; padding:6px 9px; font-size:16px; color:var(--ink); border:1px solid #bfd0d8; border-radius:7px }
@media(max-width:760px) {
  .figures,li { grid-template-columns:repeat(2,minmax(0,1fr)); gap:6px }
  li { align-items:start }
  .figures { padding:8px }
  .figures strong { font-size:clamp(14px,4vw,18px) }
  .risk,.totals { gap:2px 12px }
}
</style>
