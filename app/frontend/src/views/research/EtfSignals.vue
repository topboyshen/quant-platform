<script setup lang="ts">
import { eventState } from './decision'
import { kinds, type Observation, type Ready } from './nextSession'
import { etfBudget, type Ledger } from './signalLedger'
import { wan } from './ledgerRules'

defineProps<{ ready: Ready; signals: Observation[]; ledger?: Ledger; center?: boolean }>()
</script>

<template>
  <div v-for="s in signals" :key="JSON.stringify([s.code, s.kind, s.source])" class="signal watch-row" :class="{ center }">
    <span><b>{{ s.name }}</b> {{ s.code }}</span>
    <span>{{ kinds[s.kind] || s.kind }}<small>信号数据日 {{ s.source }}</small></span>
    <span :class="{ fresh: s.first === ready.close_day }">
      {{ s.first === ready.close_day ? '本次新增' : '重复 · 首次 ' + s.first }}
      <small v-if="ledger && etfBudget(ledger.rules, s.first) !== ledger.rules.notional">旧单预算 {{ wan(etfBudget(ledger.rules, s.first)) }}</small>
    </span>
    <span v-if="center">{{ eventState(ready, s, ledger) }}</span>
  </div>
</template>

<style scoped>
.watch-row { display:grid; align-items:center; grid-template-columns:1fr 1.25fr 1fr; gap:10px; padding:9px 0; border-top:1px solid var(--line); font-size:14px; overflow-wrap:anywhere }
.watch-row.center { grid-template-columns:1fr 1.25fr 1fr 1fr }
.watch-row small { display:block; font-size:13px }
.fresh { color:var(--accent); font-weight:600 }
@media(max-width:820px) { .watch-row,.watch-row.center { grid-template-columns:1fr 1fr } }
@media(max-width:480px) { .watch-row,.watch-row.center { grid-template-columns:1fr; gap:3px } }
</style>
