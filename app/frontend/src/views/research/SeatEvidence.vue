<script setup lang="ts">
import { computed } from 'vue'
import { gain, money, pct } from './resultLibrary'
import { methods, type SeatReport, type SeatTrial } from './seatReport'

const props = defineProps<{ report: SeatReport; trial: SeatTrial; refTrial: SeatTrial }>()
const n = computed(() => props.trial.info)
const r = computed(() => props.trial.result)
const ref = computed(() => props.refTrial.result)
const trades = computed(() => ref.value.label === 'rank' ? props.trial.ranked : props.trial.impact)
const big = computed(() => n.value.big_first + n.value.big_cash + n.value.big_same + n.value.big_prior)
const solo = computed(() => props.report.single)
const summary = {
  fixed: '按代码顺序分配，满仓时放弃这次信号。第 20 个交易日收盘退出。',
  rank: '同一开盘先买 20 日涨幅靠前的 ETF。没有空位就放弃，也不提前卖。',
  wait: '同日新单先排序。满仓且 3 个交易日内将有空位时，给最强合格候选再争取一次机会。',
  direct: '同日新单沿用代码顺序。满仓且 3 日内没有空位时，按择弱规则提前卖出。',
  switch: '同日新单先排序。满仓且 3 日内没有空位时，按择弱规则提前卖出。',
  active: '排序后换仓，放宽旧仓条件。仍须持有满 5 日，但只要新标的更强，不再要求旧仓跌破均线或领先 5 个百分点。',
  combined: '先排序，3 日内有到期就等，否则按择弱规则换仓。',
}
</script>

<template>
  <section class="pub-panel">
    <h2>{{ methods[r.label] }}怎样分配三个席位？</h2>
    <p>{{ summary[r.label] }}</p>
    <div class="seat-cols">
      <div>
        <h3>首次申请</h3>
        <dl>
          <div><dt>按时买入</dt><dd>{{ n.first }} 次</dd></div>
          <div><dt>前一晚已经满仓</dt><dd>{{ n.prior }} 次</dd></div>
          <div><dt>同一开盘被先占满</dt><dd>{{ n.same }} 次</dd></div>
          <div><dt>现金预留或额度不足</dt><dd>{{ n.cash }} 次</dd></div>
          <div><dt>原始申请合计</dt><dd>{{ n.first + n.prior + n.same + n.cash }} 次</dd></div>
        </dl>
      </div>
      <div>
        <h3>满仓后再申请一次</h3>
        <dl>
          <div><dt>等待到期后买到</dt><dd>{{ n.wait_buys }} / {{ n.waits }} 次</dd></div>
          <div><dt>提前卖出后买到</dt><dd>{{ n.swap_buys }} / {{ n.swaps }} 次</dd></div>
          <div><dt>再次申请仍未成交</dt><dd>{{ n.failed }} 次</dd></div>
          <div><dt>到期末仍在等</dt><dd>{{ n.pending }} 次</dd></div>
          <div><dt>含首次共买入 ETF</dt><dd>{{ n.first + n.wait_buys + n.swap_buys }} 笔</dd></div>
        </dl>
      </div>
    </div>
    <p>有 {{ n.mature }} 次申请走完原定 20 日，其中事后涨幅达到 10% 的有 {{ big }} 次。按时买到 {{ n.big_first }} 次，后来才买到 {{ n.big_late }} 次。晚买可能错过前段涨幅，按时买也可能早卖。该标签未参与选股或换仓。</p>
    <details>
      <summary>展开看择弱、等待和成交顺序</summary>
      <p>按前一收盘的 20 日复权涨幅排序，同分按代码。候选必须尚未持有、涨幅为正且收盘不低于 10 日均线。只在收盘已满三笔且无挂起候选时选一个，不临时腾挪同一开盘的空位。</p>
      <p>择弱换仓先排除 3 日内有自然退出的一组。在已持有至少 5 日且低于 10 日线的旧仓中取最弱一笔，新标的必须至少领先 5 个百分点。积极换仓沿用最近到期和最短持有约束。</p>
      <p>次日开盘先卖旧仓，资金和位置最早再下一开盘才可用。等待则在最早到期收盘后的首个开盘申请。候选只重试一次，优先于当日新单，仍按实际资金、含费限额和整手计算。成交失败也保留原卖出。买入日算第 1 日。</p>
    </details>
  </section>
  <section class="pub-panel">
    <h2>和{{ methods[ref.label] }}相比，钱从哪里来？</h2>
    <div class="seat-cols">
      <dl>
        <div><dt>共同 ETF 交易的盈亏变化</dt><dd>{{ gain(trades.common) }}</dd></div>
        <div><dt>新增 {{ trades.added }} 笔的盈亏</dt><dd>{{ gain(trades.added_net) }}</dd></div>
        <div><dt>少做 {{ trades.displaced }} 笔的影响</dt><dd>{{ gain(-trades.displaced_net || 0) }}</dd></div>
        <div><dt>ETF 合计变化（元）</dt><dd>{{ gain(r.etf_gain - ref.etf_gain) }}</dd></div>
      </dl>
      <dl>
        <div><dt>个股盈亏变化</dt><dd>{{ gain(r.stock_gain - ref.stock_gain) }}</dd></div>
        <div><dt>其中受阻仓位盈亏变化</dt><dd>{{ gain(n.locked_gain - refTrial.info.locked_gain) }}</dd></div>
        <div><dt>两边个人成本相同</dt><dd>0.00</dd></div>
        <div><dt>组合净盈亏差额（元）</dt><dd>{{ gain(r.net - ref.net) }}</dd></div>
      </dl>
    </div>
    <p>以标的和信号来源周匹配，逐笔盈亏含交易成本。少做一笔盈利交易会减少收益。换仓改变后续现金和席位，差额包含整段路径的变化。各项独立取整到分，合计可能有尾差。</p>
    <p v-if="n.stock_open">原个股规则及候选队列固定，共用现金会改变个股成交。期末 {{ n.stock_open }} 笔个股未卖，其中 {{ n.stock_locked }} 笔因权益口径或退出条件受阻，按收盘估值计入 {{ gain(n.locked_gain) }} 元。这部分可能长期占用额度，影响混合账户对比。</p>
  </section>
  <section class="pub-panel solo">
    <h2>如果每次只换一笔，{{ solo.both }} / {{ solo.count }} 次同时改善</h2>
    <p><b>固定对照实验 · 21 万 ETF 加 9 万个股 · 标准费用。</b>以只排序为基准，每次只在表中一日决定换仓，其余时间按只排序重算至期末。{{ solo.filled }} 次买到候选，{{ solo.better }} 次多赚，{{ solo.lower }} 次回撤更小。盈亏差额中位数 {{ gain(solo.median) }} 元。</p>
    <table aria-label="逐次换仓影响">
      <thead><tr><th>决策收盘日</th><th>多赚或少赚<br>元</th><th>重算后<br>最大回撤</th><th>回撤金额<br>元</th></tr></thead>
      <tbody><tr v-for="x in solo.cases" :key="x.day"><th scope="row">{{ x.day }}</th><td :class="x.delta > 0 ? 'pub-profit' : 'pub-loss'">{{ gain(x.delta) }}</td>
        <td>{{ pct(x.dd) }}</td><td>{{ money(x.drop) }}</td></tr></tbody>
    </table>
    <p>每行从同一条只排序路径出发，后续日期相互重叠。各行不能相加，连续执行时触发日期也可能改变。上方选择账户或费用不会改变本表。</p>
  </section>
</template>

<style scoped>
.seat-cols { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:12px 34px }
.solo { background:#f6f9fc }
@media(max-width:760px) {
  .seat-cols { grid-template-columns:1fr }
  .solo th,.solo td { padding:8px 1px; font-size:clamp(10px,2.9vw,13px) }
  .solo { padding:12px }
}
@media(max-width:380px) {
  .solo tr { display:grid; grid-template-columns:1fr 1fr }
  .solo thead { display:none }
  .solo td, .solo th { font-size:13px }
  .solo td:nth-child(3) { text-align:left }
  .solo td:nth-child(3)::before { content:'回撤 ' }
  .solo th,.solo td:nth-child(2) { border:0; padding-bottom:0 }
}
</style>
