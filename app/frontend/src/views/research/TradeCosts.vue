<script setup lang="ts">
import { computed, ref } from 'vue'
import { etfFees, wan } from './ledgerRules'
import { etfBudget, currentEtfBudget, type Ledger } from './signalLedger'
import { roundTrip, trialFees } from './tradeCosts'
import { money } from './resultLibrary'

const props = defineProps<{ rules?: Ledger['rules']; day?: string }>()
const example = computed(() => props.day ? etfBudget(props.rules ?? currentEtfBudget, props.day) : currentEtfBudget.notional)
const custom = ref<string>()
const budget = computed({
  get: () => custom.value ?? String(example.value),
  set: (value: string) => { custom.value = value },
})
const price = ref('1.000'), extra = ref('0')
const estimate = computed(() => roundTrip(budget.value, price.value, extra.value))
function reset() {
  custom.value = undefined
  price.value = '1.000'
  extra.value = '0'
}
</script>

<template>
  <section class="pub-panel trade-costs">
    <div class="pub-row">
      <h2>一笔 ETF 交易，涨多少才保本？</h2>
      <span class="pub-status">假设成交 · 仅作试算</span>
    </div>
    <div aria-live="polite">
      <template v-if="estimate.state === 'ready'">
        <p>按下方假设买入 {{ estimate.shares.toLocaleString('zh-CN') }} 份，价格不动也要付出 <b>{{ money(estimate.tradingCost) }} 元</b>交易成本。
          {{ estimate.extra ? '再算上个人开支' : '暂不计个人开支' }}，涨幅约需
          <b class="threshold">{{ estimate.requiredPct.toFixed(4) }}%</b> 才能保本。</p>
        <div class="examples">
          <div v-for="o in estimate.outcomes" :key="o.move">
            <span>{{ o.move === 0 ? '价格不变' : o.move > 0 ? '如果涨 1%' : '如果跌 1%' }}</span>
            <b :class="{ loss: o.net < 0 }">{{ o.net < 0 ? '亏' : o.net > 0 ? '赚' : '持平' }} {{ money(Math.abs(o.net)) }} 元</b>
          </div>
        </div>
      </template>
      <p v-else-if="estimate.state === 'unfunded'">这笔模拟资金付不起一手和买入费用，无法计算成交结果。</p>
      <p v-else>请填写正数金额与价格，个人开支可填 0。整数部分最多 8 位，金额最多两位小数，价格最多四位。</p>
    </div>
    <div class="inputs">
      <label>模拟资金（元）<input v-model="budget" inputmode="decimal" autocomplete="off"></label>
      <label>假设开盘价（元）<input v-model="price" inputmode="decimal" autocomplete="off"></label>
      <label>单笔假设开支（元）<input v-model="extra" inputmode="decimal" autocomplete="off"></label>
      <button type="button" @click="reset">恢复示例</button>
    </div>
    <p class="pub-caption">示例用 {{ wan(example) }} 和 1 元假设价。<template v-if="rules && day">预算按 {{ day }} 新增信号计算。</template>核对旧单时可改填首次信号预算。单笔假设开支只填分摊到本笔的现金和时间成本，与模拟账户的期内开支分开试算。</p>
    <details>
      <summary>费用怎么算？</summary>
      <p>{{ etfFees(rules ?? trialFees) }}计入买入费用后取可买整手，剩余现金不计息。个人开支另扣一次。</p>
      <p>涨跌从假设开盘价算起，保本涨幅向上取到小数点后四位。未模拟停牌、涨跌停、价格档位和实际成交。试算只说明在这些条件下要赚回多少成本，不能预测涨跌或决定仓位。</p>
    </details>
  </section>
</template>

<style scoped>
.threshold { font-size:20px; color:var(--accent) }
.examples,.inputs { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:12px; align-items:end }
.examples { background:#f0f6f7; border-radius:10px; padding:14px 16px; margin-top:10px }
.examples div,label { display:grid; gap:4px }
.examples b { font-size:18px; color:var(--accent); overflow-wrap:anywhere }
.examples .loss { color:#95412b }
label,.examples span,details p { font-size:14px; color:var(--muted) }
.inputs { grid-template-columns:repeat(3,minmax(0,1fr)) auto }
input { padding:8px 10px; border:1px solid #bfd0d8; border-radius:7px; font:inherit; font-size:16px; line-height:1.4; color:var(--ink); width:100% }
details p { margin-top:8px }
@media(max-width:700px) {
  .inputs,.examples { grid-template-columns:1fr }
  .examples div { grid-template-columns:1fr auto; align-items:baseline }
  .examples b { font-size:16px }
}
</style>
