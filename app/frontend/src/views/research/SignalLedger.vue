<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, ApiError } from '../../api/client'
import { setAuthed } from '../../router'
import LedgerLine from './LedgerLine.vue'
import LedgerReceipts from './LedgerReceipts.vue'
import { gain, money } from './resultLibrary'
import { readLedger, states, type Ledger } from './signalLedger'
import './publication.css'

const route = useRoute(), router = useRouter()
const result = shallowRef<Ledger>()
const busy = ref(false), error = ref('')
const account = computed(() => result.value?.account)
const rules = computed(() => result.value?.rules)
const openCosts = computed(() => {
  const held = result.value?.rows.filter(r => r.state === 'holding') ?? []
  return {
    nextExit: held.filter(r => r.source_reason === 'awaiting_exit' && r.expected_exit)
      .map(r => r.expected_exit!).sort()[0],
    fees: held.reduce((sum, r) => sum + r.buy!.fee, 0),
    slippage: held.reduce((sum, r) => sum + r.buy!.slippage, 0),
  }
})
const filter = ref<'all' | keyof typeof states>('all')
const search = ref(''), limit = ref(20)
watch([search, filter], () => { limit.value = 20 })
const first = computed(() => new Map(result.value?.rows.filter(r => r.state !== 'repeat').map(r => [r.event_id, r])))
const entries = computed(() => {
  const term = search.value.trim().toLowerCase()
  return result.value?.rows.filter(r =>
    (filter.value === 'all' || (filter.value === 'new' ? r.state !== 'repeat' : r.state === filter.value)) &&
    (!term || r.name.toLowerCase().includes(term) || r.event_id.toLowerCase().includes(term))
  ) ?? []
})
const cash = ref(''), time = ref('')
const extra = computed(() => [cash.value, time.value].every(s => /^\d{1,8}(\.\d{1,2})?$/.test(s))
  ? Number(cash.value) + Number(time.value) : null)
let request: AbortController | undefined
async function load() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  result.value = undefined
  cash.value = time.value = ''
  limit.value = 20
  request = new AbortController()
  try {
    const ledger = await api<Ledger>('/research-library/ledger.json', {
      signal: request.signal, cache: 'no-store', redirect: 'error',
    })
    if (!request.signal.aborted) result.value = readLedger(ledger)
  } catch (e) {
    if (request.signal.aborted) return
    if (e instanceof ApiError && e.status === 401) {
      setAuthed(false)
      await router.replace({ name: 'login', query: { redirect: route.fullPath } })
    } else error.value = '暂时无法读取或核对账本。请稍后刷新，仍可单独查看最新信号。'
  } finally {
    busy.value = false
  }
}
onMounted(() => {
  document.querySelector('.n-layout-scroll-container')?.scrollTo?.(0, 0)
  void load()
})
onBeforeUnmount(() => request?.abort())
</script>

<template>
  <main class="qp-publication ledger">
    <div class="pub-row">
      <h1>信号账本</h1>
      <div class="pub-links">
        <router-link to="/research/next">查看最新信号 →</router-link>
        <button type="button" :disabled="busy" @click="load">刷新账本</button>
      </div>
    </div>
    <p v-if="busy" class="pub-state" role="status">正在核对信号与模拟账户…</p>
    <p v-else-if="error" class="pub-state" role="alert">{{ error }}</p>
    <template v-else-if="result && account && rules">
      <section class="pub-banner" data-testid="simulation">
        <div class="pub-row">
          <h2>ETF 模拟账户 · 本金 {{ money(rules.capital) }} 元</h2>
          <span>{{ result.coverage.first_day || '暂无记录' }} {{ result.coverage.last_day ? '至 ' + result.coverage.last_day : '' }}</span>
        </div>
        <p v-if="result.rows.some(r => r.reference_basis === 'qfq')" class="pub-status">信号含前复权参考价，模拟结果不能当作真实成交。</p>
        <p v-if="!account.complete" role="status" class="pub-status">记录不完整，以下模拟金额均为暂计。请核对数据覆盖及待核对记录。</p>
        <p v-if="result.rows.length" class="activity">本期 {{ result.rows.length }} 条提醒，其中新增 {{ result.counts.new }} 个信号、重复 {{ result.counts.repeat }} 条。未成交 {{ result.counts.unfilled }} 笔，已结算 {{ result.counts.settled }} 笔。</p>
        <div class="pub-summary">
          <div>已结算净盈亏（元）
            <strong v-if="result.counts.settled" :class="account.net >= 0 ? 'pub-plus' : 'pub-minus'">{{ gain(account.net) }}</strong>
            <strong v-else>暂无结算</strong>
          </div>
          <div>可用现金（元）<strong>{{ money(account.cash) }}</strong></div>
          <div>持仓含费成本（元）<strong>{{ money(account.open_cost) }}</strong></div>
          <div>暂留资金（元）<strong>{{ money(account.reserved) }}</strong></div>
        </div>
        <div>
          <p v-if="result.counts.settled">已结算 {{ result.counts.settled }} 笔 · 毛盈亏 {{ gain(account.gross) }} 元，扣费用 {{ money(account.fees) }} 元、滑点 {{ money(account.slippage) }} 元。</p>
          <p v-else>尚无完整买卖可核算盈亏。<span v-if="openCosts.nextExit">最早计划于 {{ openCosts.nextExit }} 收盘退出，实际结算以成交记录为准。</span></p>
          <p v-if="result.counts.holding">持有 {{ result.counts.holding }} 笔，买入已付佣金 {{ money(openCosts.fees) }} 元，滑点 {{ money(openCosts.slippage) }} 元。两项都已计入持仓成本。</p>
          <p v-if="account.excess !== null && account.benchmark_net !== null">
            同期买入 {{ rules.benchmark_code }} 净盈亏 {{ gain(account.benchmark_net) }} 元，模拟信号相差 {{ gain(account.excess) }} 元。
          </p>
          <p v-else-if="result.counts.settled">仅 {{ account.matched }} / {{ result.counts.settled }} 笔有同期对照，暂不合计差额。</p>
          <p>可用现金 ＋ 持仓成本 ＋ 暂留资金 ＝ 本金 ＋ 已结算净盈亏。未计算浮动盈亏和个人开支。</p>
        </div>
      </section>

      <div class="pub-split">
        <section class="pub-panel">
          <h2>这笔账怎么算？</h2>
          <p>每单预算 {{ money(rules.notional) }} 元。相同代码、触发类型和数据日只记一次。买入后占用现金，收盘卖出款不能用于当天开盘。</p>
          <details>
            <summary>交易规则和数据覆盖</summary>
            <p>同次决策的多个触发只尝试一笔买入。按信号日期、代码、类型和数据日依次使用现金，不足时不缩单、不借款。</p>
            <p>按下一交易日开盘、T+{{ rules.horizon }} 收盘模拟，一手 {{ rules.lot_size }} 份。买卖各收佣金 {{ rules.commission_rate * 100 }}%，最低 {{ rules.min_commission }} 元。卖出印花税 {{ rules.stamp_duty_rate * 100 }}%。</p>
            <p>每边 {{ rules.slippage_rate * 100 }}% 的滑点已计入成交价。实收减实付得到净盈亏，不再扣滑点。按原值计算后显示到分，分项可能有尾差。</p>
            <p>对照 {{ rules.benchmark_code }} 使用相同预算、买卖日期和费用，波动风险可能不同。暂留资金用于成交情况尚待核对的记录。</p>
            <p>读取 {{ result.coverage.runs }} 次定时运行，{{ result.coverage.incomplete_runs }} 次不完整，{{ result.coverage.invalid_sources }} 条来源异常。查询时间 {{ result.as_of.slice(0, 19).replace('T',' ') }}（上海时间）。</p>
          </details>
          <details>
            <summary>扣除个人开支后还剩多少？{{ extra === null ? '（待填写）' : '' }}</summary>
            <p>仅试算本区间合计开支，不改变模拟账户。未填项待核算，无开支请填 0。刷新后清除。</p>
            <div class="pub-links costs">
              <label>现金开支（元）<input v-model.trim="cash" inputmode="decimal" autocomplete="off"></label>
              <label>时间折价（元）<input v-model.trim="time" inputmode="decimal" autocomplete="off"></label>
            </div>
            <p v-if="extra === null">待核算。请填写两项非负金额，整数最多 8 位，小数最多 2 位。</p>
            <p v-else-if="!result.counts.settled">暂无已结算盈亏可供试算。</p>
            <p v-else aria-live="polite">已结算净盈亏减 {{ money(extra) }} 元，剩余 <b>{{ gain(account.net - extra) }} 元</b>。</p>
          </details>
        </section>
        <LedgerReceipts :ledger="result" />
      </div>

      <section class="pub-panel records">
        <div class="pub-row">
          <h2>逐笔明细</h2>
          <input v-model="search" type="search" aria-label="筛选明细" placeholder="代码、名称或事件编号">
        </div>
        <div class="pub-options" role="group" aria-label="按信号或成交状态筛选">
          <button :aria-pressed="filter === 'all'" @click="filter = 'all'">全部 {{ result.rows.length }}</button>
          <button v-for="(label, key) in states" :key="key" :aria-pressed="filter === key" :data-filter="key"
            @click="filter = key">{{ label }} {{ result.counts[key] }}</button>
        </div>
        <p>每条信号首次出现时算新增，之后按成交状态分类。点开一笔查看信号来源、现金和费用。</p>
        <p v-if="!entries.length" role="status">{{ result.rows.length ? '没有符合筛选条件的记录。' : '暂无可列出的信号。' }}</p>
        <div v-else>
          <LedgerLine v-for="r in entries.slice(0, limit)" :key="r.run_id + ':' + r.event_id" :row="r" :origin="first.get(r.event_id)!" />
        </div>
        <button v-if="entries.length > limit" @click="limit += 20">继续查看（还剩 {{ entries.length - limit }} 条）</button>
      </section>
    </template>
  </main>
</template>

<style scoped>
.ledger { overflow-wrap:anywhere }
.pub-banner .activity { color:white; font-size:15px }
.pub-banner .pub-status { color:#704907; font-weight:550 }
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
