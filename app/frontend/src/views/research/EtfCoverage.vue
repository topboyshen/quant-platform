<script setup lang="ts">
import { computed, ref } from 'vue'
import type { Wave } from './etfReport'
import { gain, pct } from './resultLibrary'

const props = defineProps<{ waves: Wave[]; dates: string[]; eligible: string }>()
const threshold = ref(1)
const offset = ref(0)
const wave = computed(() => props.waves[threshold.value])
const period = computed(() => wave.value.windows[offset.value])
const signals = computed(() => wave.value.signals)
const first = computed(() => props.dates.indexOf(props.eligible) + offset.value)
const parts = computed(() => {
  const w = period.value
  return [
    { label: '持有过', value: w.full + w.partial, color: '#08756b' },
    { label: '有信号没买', value: w.denied, color: '#bf6729' },
    { label: '没有新信号', value: w.silent, color: '#7890a3' },
  ]
})
const summary = computed(() => {
  const ratios = wave.value.windows.flatMap(w => w.capture === null || w.neutral === null ? [] : [w.capture])
  const ahead = wave.value.windows.filter(w => w.capture !== null && w.neutral !== null && w.capture > w.neutral).length
  return { count: ratios.length, low: Math.min(...ratios), high: Math.max(...ratios), ahead }
})
</script>

<template>
  <div class="pub-row">
    <h2>从 40 只 ETF 看，大行情漏在哪一步？</h2>
    <div class="pub-options" role="group" aria-label="大行情涨幅门槛">
      <button v-for="(w,i) in waves" :key="w.threshold" :aria-pressed="i === threshold"
        @click="threshold = i">涨 ≥ {{ w.threshold }}%</button>
    </div>
  </div>
  <div class="pub-split" aria-live="polite">
    <section class="pub-panel" aria-label="全池大行情">
      <h3>按固定区间统计</h3>
      <p>从 {{ dates[first] }} 起，每只 ETF 每 20 个交易日分一段，不重叠，尾段不满 20 日不计。共 {{ period.total }} 段，其中 {{ period.big }} 段涨幅达到 {{ wave.threshold }}%。</p>
      <template v-if="period.big">
        <strong>{{ period.big }} 段里，持有过 {{ parts[0].value }} 段</strong>
        <div class="distribution" aria-hidden="true">
          <i v-for="part in parts" :key="part.label" :style="{width: part.value / period.big * 100 + '%', background: part.color}" />
        </div>
        <div class="key">
          <span v-for="part in parts" :key="part.label"><i :style="{background: part.color}" />{{ part.label }} <b>{{ part.value }}</b></span>
        </div>
        <p>全程持有 {{ period.full }} 段，只持有一部分 {{ period.partial }} 段。有过持仓也可能错过主升日。</p>
        <div v-if="period.capture !== null && period.neutral !== null" class="movement">
          <div>实际覆盖的涨幅<strong>{{ pct(period.capture) }}</strong></div>
          <div>同样只数等概率持有<strong>{{ pct(period.neutral) }}</strong></div>
        </div>
        <p>把这些行情的涨幅合计为 100%，只算实际持有期间的涨跌，按段初等额计算。这是持仓覆盖程度，不能当成账户收益率。</p>
      </template>
      <p v-else>这个起点下没有符合条件的大行情，无法计算覆盖比例。</p>
      <details>
        <summary>换个起点，结果还成立吗？</summary>
        <p v-if="summary.count">平移起点后，涨幅覆盖在 {{ pct(summary.low) }} 至 {{ pct(summary.high) }} 之间。{{ summary.count }} 个可比起点中有 {{ summary.ahead }} 个高于等概率参照。各起点使用重叠行情。</p>
        <label class="offset">起点后移 {{ offset }} 个交易日
          <input v-model.number="offset" type="range" min="0" max="19" aria-label="区间起点后移" :aria-valuetext="dates[first]">
        </label>
        <button v-if="offset" @click="offset = 0">恢复首个起点</button>
        <p>只改变固定区间的起点，不改变原信号、持仓和成交。参照按同一天、同一时段实际持有的不同 ETF 只数，在 40 只中等概率分配。卖出当晚起不再计算隔夜收益。同一只重叠持仓只算一次。</p>
      </details>
    </section>
    <section class="pub-panel" aria-label="已出信号的大行情">
      <h3>只看发出过的信号</h3>
      <p>这次从每条信号的首次尝试买入日算起。共 {{ signals.total }} 条，满 20 天的有 {{ signals.mature }} 条，剩余 {{ signals.total - signals.mature }} 条不参与涨幅分组。</p>
      <strong>{{ signals.big }} 条涨幅达 {{ wave.threshold }}%，买到 {{ signals.bought }} 条</strong>
      <dl>
        <div><dt>三笔持仓已满</dt><dd>{{ signals.slots }} 条</dd></div>
        <div><dt>现金或剩余额度不足</dt><dd>{{ signals.cash }} 条</dd></div>
        <div><dt>买到的这批交易合计</dt><dd>{{ gain(signals.net) }} 元</dd></div>
      </dl>
      <p>交易盈亏含分配款，已扣交易成本，未分摊个人开支。未买到的信号没有计入收益。</p>
      <p class="hint">两个统计的起点不同，不能相加。大行情按首日开盘至第 20 日收盘、含分红拆分的费前涨幅事后标记，买入时不知道结果。</p>
    </section>
  </div>
</template>

<style scoped>
.distribution { display:flex; height:18px; border-radius:5px; overflow:hidden; background:#edf3f5 }
.key { display:flex; flex-wrap:wrap; gap:5px 18px; font-size:14px }
.key i { display:inline-block; width:10px; height:10px; border-radius:2px; margin-right:6px }
.movement { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:8px; font-size:14px }
.movement > div,.hint { padding:12px 14px; background:#f2f6f9; border-radius:9px }
.movement > div:first-child { background:#e6f5f1; color:#075d54 }
.movement strong { display:block; margin-top:5px }
.offset { display:grid; gap:6px; margin:14px 0; font-weight:600 }
.offset input { width:100%; accent-color:#056c63 }
@media(max-width:480px) {
  .movement { font-size:13px }
  .movement > div { padding:10px }
  .key { gap:6px 12px; font-size:13px }
}
</style>
