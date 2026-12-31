<script setup lang="ts">
import { computed, ref } from 'vue'
import { roundTrip } from './tradeCosts'
import { money } from './resultLibrary'

const defaultBudget = '70000'
const budget = ref(defaultBudget), price = ref('1.000'), extra = ref('0')
const estimate = computed(() => roundTrip(budget.value, price.value, extra.value))
function reset() {
  budget.value = defaultBudget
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
      <label>本次个人开支（元）<input v-model="extra" inputmode="decimal" autocomplete="off"></label>
      <button type="button" @click="reset">恢复示例</button>
    </div>
    <p class="pub-caption">按 ETF 新单预算 7 万元和 1 元假设价演示。核对旧单时可改为 10 万元。个人开支填分摊到这一笔的现金和时间成本。试算只在本页进行，不改账户额度和持仓。</p>
    <details>
      <summary>费用怎么算？</summary>
      <p>按系统 ETF 模拟口径，买卖各计万分之三佣金，单边最低 5 元，各计万分之五滑点，模拟印花税为零。按 100 份一手计入买入费用后取可买整手，剩余现金不计息。个人开支另扣一次。</p>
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
