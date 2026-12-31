<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import type { AccountSummary } from './accountSummary'
import { gain, money } from './resultLibrary'

const props = defineProps<{ summary: AccountSummary; expand: boolean }>()
const panel = ref<HTMLDetailsElement>()
onMounted(() => {
  if (!props.expand || !panel.value) return
  panel.value.open = true
  panel.value.querySelector('summary')?.focus({ preventScroll: true })
  panel.value.scrollIntoView?.({ block: 'start' })
})

const cash = ref(''), time = ref('')
watch(() => props.summary.ledger.as_of.slice(0, 10), () => { cash.value = time.value = '' })
const expenses = computed(() => {
  const values = [cash.value, time.value]
  if (!values.every(v => /^\d{1,8}(\.\d{1,2})?$/.test(v))) return null
  return values.reduce((sum, v) => sum + Math.round(Number(v) * 100), 0) / 100
})
</script>

<template>
  <details id="expenses" ref="panel">
    <summary>扣除个人开支后还剩多少？{{ expenses === null ? '（待填写）' : '' }}</summary>
    <p>填写 {{ summary.ledger.coverage.first_day || '期初' }} 至 {{ summary.ledger.as_of.slice(0, 10) }} 的合计开支。只在本页试算，不写入账本。刷新网页或跨日后清除。</p>
    <div class="pub-links costs">
      <label>现金开支（元）<input v-model.trim="cash" inputmode="decimal" autocomplete="off"></label>
      <label>时间折价（元）<input v-model.trim="time" inputmode="decimal" autocomplete="off"></label>
    </div>
    <div aria-live="polite">
      <p v-if="expenses === null">待核算。请填写两项非负金额，整数最多 8 位，小数最多 2 位。没有开支请填 0。</p>
      <p v-else>以下两项各按同一笔开支 {{ money(expenses) }} 元计算。<span v-if="!summary.ledger.account.complete">账本未核齐，金额暂计。</span></p>
      <div class="totals">
        <div data-testid="settled-after-costs">已结算净盈亏
          <b v-if="summary.settled === null">暂无已结算记录</b>
          <b v-else>{{ expenses === null ? '待填写' : gain(summary.settled - expenses) + ' 元' }}</b>
        </div>
        <div data-testid="liquidation-after-costs">假设全部卖出后的累计净盈亏
          <b v-if="summary.ledger.coverage.invalid_sources">来源异常，待核对</b>
          <b v-else-if="summary.liquidation === null">{{ summary.holdings.length ? '报价缺失或估值失效，暂不能估算' : '暂无持仓或结算记录' }}</b>
          <b v-else>{{ expenses === null ? '待填写' : gain(summary.liquidation - expenses) + ' 元' }}</b>
        </div>
      </div>
    </div>
    <p>累计数已含已结算盈亏，两个结果不能相加。交易费用和滑点已计入，个人开支只扣一次。
      <template v-if="summary.holdings.length">估算依据为{{ summary.quoteType }} {{ summary.marks?.basis_day }}，实际成交可能不同。</template>
      <template v-else>当前没有持仓。</template>
    </p>
  </details>
</template>

<style scoped>
details { scroll-margin-top:16px }
summary { padding-block:10px; width:100% }
.costs,.totals { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:8px; margin-top:10px }
.costs label,.totals > div { display:grid; grid-template-columns:minmax(0,1fr); min-width:0; overflow-wrap:anywhere; gap:4px; align-content:start }
.costs input { width:100%; max-width:180px; min-width:0; box-sizing:border-box; padding:7px 10px; border:1px solid #bfd0d8; border-radius:7px; font-size:16px; color:var(--ink) }
.totals { padding:10px; background:#eff6f7; font-size:14px; border-radius:8px }
.totals b { color:var(--ink); font-size:16px }
@media (max-width:360px) { .costs,.totals { grid-template-columns:1fr } }
</style>
