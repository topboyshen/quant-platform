<script setup lang="ts">
import { computed, ref } from 'vue'
import type { Profits } from './etfReport'
import { gain, money, pct } from './resultLibrary'

const props = defineProps<{ profits: Profits }>()
const filters = { all: '全部已平仓', big: '第 20 日仍涨 ≥ 10%', faded: '曾涨到 10% 后回落', other: '从未涨到 10%' }
const filter = ref<keyof typeof filters>('all')
const row = computed(() => filter.value === 'all' ? props.profits.all : props.profits.groups[filter.value])
const turn = computed(() => props.profits.turn)
const steps = computed(() => [
  ['转弱确认前及当日峰值', turn.value.peak], ['确认当天收盘估卖', turn.value.signal],
  ['次日开盘卖出', turn.value.next], ['原第 20 日收盘卖出', turn.value.final],
] as const)
</script>

<template>
  <div class="pub-split profits">
    <section class="pub-panel" aria-live="polite">
      <h2>曾经浮盈，最后留住多少？</h2>
      <div class="pub-options" role="group" aria-label="按收盘涨幅分组">
        <button v-for="(label, key) in filters" :key="key" :aria-pressed="filter === key" @click="filter = key">{{ label }}</button>
      </div>
      <template v-if="row.n">
        <p>固定 20 日的 {{ row.n }} 笔中，{{ row.positive }} 笔曾有扣费后的浮盈，其中 {{ row.reversed }} 笔最终亏损。</p>
        <strong class="pub-loss">回吐 {{ money(row.back) }} 元</strong>
        <template v-if="row.peak">
          <div class="kept" aria-hidden="true"><i :style="{ width: row.kept / row.peak * 100 + '%' }" /></div>
          <div class="pub-row"><b class="pub-profit">保留 {{ pct(row.kept / row.peak) }}</b><b class="pub-loss">回吐 {{ pct(row.back / row.peak) }}</b></div>
        </template>
        <dl>
          <div><dt>各笔最高正利润之和</dt><dd>{{ money(row.peak) }} 元</dd></div>
          <div><dt>最终保留的正利润</dt><dd>{{ money(row.kept) }} 元</dd></div>
          <div><dt>亏损交易合计</dt><dd>{{ money(row.loss) }} 元</dd></div>
          <div><dt>这组已平仓净盈亏</dt><dd>{{ gain(row.net) }} 元</dd></div>
        </dl>
      </template>
      <p v-else>该分组没有已平仓交易。</p>
      <p>峰值按第 2 日至第 20 日收盘扣完买卖费用估算。跌破成本的部分单列。各笔峰值在不同日期出现，不能当作可赚到的钱或账户回撤。</p>
      <p>分组看持有期内相对买入开盘价的含权益收盘涨幅。期末另有 {{ profits.open }} 笔 ETF 未售，合计 {{ gain(profits.marked) }} 元，不参加回吐统计。</p>
    </section>
    <section class="pub-panel">
      <h2>看到转弱再卖，还来得及吗？</h2>
      <p>全部 {{ profits.all.n }} 笔已平仓 ETF 中，从第 2 日起曾收盘估卖盈利且不低于 10 日线，后来连续两天收在 10 日线下，就记作转弱。最晚第 19 日确认，共 {{ turn.n }} 笔。转弱后也可能重新上涨。</p>
      <template v-if="turn.n">
        <strong :class="turn.difference < 0 ? 'pub-loss' : 'pub-profit'">提前卖{{ turn.difference < 0 ? '少赚' : '多赚' }} {{ money(Math.abs(turn.difference)) }} 元</strong>
        <p>只换这批的卖出日期，固定原买入数量和其他交易。{{ turn.better }} 笔改善，{{ turn.worse }} 笔变差，{{ turn.n - turn.better - turn.worse }} 笔不变。</p>
        <ol>
          <li v-for="([label,value], i) in steps" :key="label">
            <span>{{ i + 1 }}</span><span>{{ label }}</span><b>{{ gain(value) }} 元</b>
          </li>
        </ol>
        <p>每行均是同一批交易的合计盈亏。确认前已从各自峰值减少 {{ money(turn.peak - turn.signal) }} 元，计入可能跌穿本金的损失。隔夜到次日开盘又变化 {{ gain(turn.next - turn.signal) }} 元。</p>
      </template>
      <p v-else>没有满足转弱条件的交易，无法比较。</p>
      <p>这里仅扣交易成本。在“换个卖法会怎样”中，空出的席位和现金重新参与排队，并计入个人开支。</p>
    </section>
  </div>
</template>

<style scoped>
.profits { grid-template-columns:repeat(2,minmax(0,1fr)) }
.pub-options button { font-size:13px; padding:5px 9px }
.kept { display:flex; height:14px; overflow:hidden; border-radius:5px; background:#cb7747 }
.kept i { background:#08756b }
.pub-row { font-size:14px }
ol { display:grid; margin:2px 0; list-style:none; padding:0; gap:6px }
li { display:grid; grid-template-columns:24px 1fr auto; align-items:center; gap:9px; padding:10px 12px; background:#f3f7f9; font-size:14px; border-radius:7px }
li span:first-child { text-align:center; font-weight:600; border-radius:50%; background:#dfe9ee }
li:nth-child(3),li:nth-child(4) { background:#eaf6f3 }
@media(max-width:960px) { .profits { grid-template-columns:minmax(0,1fr) } }
@media(max-width:420px) {
  li { grid-template-columns:24px 1fr; gap:0 8px }
  li b { grid-column:2 }
}
</style>
