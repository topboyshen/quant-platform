<script setup lang="ts">
import { alerts } from './ledgerValuation'
import { money } from './resultLibrary'
import type { AccountSummary } from './accountSummary'

defineProps<{ summary: AccountSummary; warning: string; showCash?: boolean }>()
</script>

<template>
  <section class="pub-panel account" aria-label="模拟账户与退出提醒">
    <div class="pub-row">
      <h2>{{ summary.ledger.rules.capital / 10000 }} 万元模拟账户 · 持仓 {{ summary.holdings.length }} 笔</h2>
      <router-link to="/research/ledger">查看持仓、盈亏和回撤 →</router-link>
    </div>
    <p v-if="warning" class="pub-status" role="alert">{{ warning }}</p>
    <p v-if="!summary.ledger.account.complete" class="pub-status" role="status">账本未核齐，金额暂计。请先核对成交、到期记录和数据覆盖。</p>
    <p v-for="issue in summary.marks?.issues" :key="issue" class="pub-status">{{ issue }}</p>
    <ul v-if="summary.attention.length" aria-label="需要关注的持仓">
      <li v-for="{ r, p } in summary.attention" :key="r.event_id">
        <b>{{ r.name }} · {{ r.code }}</b>
        <span>{{ p ? alerts[p.alert] : '提醒待核对' }}<template v-if="r.expected_exit"> · 计划 {{ r.expected_exit }}</template></span>
        <span>{{ p?.message || r.reason }}<template v-if="p && p.price === null"> · 缺报价</template></span>
      </li>
    </ul>
    <div class="pub-links">
      <span v-if="showCash">账本现金 {{ money(summary.ledger.account.cash) }} 元</span>
      <span v-if="summary.ledger.account.reserved">暂留资金 {{ money(summary.ledger.account.reserved) }} 元</span>
      <span v-if="summary.nextExit">最早计划于 <b>{{ summary.nextExit }}</b> 收盘退出</span>
      <span v-else-if="!summary.holdings.length">暂无持仓</span>
      <router-link class="expense-link" to="/research/ledger#expenses">扣除个人开支后还剩多少？ →</router-link>
    </div>
    <small>前瞻模拟 · 仅统计定时信号，不含历史回测。{{ summary.quoteType }} {{ summary.marks?.basis_day }} · 账本时间 {{ summary.ledger.as_of.slice(0, 19).replace('T', ' ') }}（北京）<span v-if="summary.holdings.some(h => h.r.reference_basis === 'qfq')"> · 含前复权参考价</span></small>
  </section>
</template>

<style scoped>
.account { overflow-wrap:anywhere; gap:9px }
ul { padding:0; margin:0; list-style:none; border-bottom:1px solid var(--line) }
li { display:flex; flex-wrap:wrap; gap:3px 16px; border-top:1px solid var(--line); padding:9px 0; font-size:14px }
.account .pub-status,li span { color:#80500c }
</style>
