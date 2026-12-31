<script setup lang="ts">
import { kinds } from './nextSession'
import { gain, money } from './resultLibrary'
import { etfBudget, states, unit, type Ledger, type LedgerRow } from './signalLedger'

defineProps<{ row: LedgerRow; origin: LedgerRow; rules: Ledger['rules']; showPlan: boolean }>()
const price = (n: number) => String(Number(n.toFixed(10)))
</script>

<template>
  <details class="entry" :data-state="row.state">
    <summary>
      <span class="event">{{ row.trade_date }}<small>{{ row.state === 'repeat' ? '重复提醒' : '新增信号' }}</small></span>
      <span>{{ row.name }} · {{ row.code }}<small>{{ row.asset === 'stock' ? '个股 · 强势行业第一名' : 'ETF · ' + (kinds[row.kind] || row.kind) }}</small></span>
      <span class="state">{{ showPlan && row.planned === 0 ? '未分预算' : states[row.state] }}</span>
      <b v-if="row.net !== null" :class="row.net >= 0 ? 'pub-profit' : 'pub-loss'">{{ gain(row.net) }} 元</b>
      <span v-else class="reason">{{ row.reason }}</span>
    </summary>
    <div class="trace">
      <div class="pub-row">
        <span>信号数据日 {{ row.source }} · 首次出现 {{ row.first }}</span>
        <router-link :to="{ path: '/signals', query: { run: row.run_id } }">{{ row.asset === 'stock' ? '同日 ETF 运行' : '查看运行' }} #{{ row.run_id }} →</router-link>
      </div>
      <p>事件编号 {{ row.event_id }}</p>
      <p v-if="row.asset === 'stock'">行业 ETF {{ row.sector }} · 个股分配顺序 {{ row.rank }} · 单笔上限 {{ money(row.budget!) }} 元。按未复权日线模拟，不重复加仓。</p>
      <p v-else>首次 ETF 信号预算 {{ money(etfBudget(rules, origin.first)) }} 元。本次信号参考价{{ row.reference_basis === 'qfq' ? '使用前复权' : row.reference_basis === 'raw' ? '使用原价' : '口径未确认' }}。模拟成交按记录复算，不代表券商成交。</p>
      <p v-if="showPlan && row.planned !== undefined">本次预分配 {{ money(row.planned) }} 元，开盘前不扣款。</p>
      <div v-if="row.state === 'repeat'" class="pub-row">
        <b>此次重复不再记账。下方为首次信号的账目（{{ states[origin.state] }}）。</b>
        <router-link :to="{ path: '/signals', query: { run: origin.run_id } }">首次运行 #{{ origin.run_id }} →</router-link>
      </div>
      <p>{{ origin.reason }}</p>
      <p>
        首次可交易 {{ origin.entry_date ? origin.entry_date + ' 开盘' : '待确定' }}
        · 计划退出 {{ origin.expected_exit ? origin.expected_exit + ' 收盘' : '待确定' }}
      </p>
      <p v-if="origin.cash_before !== null">尝试前可用 {{ money(origin.cash_before) }} 元
        <span v-if="origin.reserved"> · 待核对，暂留 {{ money(origin.reserved) }} 元</span>
      </p>
      <div v-if="origin.buy" class="legs">
        <div>
          <b>{{ origin.entry_date }} 模拟买入</b>
          <p>开盘价 {{ origin.buy.price }} 元 · 滑点 {{ money(origin.buy.slippage) }} 元</p>
          <p>{{ origin.buy.shares }} {{ unit(origin) }} × {{ price(origin.buy.fill) }} 元 ＋ 费用 {{ money(origin.buy.fee) }} 元</p>
          <p v-if="origin.asset === 'stock'">含佣金 {{ money(origin.buy.commission!) }} 元、过户费 {{ money(origin.buy.transfer!) }} 元</p>
          <p>实付 {{ money(origin.buy.amount + origin.buy.fee) }} 元</p>
          <p v-if="origin.cash_after_buy !== null">买入后可用 {{ money(origin.cash_after_buy) }} 元</p>
        </div>
        <div v-if="origin.sell">
          <b>{{ origin.exit_date }} 模拟卖出</b>
          <p>收盘价 {{ origin.sell.price }} 元 · 滑点 {{ money(origin.sell.slippage) }} 元</p>
          <p>{{ origin.sell.shares }} {{ unit(origin) }} × {{ price(origin.sell.fill) }} 元 − 费用 {{ money(origin.sell.fee) }} 元</p>
          <p v-if="origin.asset === 'stock'">含佣金 {{ money(origin.sell.commission!) }} 元、过户费 {{ money(origin.sell.transfer!) }} 元、印花税 {{ money(origin.sell.stamp!) }} 元</p>
          <p>实收 {{ money(origin.sell.amount - origin.sell.fee) }} 元</p>
          <p v-if="origin.cash_after_exit !== null">卖出后可用 {{ money(origin.cash_after_exit) }} 元</p>
        </div>
      </div>
      <template v-if="origin.net !== null && origin.fees !== null && origin.slippage !== null && origin.gross !== null">
        <b>模拟净盈亏 {{ gain(origin.net) }} 元 ＝ 毛盈亏 {{ gain(origin.gross) }} − 费用 {{ money(origin.fees) }} − 滑点 {{ money(origin.slippage) }}</b>
        <p v-if="origin.benchmark && origin.excess !== null">
          同期 {{ origin.benchmark.code }} · {{ origin.benchmark.buy.shares }} 份 ·
          买入价 {{ price(origin.benchmark.buy.fill) }} 元 · 卖出价 {{ price(origin.benchmark.sell.fill) }} 元 ·
          费用 {{ money(origin.benchmark.buy.fee + origin.benchmark.sell.fee) }} 元 ·
          净盈亏 {{ gain(origin.benchmark.net) }} 元 · 本笔相差 {{ gain(origin.excess) }} 元
        </p>
        <p v-else-if="origin.asset === 'stock'">个股按实际模拟金额结算，不参与 ETF 的逐笔对照。</p>
        <p v-else>缺少可比的同期成交，暂不计算差额。</p>
      </template>
      <details>
        <summary>查看原始记录编号</summary>
        <p>本次决策 #{{ row.decision_id }} · {{ row.decision_uid }} · 运行尝试 {{ row.attempt_id }}</p>
        <p v-if="origin.outcome_uid">来源记录 T+{{ origin.horizon }} · {{ origin.outcome_uid }} · 修订 {{ origin.revision }}</p>
      </details>
    </div>
  </details>
</template>

<style scoped>
.entry { border-top:1px solid var(--line) }
.entry > summary { width:100%; display:grid; align-items:center; gap:12px; padding:14px 0; color:var(--ink);
  grid-template-columns:1fr 2fr .75fr 2fr 18px; font-size:15px }
.entry > summary::after { content:'＋'; color:var(--accent); justify-self:end }
.entry[open] > summary::after { content:'−' }
.entry > summary:hover { background:#f4f9fa }
.entry small { display:block }
.state { background:#e9f5f2; color:var(--accent); justify-self:start; padding:3px 9px; border-radius:6px }
[data-state=unknown] .state { background:#fff4dc; color:#79500c }
[data-state=repeat] .state,[data-state=unfilled] .state { background:#eff3f5; color:var(--muted) }
.reason { font-weight:400; color:var(--muted); font-size:14px }
.trace { margin:0 0 14px; padding:16px; border-radius:10px; background:#f2f7f9; display:grid; gap:8px; overflow-wrap:anywhere }
.entry .trace p { color:var(--ink); padding:0 }
.legs { display:grid; grid-template-columns:1fr 1fr; gap:12px; margin-block:4px }
.legs div { background:white; border-radius:8px; padding:12px }
.legs b,.trace b { color:var(--ink) }
@media(max-width:780px) {
  .entry > summary { grid-template-columns:1fr auto 15px; gap:4px 8px; font-size:14px }
  .entry > summary::after { grid-column:3; grid-row:1 / 4 }
  .event { grid-column:1 / 3; font-size:13px; color:var(--muted) }
  .event small { display:inline; margin-left:8px; font-size:13px }
  .reason,.entry > summary b { grid-column:1 / 3 }
  .state { justify-self:end }
  .legs { grid-template-columns:1fr }
  .trace { padding:12px }
}
</style>
