<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import LedgerAssets from './LedgerAssets.vue'
import LedgerFunds from './LedgerFunds.vue'
import LedgerLine from './LedgerLine.vue'
import LedgerReceipts from './LedgerReceipts.vue'
import LedgerValuation from './LedgerValuation.vue'
import { gain, money } from './resultLibrary'
import { states } from './signalLedger'
import { useLedgerFeed } from './useLedgerFeed'
import './publication.css'

const { result, valuation, offline, busy, error, warning, load } = useLedgerFeed()
const account = computed(() => result.value?.account)
const rules = computed(() => result.value?.rules)
const openCosts = computed(() => {
  const held = result.value?.rows.filter(r => r.state === 'holding') ?? []
  return {
    stocks: held.filter(r => r.asset === 'stock').length,
    nextExit: held.filter(r => r.source_reason === 'awaiting_exit' && r.expected_exit)
      .map(r => r.expected_exit!).sort()[0],
    fees: held.reduce((sum, r) => sum + r.buy!.fee, 0),
    slippage: held.reduce((sum, r) => sum + r.buy!.slippage, 0),
  }
})
const filter = ref<'all' | keyof typeof states>('all')
const asset = ref<'all' | 'stock' | 'etf'>('all')
const search = ref(''), limit = ref(20)
watch([search, filter, asset], () => { limit.value = 20 })
const first = computed(() => new Map(result.value?.rows.filter(r => r.state !== 'repeat').map(r => [r.event_id, r])))
const matching = computed(() => {
  const term = search.value.trim().toLowerCase()
  return result.value?.rows.filter(r =>
    (asset.value === 'all' || (r.asset ?? 'etf') === asset.value) &&
    (!term || r.name.toLowerCase().includes(term) || r.event_id.toLowerCase().includes(term))
  ) ?? []
})
const matchingCounts = computed(() => {
  const counts = { new: 0, repeat: 0, pending: 0, unfilled: 0, holding: 0, settled: 0, unknown: 0 }
  for (const row of matching.value) {
    counts[row.state]++
    if (row.state !== 'repeat') counts.new++
  }
  return counts
})
const entries = computed(() => filter.value === 'all' ? matching.value : matching.value.filter(r =>
  filter.value === 'new' ? r.state !== 'repeat' : r.state === filter.value
))
const cash = ref(''), time = ref('')
const extra = computed(() => [cash.value, time.value].every(s => /^\d{1,8}(\.\d{1,2})?$/.test(s))
  ? Number(cash.value) + Number(time.value) : null)
const records = ref<HTMLElement>()
async function trace(event: string) {
  search.value = event
  asset.value = 'all'
  filter.value = 'holding'
  await nextTick()
  const entry = records.value?.querySelector<HTMLDetailsElement>('details.entry')
  if (!entry) return
  entry.open = true
  entry.querySelector('summary')?.focus()
  entry.scrollIntoView?.({ block: 'start' })
}
onMounted(() => {
  document.querySelector('.n-layout-scroll-container')?.scrollTo?.(0, 0)
})
</script>

<template>
  <main class="qp-publication ledger">
    <header class="pub-row">
      <div><h1>模拟账户</h1><small>信号账本 · 只读，不连接券商</small></div>
      <button v-if="!offline" type="button" :disabled="busy" @click="load">刷新账本</button>
    </header>
    <p v-if="busy && !result" class="pub-state" role="status">正在核对信号与模拟账户…</p>
    <p v-else-if="error" class="pub-state" role="alert">
      {{ error }} <router-link v-if="!offline" to="/research/decision">查看每日决策 →</router-link>
    </p>
    <template v-else-if="result && account && rules">
      <LedgerFunds v-if="!warning" :ledger="result" />
      <LedgerValuation :ledger="result" :marks="valuation" :warning="warning" :busy="busy" :offline="offline" @trace="trace" />
      <section class="pub-panel settlement" data-testid="simulation">
        <div class="pub-row">
          <h2>资金与盈亏<span v-if="!valuation"> · 本金 {{ money(rules.capital) }} 元</span></h2>
          <small>{{ result.coverage.first_day || '暂无记录' }} {{ result.coverage.last_day ? '至 ' + result.coverage.last_day : '' }}</small>
        </div>
        <p v-if="result.rows.some(r => r.reference_basis === 'qfq')" class="pub-status">信号含前复权参考价，模拟结果不能当作真实成交。</p>
        <p v-if="!account.complete" role="status" class="pub-status">记录不完整，以下模拟金额均为暂计。请核对数据覆盖及待核对记录。</p>
        <p v-if="result.stock_feed" :class="{ 'pub-status': result.stock_feed.state !== 'ready' }">个股资料 · {{ result.stock_feed.day }} {{ result.stock_feed.message }}</p>
        <p v-if="result.rows.length" class="activity">本期 {{ result.rows.length }} 条提醒，其中新增 {{ result.counts.new }} 个信号、重复 {{ result.counts.repeat }} 条。未成交 {{ result.counts.unfilled }} 笔，已结算 {{ result.counts.settled }} 笔。</p>
        <div class="pub-summary">
          <div>已结算净盈亏（元）
            <strong v-if="result.counts.settled" :class="account.net >= 0 ? 'pub-profit' : 'pub-loss'">{{ gain(account.net) }}</strong>
            <strong v-else>暂无结算</strong>
          </div>
          <div>可用现金（元）<strong>{{ money(account.cash) }}</strong></div>
          <div>持仓含费成本（元）<strong>{{ money(account.open_cost) }}</strong></div>
          <div>暂留资金（元）<strong>{{ money(account.reserved) }}</strong></div>
        </div>
        <LedgerAssets :ledger="result" :marks="valuation" />
        <p v-if="!result.counts.settled && openCosts.nextExit">最早计划于 {{ openCosts.nextExit }} 收盘退出，实际结算以成交记录为准。</p>
        <details>
          <summary>交易费用与同期对照</summary>
          <p v-if="result.counts.settled">已结算 {{ result.counts.settled }} 笔 · 毛盈亏 {{ gain(account.gross) }} 元，扣费用 {{ money(account.fees) }} 元、滑点 {{ money(account.slippage) }} 元。</p>
          <p v-else>尚无完整买卖可核算盈亏。</p>
          <p v-if="result.counts.holding">持有 {{ result.counts.holding }} 笔，买入已付{{ openCosts.stocks ? '佣金和过户费合计' : '佣金' }} {{ money(openCosts.fees) }} 元，滑点 {{ money(openCosts.slippage) }} 元。两项都已计入持仓成本。</p>
          <p v-if="account.excess !== null && account.benchmark_net !== null">
            同期买入 {{ rules.benchmark_code }} 净盈亏 {{ gain(account.benchmark_net) }} 元，模拟信号相差 {{ gain(account.excess) }} 元。
          </p>
          <p v-else-if="result.counts.settled">仅 {{ account.matched }} / {{ result.counts.settled }} 笔有同期对照，暂不合计差额。<span v-if="rules.stock">仅 ETF 做逐笔对照。</span></p>
          <p>可用现金 ＋ 持仓成本 ＋ 暂留资金 ＝ 本金 ＋ 已结算净盈亏。此处按持仓成本记账，不含浮动盈亏和个人开支。</p>
        </details>
      </section>

      <section class="pub-panel tools" aria-label="核算工具">
        <details>
          <summary>交易规则和数据覆盖<span v-if="result.coverage.incomplete_runs || result.coverage.invalid_sources" class="pub-loss"> · {{ result.coverage.incomplete_runs }} 次不完整，{{ result.coverage.invalid_sources }} 条来源异常</span></summary>
          <p v-if="rules.reserve_from">从 {{ rules.reserve_from }} 收盘信号起，个股预留 9 万元，ETF 上限 21 万元。两类共用现金和盈亏。持仓含费成本和暂留资金占用额度，市值涨跌不改变额度。</p>
          <p>ETF 新单预算 {{ money(rules.notional) }} 元。<span v-if="rules.etf_max_positions">最多 {{ rules.etf_max_positions }} 笔，含已暂留资金的订单。此前的信号沿用每笔 10 万元预算。</span><span v-if="rules.stock">个股单笔上限 {{ money(rules.stock.notional) }} 元，合计最多 {{ money(rules.stock.limit) }} 元，同股不加仓。</span>收盘卖出款不能用于当天开盘。</p>
          <p v-if="rules.reserve_from"><span v-if="rules.etf_max_positions">满 3 笔时 ETF 可用额为零，未满时</span><span v-else>ETF 可用额</span>取剩余额度与扣除个股预留后现金的较小值。开盘前按完整预算预分配，开盘时按整手含费实付核对。原有超限持仓按原计划退出。</p>
          <p>同次决策只尝试一笔买入。按下一交易日开盘、持有第 {{ rules.horizon }} 个交易日收盘模拟。一手 {{ rules.lot_size }} 份或股。买卖各收佣金 {{ rules.commission_rate * 100 }}%，最低 {{ rules.min_commission }} 元。</p>
          <p>ETF 按代码、类型和数据日排队，现金不足时不缩单、不借款。卖出印花税 {{ rules.stamp_duty_rate * 100 }}%，每边滑点 {{ rules.slippage_rate * 100 }}%。按原值计算后显示到分。</p>
          <p v-if="rules.stock">个股取各强势行业首名。可用现金与个股剩余额度均须覆盖整笔预算。按原价金额计算，每边过户费 {{ rules.stock.transfer_rate * 100 }}%、滑点 {{ rules.stock.slippage_rate * 100 }}%，卖出收印花税 {{ rules.stock.stamp_duty_rate * 100 }}%。各项分别四舍五入到分。</p>
          <p>成交额已计入滑点，实收减实付得到净盈亏。ETF 对照 {{ rules.benchmark_code }} 使用相同预算、买卖日期和费用，波动风险可能不同。暂留资金用于成交情况尚待核对的记录。</p>
          <p>读取 {{ result.coverage.runs }} 次定时运行，{{ result.coverage.incomplete_runs }} 次不完整，{{ result.coverage.invalid_sources }} 条来源异常。查询时间 {{ result.as_of.slice(0, 19).replace('T',' ') }}（上海时间）。</p>
        </details>
        <details>
          <summary>扣除个人开支后还剩多少？{{ extra === null ? '（待填写）' : '' }}</summary>
          <p>仅试算本区间合计开支，不改变模拟账户。未填项待核算，无开支请填 0。重新加载网页后清除。</p>
          <div class="pub-links costs">
            <label>现金开支（元）<input v-model.trim="cash" inputmode="decimal" autocomplete="off"></label>
            <label>时间折价（元）<input v-model.trim="time" inputmode="decimal" autocomplete="off"></label>
          </div>
          <p v-if="extra === null">待核算。请填写两项非负金额，整数最多 8 位，小数最多 2 位。</p>
          <p v-else-if="!result.counts.settled">暂无已结算盈亏可供试算。</p>
          <p v-else aria-live="polite">已结算净盈亏减 {{ money(extra) }} 元，剩余 <b>{{ gain(account.net - extra) }} 元</b>。</p>
        </details>
        <details>
          <summary>本机交割单核对 · 不计入模拟账户</summary>
          <LedgerReceipts :ledger="result" />
        </details>
      </section>

      <section ref="records" class="pub-panel records">
        <div class="pub-row">
          <h2>逐笔明细</h2>
          <select v-if="rules.stock" v-model="asset" aria-label="按资产类别筛选">
            <option value="all">全部资产</option>
            <option value="etf">仅 ETF</option>
            <option value="stock">仅个股</option>
          </select>
          <input v-model="search" type="search" aria-label="筛选明细" placeholder="代码、名称或事件编号">
        </div>
        <div class="pub-options" role="group" aria-label="按信号或成交状态筛选">
          <button :aria-pressed="filter === 'all'" @click="filter = 'all'">全部 {{ matching.length }}</button>
          <button v-for="(label, key) in states" :key="key" :aria-pressed="filter === key" :data-filter="key"
            @click="filter = key">{{ label }} {{ matchingCounts[key] }}</button>
        </div>
        <p>每条信号首次出现时算新增，之后按成交状态分类。点开一笔查看信号来源、现金和费用。</p>
        <p v-if="!entries.length" role="status">{{ result.rows.length ? '没有符合筛选条件的记录。' : '暂无可列出的信号。' }}</p>
        <div v-else>
          <LedgerLine v-for="r in entries.slice(0, limit)" :key="r.run_id + ':' + r.event_id"
            :row="r" :origin="first.get(r.event_id)!" :rules="rules" :show-plan="account.complete && !warning" />
        </div>
        <button v-if="entries.length > limit" @click="limit += 20">继续查看（还剩 {{ entries.length - limit }} 条）</button>
      </section>
    </template>
  </main>
</template>

<style scoped>
.ledger { overflow-wrap:anywhere }
.settlement .activity,.settlement .pub-summary,.settlement .pub-summary strong { color:var(--ink) }
.settlement .pub-summary .pub-profit { color:var(--accent) }
.settlement .pub-summary .pub-loss { color:#a5492e }
.settlement .pub-status { color:#704907 }
.tools { gap:0; padding-block:5px }
.tools > details + details { border-top:1px solid var(--line) }
.tools > details > summary { padding-block:10px; width:100% }
.tools > details[open] { padding-bottom:12px }
input { padding:7px 10px; border:1px solid #bfd0d8; border-radius:7px; font-size:16px; color:var(--ink); max-width:100% }
.costs { margin-top:10px }
.costs label { display:grid; gap:4px; max-width:100% }
.costs input { width:150px }
@media(max-width:440px) {
  .pub-summary strong { font-size:16px }
  .costs { display:grid; grid-template-columns:1fr 1fr }
  .costs input { width:100% }
  .records .pub-row input { width:100% }
}
</style>
