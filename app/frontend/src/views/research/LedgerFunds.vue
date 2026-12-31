<script setup lang="ts">
import { computed } from 'vue'
import { money } from './resultLibrary'
import { legacyEtfBudget } from './signalLedger'
import { wan } from './ledgerRules'
import type { AccountSummary } from './accountSummary'

const props = defineProps<{ summary: AccountSummary }>()
const ledger = computed(() => props.summary.ledger)
const capacity = (available: number, budget: number) => Math.floor((available + 1e-8) / budget)
const balance = computed(() => {
  const { rules, account, rows } = ledger.value
  if (!rules.etf_limit || !rules.stock) return
  const used = account.stock_used!, available = account.stock_available!
  return {
    used, available,
    gap: Math.max(0, rules.stock.limit - (used + available)),
    slots: capacity(available, rules.stock.notional),
    etfSlots: Math.min(capacity(account.etf_available!, rules.notional),
      rules.etf_max_positions ? Math.max(0, rules.etf_max_positions - account.etf_slots_used!) : Infinity),
    full: !!rules.etf_max_positions && account.etf_slots_used! >= rules.etf_max_positions,
    earlier: rules.etf_max_positions && rows.filter(r => r.asset !== 'stock' && r.first < rules.reserve_from!
      && (r.state === 'holding' || r.reserved > 0)).length,
    excess: Math.max(0, account.etf_used! - rules.etf_limit),
    next: props.summary.nextEtfExit,
  }
})
</script>

<template>
  <section v-if="balance && ledger.rules.stock && ledger.rules.etf_limit" class="funds" aria-label="共用现金和分类额度">
    <div class="pub-row">
      <b>可用现金 {{ money(ledger.account.cash) }} 元</b>
      <span v-if="ledger.account.complete">ETF 可覆盖 {{ balance.etfSlots }} 笔 · 个股可覆盖 {{ balance.slots }} 笔，每笔 {{ wan(ledger.rules.stock.notional) }}</span>
      <span v-else>金额暂计，待核对</span>
    </div>
    <div class="limits">
      <div>
        <b>ETF 上限 {{ wan(ledger.rules.etf_limit) }}<template v-if="ledger.rules.etf_max_positions"> · 已用 {{ ledger.account.etf_slots_used }} / {{ ledger.rules.etf_max_positions }} 笔</template></b>
        <span>已占 {{ money(ledger.account.etf_used!) }}</span>
        <span>可用 {{ money(ledger.account.etf_available!) }}</span>
      </div>
      <div>
        <b>个股预留 {{ wan(ledger.rules.stock.limit) }}</b>
        <span>已占 {{ money(balance.used) }}</span>
        <span>已留现金 {{ money(balance.available) }}</span>
      </div>
    </div>
    <div class="note" :class="{ short: balance.gap > 0 || balance.excess > 0 || balance.full }">
      <span v-if="balance.gap > 0">个股预留还差 {{ money(balance.gap) }} 元。</span>
      <span v-else>个股预留已到位。</span>
      <span v-if="balance.excess > 0">ETF 超限 {{ money(balance.excess) }} 元，暂停新增 ETF。原有持仓按原计划退出。</span>
      <span v-else-if="balance.full">ETF 已满 {{ ledger.rules.etf_max_positions }} 笔，暂停新增 ETF。</span>
      <span v-else-if="balance.gap > 0">先补足个股预留，暂停新增 ETF。</span>
      <span v-else>ETF 不能动用个股预留。</span>
      <span>ETF 新单每笔 {{ wan(ledger.rules.notional) }}。<template v-if="balance.earlier">{{ balance.earlier }} 笔旧单沿用 {{ wan(legacyEtfBudget) }}预算。</template></span>
      <span v-if="balance.next && (balance.gap > 0 || balance.excess > 0 || balance.full)">最近一笔 ETF 计划 {{ balance.next }} 收盘退出。若成交，回款下个交易日可用。</span>
    </div>
  </section>
  <span v-else>{{ ledger.account.complete ? '可用' : '暂计现金' }} {{ money(ledger.account.cash) }} 元</span>
</template>

<style scoped>
.funds { display:grid; gap:8px; padding:14px 16px; border-radius:10px; background:#eff6f7; font-size:14px; color:var(--ink); font-variant-numeric:tabular-nums }
.funds .pub-row { gap:4px 12px }
.limits,.limits > div { display:grid; gap:4px 14px }
.limits { grid-template-columns:1fr 1fr; padding:9px 0; border-block:1px solid #cddfe2 }
.limits > div { grid-template-columns:auto 1fr; align-items:center }
.limits > div + div { border-left:1px solid #cddfe2; padding-left:14px }
.limits b { grid-column:1/-1 }
.limits span:last-child { color:var(--accent); font-weight:600 }
.note { color:var(--muted); font-size:13px }
.note.short { color:#85500a }
@media(max-width:920px) {
  .limits > div { grid-template-columns:minmax(0,1fr) }
  .funds { padding:10px; font-size:13px }
  .limits { column-gap:7px }
  .limits > div + div { padding-left:7px }
}
</style>
