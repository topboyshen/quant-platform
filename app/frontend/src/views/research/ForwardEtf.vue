<script setup lang="ts">
import { computed } from 'vue'
import { forwardEtf } from './forwardEtf'
import { gain, money, pct } from './resultLibrary'
import { states, type Ledger } from './signalLedger'

const props = defineProps<{ ledger: Ledger }>()
const group = computed(() => forwardEtf(props.ledger))
const difference = (amount: number, budget: number) => gain(amount) + ' 元（' +
  (amount > 0 ? '+' : '') + (amount * 100 / budget).toFixed(2) + ' 个百分点）'
</script>

<template>
  <section v-if="group" class="pub-panel cohort" aria-label="首批 ETF 前瞻结算">
    <div class="pub-row">
      <h2>首批 ETF · T+{{ ledger.rules.horizon }} 前瞻结算</h2>
      <span>已结算 {{ group.settled }} / {{ group.entries.length }} 笔</span>
    </div>
    <p v-if="!group.intact" class="pub-status">首批信号或覆盖记录未核齐，暂不合计。请检查数据覆盖和原始预算。</p>
    <p v-else-if="group.net === null">整批净收益待结算。持仓浮盈不计入，重复提醒不加仓。</p>
    <div v-else class="totals">
      <div>扣交易成本后<strong>{{ gain(group.net) }} 元（{{ pct(group.net / group.budget) }}）</strong></div>
      <div>同期 {{ ledger.rules.benchmark_code }}<strong>{{ group.benchmark === null ? '待核对' : gain(group.benchmark) + ' 元' }}</strong></div>
      <div>超额收益<strong>{{ group.excess === null ? '待核对' : difference(group.excess, group.budget) }}</strong></div>
    </div>
    <ul>
      <li v-for="{ r, budget, net, benchmark, excess, overdue } in group.entries" :key="r.event_id">
        <div><b>{{ r.name }} · {{ r.code }}</b><small>首次 {{ r.first }} · 预算 {{ money(budget) }} 元</small></div>
        <div v-if="net === null">
          <b>{{ overdue ? '已到期，待核对' : states[r.state] }}</b>
          <small>{{ r.expected_exit && r.state === 'holding' ? '计划退出 ' + r.expected_exit : r.reason }}</small>
        </div>
        <div v-else>
          <b>{{ r.exit_date }} 净盈亏 {{ gain(net) }} 元（{{ pct(net / budget) }}）</b>
          <small v-if="excess !== null && benchmark !== null">{{ ledger.rules.benchmark_code }} 净盈亏 {{ gain(benchmark) }} 元 · 超额 {{ difference(excess, budget) }}</small>
          <small v-else>同期对照缺失，超额待核对</small>
        </div>
      </li>
    </ul>
    <details>
      <summary>截至 {{ group.cutoff }}，{{ group.reminders }} 条提醒如何合并成 {{ group.entries.length }} 笔？</summary>
      <p>仅看预算调整前首次出现的 ETF。按代码、信号类型和来源日去重，只认首次记录。每笔沿用原预算，后来的新单和个股另计。</p>
      <p>每笔用相同预算、买卖日和费用模拟 {{ ledger.rules.benchmark_code }}。净盈亏已扣买卖费用和滑点，未扣个人开支。超额为两者净盈亏之差，收益率以原预算为分母，不年化。整批结算后才合计，缺少任何对照都不合计超额。</p>
    </details>
  </section>
</template>

<style scoped>
.cohort { overflow-wrap:anywhere }
.cohort ul { margin:0; padding:0; list-style:none }
.cohort li { display:grid; grid-template-columns:2fr 3fr; gap:4px 18px; padding:10px 0; border-top:1px solid var(--line); font-size:14px }
.cohort small,.totals strong { display:block; margin-top:3px }
.cohort small { font-size:13px; color:var(--muted) }
.totals { display:grid; gap:8px; grid-template-columns:repeat(3,minmax(0,1fr)); background:#eff6f7; padding:12px; border-radius:8px; font-size:14px }
@media(max-width:680px) { .cohort li,.totals { grid-template-columns:minmax(0,1fr) } }
</style>
