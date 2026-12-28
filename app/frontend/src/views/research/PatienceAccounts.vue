<script setup lang="ts">
import { computed, ref } from 'vue'
import { money, pct, signed } from './leaders'
import LeadersChart from './LeadersChart.vue'
import { books, labels, tiers, titles, type Period, type Reference, type Tier } from './patience'

const props = defineProps<{ period: Period; expenses: boolean }>()
const reference = ref<Reference>('K'), tier = ref<Tier>('standard'), expense = ref(0)
const base = computed(() => props.period.cases.standard)
const pair = computed(() => base.value.equal[reference.value])
const scenario = computed(() => props.period.cases[tier.value])
const cost = computed(() => scenario.value.costs[expense.value])
const controls = computed(() => [
  { label: 'R − K · 腾位', x: base.value.equal.K },
  { label: 'W − K · 原名额', x: base.value.locked },
])
const range = (low: number, high: number) => signed(low, 2) + ' 至 ' + signed(high, 2)
const tone = (v: number) => v > 0 ? 'ls-positive' : v < 0 ? 'ls-negative' : ''
const charge = (monthly: number, upfront: number) => '每月 ' + money(monthly) + ' 元' + (upfront ? ' ＋ 期初 ' + money(upfront) + ' 元' : '')
const efficiency = (v: number | null) => v === null ? '—' : signed(v, 3)
</script>

<template>
  <template v-if="!expenses">
    <section class="ls-card">
      <div class="ls-row">
        <h2>同一笔资金，谁用得更好？</h2>
        <label>对照账户
          <select v-model="reference" aria-label="对照账户">
            <option v-for="b in books.slice(1)" :key="b" :value="b">{{ b }} · {{ labels[b] }}</option>
          </select>
        </label>
      </div>
      <LeadersChart :active="base.daily.R" :reference="base.daily[reference]" left="R" :right="reference" :pair="'R − ' + reference" />
      <div class="ls-grid">
        <div><small>实际净差 · R − {{ reference }}</small><strong :class="tone(pair.actual)">{{ signed(pair.actual, 2) }}</strong></div>
        <div><small>同额净差</small><strong :class="tone(pair.matched)">{{ signed(pair.matched, 2) }}</strong></div>
        <div><small>非同额部分</small><strong>{{ signed(pair.unmatched, 2) }}</strong></div>
        <div><small>共同投入占比较大一方</small><strong>{{ pct(pair.overlap) }}</strong></div>
      </div>
      <p>金额单位为元。每天隔夜与日内分别按双方较小投入折算盈亏，再各扣全部交易费。非同额部分等于实际净差减同额净差。</p>
      <div class="ls-table">
        <table aria-label="同额拆分">
          <thead><tr><th>同额拆分</th><th>隔夜</th><th>日内</th><th>交易费用</th><th>同额净盈亏</th></tr></thead>
          <tbody>
            <tr><td>R</td><td>{{ signed(pair.scaled_overnight, 2) }}</td><td>{{ signed(pair.scaled_intraday, 2) }}</td><td>{{ money(pair.fees, 2) }}</td><td>{{ signed(pair.matched_net, 2) }}</td></tr>
            <tr><td>{{ reference }}</td><td>{{ signed(pair.scaled_A_overnight, 2) }}</td><td>{{ signed(pair.scaled_A_intraday, 2) }}</td><td>{{ money(pair.A_fees, 2) }}</td><td>{{ signed(pair.matched_A_net, 2) }}</td></tr>
          </tbody>
        </table>
      </div>
      <div class="ls-after" data-testid="fee-bridge">
        <b>同额净差复算 · R − {{ reference }}</b>
        <span>隔夜差 {{ signed(pair.scaled_overnight - pair.scaled_A_overnight, 2) }} 元 ＋ 日内差 {{ signed(pair.scaled_intraday - pair.scaled_A_intraday, 2) }} 元 ＋ 费用影响 {{ signed(pair.A_fees - pair.fees, 2) }} 元</span>
        <small>费用影响取对照交易费减去 R 交易费，已计入同额净差。各项按原精度相加后再显示到分。</small>
      </div>
      <div class="ls-grid ls-two">
        <div v-for="row in controls" :key="row.label">
          <b>{{ row.label }} · 同额净差</b>
          <strong :class="tone(row.x.matched)">{{ signed(row.x.matched, 2) }} 元</strong>
          <small>实际 {{ signed(row.x.actual, 2) }} 元 · 共同投入 {{ pct(row.x.overlap) }} · 费用影响 {{ signed(row.x.A_fees - row.x.fees, 2) }} 元</small>
          <small v-for="x in row.x.intervals" :key="x.block">{{ x.block }} 月块 · {{ range(x.low, x.high) }} 元</small>
        </div>
      </div>
      <p>以上固定比较均对照持满 K。区间按完整月连续成块重抽 10,000 次，列 2.5% 与 97.5% 分位。全期实际金额包含期末未满月。</p>
    </section>
    <section class="ls-card">
      <h2>十本账户 · 收益与占用</h2>
      <p>每天取前收与开盘后投入的平均值，逐日相加得到元日。账户净盈亏除以元日再乘一万，得到每万元日赚到的元数。未投入的账户不计算效率，结果不年化。</p>
      <div class="ls-table">
        <table aria-label="十账户标准费用比较">
          <thead><tr><th>账户 · 标准费用</th><th>净盈亏／元</th><th>每万元日／元</th><th>占用／万元日</th><th>平均仓位</th><th>最大回撤</th><th>回撤／元</th></tr></thead>
          <tbody>
            <tr v-for="b in books" :key="b" :class="{ 'pt-focus': b === 'R' || b === reference }">
              <td>{{ b }} · {{ labels[b] }}</td><td>{{ signed(base.stats[b].profit, 2) }}</td>
              <td>{{ efficiency(base.efficiency[b].efficiency) }}</td><td>{{ money(base.efficiency[b].capital_days / 10000, 2) }}</td>
              <td>{{ pct(base.stats[b].mean_exposure) }}</td><td>{{ pct(base.stats[b].drawdown) }}</td><td>{{ money(base.stats[b].drop, 2) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p>R 相对 {{ reference }} 的占用差为 {{ signed((base.efficiency.R.capital_days - base.efficiency[reference].capital_days) / 10000, 2) }} 万元日。回撤按账户净值高点至随后低点计算，15% 仅为研究警戒线，个人最大亏损上限待定。</p>
      <h3>交易费用与权益税 · 元</h3>
      <div class="ls-table">
        <table aria-label="交易费用与权益税">
          <thead><tr><th>账户</th><th>交易费用</th><th>佣金</th><th>滑点</th><th>印花税</th><th>过户费</th><th>权益税</th><th>买成</th><th>卖成</th><th>受阻</th><th>重试</th><th>余仓</th></tr></thead>
          <tbody>
            <tr v-for="b in books" :key="b" :class="{ 'pt-focus': b === 'R' || b === reference }">
              <td>{{ b }}</td><td>{{ money(base.stats[b].costs, 2) }}</td>
              <td>{{ money(base.stats[b].commission, 2) }}</td><td>{{ money(base.stats[b].slippage, 2) }}</td><td>{{ money(base.stats[b].stamp, 2) }}</td>
              <td>{{ money(base.stats[b].transfer, 2) }}</td><td>{{ money(base.stats[b].tax, 2) }}</td>
              <td>{{ base.stats[b].buys }}</td><td>{{ base.stats[b].sells }}</td><td>{{ base.stats[b].blocked }}</td><td>{{ base.stats[b].retries }}</td><td>{{ base.stats[b].open_lots }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p>交易费用合计含佣金、滑点、印花税和过户费。权益税单列，账户净值已反映两者，不能重复扣除。余仓按期末估值计入。</p>
    </section>
  </template>

  <template v-else>
    <section class="ls-card">
      <h2>扣掉个人开支，还能领先持满吗？</h2>
      <div class="ls-row">
        <label>账本情景
          <select v-model="tier" aria-label="账本情景">
            <option v-for="k in tiers" :key="k" :value="k">{{ titles[k] }}</option>
          </select>
        </label>
        <label>个人开支
          <select v-model="expense" aria-label="个人开支">
            <option v-for="(c, i) in scenario.costs.slice(0, 8)" :key="i" :value="i">{{ charge(c.monthly, c.upfront) }}</option>
          </select>
        </label>
      </div>
      <div class="ls-grid">
        <div><small>R − K 扣开支终值后</small><strong :class="tone(cost.edge)">{{ signed(cost.edge, 2) }}</strong></div>
        <div><small>R 扣名义开支后</small><strong :class="tone(cost.profit)">{{ signed(cost.profit, 2) }}</strong></div>
        <div><small>名义开支 · {{ scenario.economics.months }} 个完整月</small><strong>{{ money(cost.nominal, 2) }}</strong></div>
        <div><small>按 K 计的开支终值</small><strong>{{ money(cost.future, 2) }}</strong></div>
      </div>
      <p>单位为元。个人开支为相对 K 新增的现金支出和时间折价，实际金额待定。名义金额按月累加并计入期初支出。比较净差时，每笔开支按 K 从支出时点到期末的净值变化折算。两种扣法分别回答绝对盈亏和相对收益，均只扣一次。</p>
      <div class="ls-after">
        <b>{{ scenario.economics.break_even > 0 ? '零期初支出时，相对 K 的月开支盈亏平衡点为 ' + money(scenario.economics.break_even, 2) + ' 元' : '即使零新增开支，R 也没有领先 K' }}</b>
        <span>滚动 12 个月扣开支后领先 {{ cost.wins }} / {{ scenario.windows.length }} 个窗口。</span>
        <small v-for="i in [0, 8, 16]" :key="i">{{ scenario.costs[expense + i].block }} 月块 · 扣开支后净差 95% 重抽区间 {{ range(scenario.costs[expense + i].low, scenario.costs[expense + i].high) }} 元</small>
      </div>
      <div class="ls-table">
        <table aria-label="执行压力">
          <thead><tr><th>执行压力 · 元</th><th>R 盈亏</th><th>R − K</th><th>同额 R − K</th><th>同额 W − K</th><th>扣开支后净差</th><th>R 回撤</th></tr></thead>
          <tbody>
            <tr v-for="k in tiers" :key="k" :class="{ 'pt-focus': tier === k }">
              <td>{{ titles[k] }}</td><td>{{ signed(period.cases[k].stats.R.profit, 2) }}</td><td>{{ signed(period.cases[k].capacity.total, 2) }}</td>
              <td>{{ signed(period.cases[k].equal.K.matched, 2) }}</td><td>{{ signed(period.cases[k].locked.matched, 2) }}</td>
              <td>{{ signed(period.cases[k].costs[expense].edge, 2) }}</td><td>{{ pct(period.cases[k].stats.R.drawdown) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p>重抽每档 10,000 次，仅使用完整月。四个月为主口径，二、六个月用于检验敏感性。仅 R 加价和仅 R 延迟时，其他账户保持标准执行。</p>
    </section>
    <section class="ls-card">
      <h2>30 万元本金，每月取 3 万元</h2>
      <p>{{ titles[tier] }}。每个 12 个月窗口从空仓重放，全年计划取 36 万元，可动用本金。个人开支只调整上方收益比较，不从提款账户重复支取。</p>
      <div class="ls-grid ls-two">
        <div v-for="b in (['R', 'K'] as const)" :key="b">
          <b>{{ b }} · {{ labels[b] }} · 缺口中位数</b>
          <strong>{{ money(scenario.payouts[b].median_gap, 2) }} 元</strong>
          <small>足额 {{ scenario.payouts[b].full }} / {{ scenario.windows.length }} 窗 · 足额且保本 {{ scenario.payouts[b].preserve }} 窗</small>
        </div>
      </div>
      <details>
        <summary>逐窗核对实取、缺口和期末净值</summary>
        <div class="ls-table">
          <table aria-label="提款明细">
            <thead><tr><th>窗口</th><th>R 实取</th><th>R 缺口</th><th>R 期末</th><th>K 实取</th><th>K 缺口</th><th>K 期末</th></tr></thead>
            <tbody>
              <tr v-for="w in scenario.windows" :key="w.start">
                <td>{{ w.start }} 至 {{ w.through }}</td>
                <td>{{ money(w.R_paid, 2) }}</td><td>{{ money(w.R_gap, 2) }}</td><td>{{ money(w.R_nav, 2) }}</td>
                <td>{{ money(w.K_paid, 2) }}</td><td>{{ money(w.K_gap, 2) }}</td><td>{{ money(w.K_nav, 2) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </details>
      <p>足额且保本要求全年无提款缺口且期末净值至少 30 万元。各窗口彼此重叠，不能当作独立验证次数。</p>
    </section>
  </template>
</template>
