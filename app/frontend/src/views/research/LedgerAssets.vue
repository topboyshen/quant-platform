<script setup lang="ts">
import { computed } from 'vue'
import type { Valuation } from './ledgerValuation'
import { gain, money } from './resultLibrary'
import type { Ledger } from './signalLedger'

const props = defineProps<{ ledger: Ledger; marks?: Valuation }>()
const split = computed(() => {
  const marks = props.marks?.as_of === props.ledger.as_of ? props.marks : undefined
  const positions = new Map(marks?.positions.map(p => [p.event_id, p.floating]))
  return [false, true].map(stock => {
    const rows = props.ledger.rows.filter(r => (r.asset === 'stock') === stock)
    const held = rows.filter(r => r.state === 'holding')
    const settled = rows.filter(r => r.state === 'settled')
    const costs = rows.reduce((total, r) => total + (r.buy?.fee ?? 0) + (r.buy?.slippage ?? 0)
      + (r.sell?.fee ?? 0) + (r.sell?.slippage ?? 0), 0)
    const floating = held.every(r => positions.get(r.event_id) != null)
      ? gain(held.reduce((sum, r) => sum + positions.get(r.event_id)!, 0)) : '待核对'
    return {
      label: stock ? '个股' : 'ETF', count: held.length, costs,
      cost: held.reduce((total, r) => total + r.buy!.amount + r.buy!.fee, 0),
      settled: settled.length ? gain(settled.reduce((sum, r) => sum + r.net!, 0)) : '暂无',
      floating: held.length ? floating : '—',
    }
  })
})
</script>

<template>
  <div v-if="ledger.rules.stock" class="assets">
    <table aria-label="ETF 和个股持仓成本及盈亏（元）">
      <thead><tr><th>类别</th><th>持仓成本</th><th>税费与滑点</th><th>浮盈亏</th><th>已结算盈亏</th></tr></thead>
      <tbody>
        <tr v-for="a in split" :key="a.label">
          <th scope="row">{{ a.label }}<small>{{ a.count }} 笔持仓</small></th>
          <td data-label="持仓成本">{{ money(a.cost) }}</td>
          <td data-label="税费与滑点">{{ money(a.costs) }}</td>
          <td data-label="浮盈亏">{{ a.floating }}</td>
          <td data-label="已结算盈亏">{{ a.settled }}</td>
        </tr>
      </tbody>
    </table>
    <small>两类共用现金。累计税费和滑点已计入持仓成本或结算净盈亏。金额单位为元。</small>
  </div>
</template>

<style scoped>
.assets small { display:block; font-size:13px }
.assets > small { margin-top:6px }
@media(max-width:640px) {
  .assets :is(table,tbody,tr,th,td) { display:block }
  .assets thead { display:none }
  .assets tbody { display:grid; grid-template-columns:1fr 1fr; gap:10px }
  .assets tr { background:#f1f7f8; border-radius:8px; padding:10px }
  .assets :is(th,td) { text-align:left; padding:3px 0; border:0 }
  .assets td::before { content:attr(data-label); color:var(--muted); font-size:12px }
  .assets th,.assets td { display:flex; flex-wrap:wrap; gap:0 5px; justify-content:space-between; align-items:center }
}
</style>
