<script setup lang="ts">
import { computed, ref } from 'vue'
import { money } from './resultLibrary'

const props = defineProps<{ capital: number }>()
const monthly = 30000
const annual = monthly * 12
const rate = ref('8')
const scenario = computed(() => {
  const value = rate.value
  if (!/^-?\d{1,3}(\.\d{1,2})?$/.test(value) || Number(value) < -100) return null
  const profit = Math.round(props.capital * Number(value)) / 100
  const gap = Math.max(0, annual - profit)
  return { profit, gap, average: gap / 12 }
})
</script>

<template>
  <details class="gap">
    <summary>每月取 3 万元，保住本金还差多少？</summary>
    <p>按 {{ money(capital) }} 元本金，每年取 36 万元并保持年末本金不变，需要赚到相当于年初本金 {{ annual * 100 / capital }}% 的净利润。若每月末提款后都要保住本金，每月需净赚 {{ monthly * 100 / capital }}%。</p>
    <label>假设全年净利润占年初本金（%）
      <input v-model.trim="rate" inputmode="decimal" autocomplete="off" aria-label="假设全年净利润占年初本金的百分比">
    </label>
    <div aria-live="polite">
      <p v-if="!scenario">请填写 −100 至 999.99 之间的数，最多两位小数。</p>
      <p v-else>全年净利润 <b>{{ money(scenario.profit) }}</b> 元，全年缺口 <b>{{ money(scenario.gap) }}</b> 元，平均每月缺口 <b>{{ money(scenario.average) }}</b> 元。</p>
    </div>
    <p>假设已扣交易成本、个人开支和时间折价，仅做收支测算。实际收益逐月波动，年度金额够也可能遇到当月现金不足。输入值不代表预测，不影响账本。</p>
  </details>
</template>

<style scoped>
.gap label { display:flex; flex-wrap:wrap; align-items:center; gap:8px; margin-top:10px; color:var(--ink) }
.gap input { width:96px; padding:6px 8px; font-size:16px; border:1px solid #b5c7d1; border-radius:6px }
.gap b { color:var(--ink) }
</style>
