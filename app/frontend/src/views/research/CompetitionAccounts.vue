<script setup lang="ts">
import { computed, ref } from 'vue'
import { money, pct, signed } from './leaders'
import LeadersChart from './LeadersChart.vue'
import { amount, books, labels, oneSided, titles, tone, type Period, type Reference, type Tier } from './competition'

const props = defineProps<{ period: Period; tier: Tier }>()
const reference = ref<Reference>('R')
const z = computed(() => props.period.cases[props.tier])
const pair = computed(() => z.value.equal[reference.value])
const efficiency = (v: number | null) => v === null ? '—' : signed(v, 3)
</script>

<template>
  <section class="ls-card">
    <div class="ls-row">
      <h2>按同样的投入比较，C 表现如何？</h2>
      <label>对照账户
        <select v-model="reference" aria-label="对照账户">
          <option v-for="b in books.slice(1)" :key="b" :value="b">{{ b }} · {{ labels[b] }}</option>
        </select>
      </label>
    </div>
    <p>{{ titles[tier] }} · 未提款、未扣个人开支。每天分隔夜和日内两段，分别用双方较小投入折算盈亏，再各扣全部交易费。同额差只回答共同投入部分的表现，不同账户对不能直接相加。</p>
    <div class="cs-three">
      <div><small>实际净差 · C − {{ reference }}</small><strong :class="tone(pair.actual)">{{ amount(pair.actual) }} 元</strong></div>
      <div><small>同额净差</small><strong :class="tone(pair.matched)">{{ amount(pair.matched) }} 元</strong></div>
      <div><small>其余差额 · 实际减同额</small><strong>{{ amount(pair.unmatched) }} 元</strong></div>
    </div>
    <div class="ls-table">
      <table aria-label="同额拆分">
        <thead><tr><th>同额拆分／元</th><th>隔夜</th><th>日内</th><th>交易费用</th><th>同额净盈亏</th></tr></thead>
        <tbody>
          <tr><td>C</td><td>{{ amount(pair.scaled_overnight) }}</td><td>{{ amount(pair.scaled_intraday) }}</td><td>{{ money(pair.fees, 2) }}</td><td>{{ amount(pair.matched_net) }}</td></tr>
          <tr><td>{{ reference }}</td><td>{{ amount(pair.scaled_A_overnight) }}</td><td>{{ amount(pair.scaled_A_intraday) }}</td><td>{{ money(pair.A_fees, 2) }}</td><td>{{ amount(pair.matched_A_net) }}</td></tr>
        </tbody>
      </table>
    </div>
    <div class="ls-after" data-testid="bridge">
      <b>同额净差 {{ amount(pair.matched) }} 元 · 共同投入占投入较多一方的 {{ pct(pair.overlap) }}</b>
      <span>隔夜差 {{ amount(pair.scaled_overnight - pair.scaled_A_overnight) }} 元 ＋ 日内差 {{ amount(pair.scaled_intraday - pair.scaled_A_intraday) }} 元 ＋ 费用影响 {{ amount(pair.A_fees - pair.fees) }} 元</span>
      <small>费用影响取对照交易费减去 C 的交易费。按原精度合计后显示到分，四舍五入可能产生尾差。</small>
    </div>
    <p v-if="oneSided(tier)" class="cs-note">仅 C 的执行条件改变，差额包括交易摩擦或推迟买入的影响。</p>
    <LeadersChart v-if="tier === 'standard'" :active="z.daily.C" :reference="z.daily[reference]" left="C" :right="reference" :pair="'C − ' + reference" />
    <p v-else>本页仅标准费用情景提供逐日净资产曲线。可切回标准费用核对任意交易日。</p>
  </section>
  <section class="ls-card">
    <h2>资金占用与回撤 · 八本独立账</h2>
    <p>每账各 30 万元。每日取前收与开盘后两次投入的平均值，逐日相加得到元日。每万元日净赚等于净盈亏除以元日再乘一万，未投入时留空，不年化。</p>
    <div class="ls-table">
      <table aria-label="八本账户">
        <thead><tr><th>账户</th><th>净盈亏／元</th><th>每万元日／元</th><th>占用／万元日</th><th>平均仓位</th><th>最大回撤</th><th>回撤／元</th></tr></thead>
        <tbody>
          <tr v-for="b in books" :key="b" :class="{ 'cs-focus': b === 'C' || b === reference }">
            <td>{{ b }} · {{ labels[b] }}</td><td>{{ amount(z.stats[b].profit) }}</td>
            <td>{{ efficiency(z.efficiency[b].efficiency) }}</td><td>{{ money(z.efficiency[b].capital_days / 10000, 2) }}</td>
            <td>{{ pct(z.stats[b].mean_exposure) }}</td><td>{{ pct(z.stats[b].drawdown) }}</td><td>{{ money(z.stats[b].drop, 2) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p>回撤从净值高点算到之后低点。C 最大回撤 {{ pct(z.stats.C.drawdown) }}，R 为 {{ pct(z.stats.R.drawdown) }}。15% 仅为研究警戒线，个人可承受亏损还未核实。</p>
    <h3>成交、交易费用和权益税预留</h3>
    <div class="ls-table">
      <table aria-label="交易费用与权益税">
        <thead><tr><th>账户</th><th>交易费用／元</th><th>佣金</th><th>滑点</th><th>印花税</th><th>过户费</th><th>权益税</th><th>买成</th><th>卖成</th><th>受阻</th><th>重试</th><th>延迟越界</th><th>余仓</th></tr></thead>
        <tbody>
          <tr v-for="b in books" :key="b" :class="{ 'cs-focus': b === 'C' || b === reference }">
            <td>{{ b }}</td><td>{{ money(z.stats[b].costs, 2) }}</td><td>{{ money(z.stats[b].commission, 2) }}</td>
            <td>{{ money(z.stats[b].slippage, 2) }}</td><td>{{ money(z.stats[b].stamp, 2) }}</td><td>{{ money(z.stats[b].transfer, 2) }}</td>
            <td>{{ money(z.stats[b].tax, 2) }}</td><td>{{ z.stats[b].buys }}</td><td>{{ z.stats[b].sells }}</td>
            <td>{{ z.stats[b].blocked }}</td><td>{{ z.stats[b].retries }}</td><td>{{ z.stats[b].issues.late_beyond_window ?? 0 }}</td><td>{{ z.stats[b].open_lots }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p>交易费用含佣金、滑点、印花税和过户费。权益税预留单列，两者已在净值里扣除。余仓计入期末估值。越界按买入推迟到样本外的席数计，未重新分配。</p>
    <details>
      <summary>查看八账每月取 3 万元的独立压力测试</summary>
      <div class="ls-table">
        <table aria-label="八账提款">
          <thead><tr><th>账户</th><th>缺口中位数／元</th><th>足额窗口</th><th>足额且保本窗口</th></tr></thead>
          <tbody>
            <tr v-for="b in books" :key="b" :class="{ 'cs-focus': b === 'C' || b === reference }">
              <td>{{ b }}</td><td>{{ money(z.payouts[b].median_gap, 2) }}</td><td>{{ z.payouts[b].full }} / {{ z.windows.length }}</td>
              <td>{{ z.payouts[b].preserve }} / {{ z.windows.length }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p>每个滚动十二个月窗口空仓重算，可动用本金。足额且保本要求全年取足 36 万元后期末仍至少 30 万元。未扣个人开支，窗口相互重叠。</p>
    </details>
  </section>
</template>
