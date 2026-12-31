<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '../../api/client'
import { setAuthed } from '../../router'
import DecisionAccount from './DecisionAccount.vue'
import DecisionMarket from './DecisionMarket.vue'
import DecisionNotes from './DecisionNotes.vue'
import LedgerFunds from './LedgerFunds.vue'
import { allocation, decisionTitle, eventState, marketContext, pairedLedger, riskLabel, showPlan, stockAction, stockBatch } from './decision'
import { kinds } from './nextSession'
import { catalog, gain, money, pct, periods, type Catalog } from './resultLibrary'
import { states } from './signalLedger'
import { qualityLabels, useBrief } from './useBrief'
import { useLedgerFeed } from './useLedgerFeed'
import './publication.css'

const { result, ready, signals, counts, busy, error, load } = useBrief(true)
const { result: ledger, valuation, busy: reading, error: accountError, warning, load: refreshAccount } = useLedgerFeed()
const router = useRouter(), route = useRoute()
const research = shallowRef<Catalog>()
const failed = ref(false)
const held = computed(() => ledger.value?.rows.filter(r => r.state === 'holding').map(r => r.code) ?? [])
const matched = computed(() => ready.value && !warning.value ? pairedLedger(ready.value, ledger.value) : undefined)
const context = computed(() => ready.value && marketContext(ready.value))
const leaders = computed(() => context.value?.prices?.sectors.filter(s => s.strong).map(s => s.name))
const budget = computed(() => ready.value && allocation(ready.value, matched.value))
const stocks = computed(() => ready.value && stockBatch(ready.value, matched.value))
const headline = computed(() => ready.value && decisionTitle(ready.value, valuation.value, matched.value))
let request: AbortController | undefined

async function history() {
  request?.abort()
  const controller = new AbortController()
  request = controller
  failed.value = false
  try {
    const data = await catalog(controller.signal)
    if (!controller.signal.aborted) research.value = data
  } catch (e) {
    if (controller.signal.aborted) return
    if (e instanceof ApiError && (e.status === 401 || e.status === 403)) {
      setAuthed(false)
      await router.replace({ name: 'login', query: { redirect: route.fullPath } })
    } else failed.value = true
  }
}
function refresh() {
  void load()
  void refreshAccount()
  if (failed.value) void history()
}
onMounted(history)
onBeforeUnmount(() => request?.abort())
</script>

<template>
  <main class="qp-publication center">
    <header class="pub-row">
      <div><h1>每日交易决策中心</h1><small>ETF 和个股共用 30 万元模拟账户 · 只读，不连接券商</small></div>
      <button type="button" :disabled="busy || reading" @click="refresh">刷新数据</button>
    </header>
    <section v-if="ready && counts" class="pub-banner today" aria-label="今日安排">
      <div class="pub-row"><b>{{ ready.for_day }} 交易日</b><span>依据 {{ ready.close_day }} 收盘 · {{ riskLabel(ready) }}</span></div>
      <h2>{{ headline }}</h2>
      <LedgerFunds v-if="matched" :ledger="matched" />
      <div class="pub-summary" :class="{ compact: matched?.rules.etf_limit }">
        <div>扫描 ETF<strong>{{ ready.scanned }} 只</strong></div>
        <div>ETF 新增<strong>{{ counts.fresh }} 条</strong></div>
        <div>ETF 重复<strong>{{ counts.repeats }} 条</strong></div>
        <div>个股候选<strong>{{ stocks?.state === 'ready' ? stocks.rows.length + ' 只' : stocks?.state === 'blocked' ? '已拦截' : '待核对' }}</strong></div>
      </div>
      <div class="digest">
        <span v-if="leaders">价格强势行业 · {{ leaders.join('、') || '暂无' }}</span>
        <span v-if="matched?.account.complete">
          持仓 {{ matched.counts.holding }} 笔<span v-if="!matched.rules.etf_limit"> · 可用 {{ money(matched.account.cash) }} 元</span>
        </span>
        <span v-else>当批账户待核对</span>
      </div>
      <p>{{ budget }}</p>
      <div class="pub-row">
        <span :class="{ caution: ready.quality === 'warning' }">{{ qualityLabels[ready.quality] }}</span>
        <router-link class="pub-action" :to="{ path: '/signals', query: { run: ready.run_id } }">查看本批次</router-link>
      </div>
    </section>
    <section v-else class="pub-panel" role="status">
      <h2 v-if="busy">正在读取收盘信号…</h2>
      <p v-else-if="error" role="alert">{{ error }}</p>
      <h2 v-else-if="result?.state === 'calendar'">交易日历不完整，无法确定下个交易日</h2>
      <h2 v-else-if="result?.state === 'waiting'">等待 {{ result.close_day }} 收盘任务，通常 15:30 开始</h2>
      <h2 v-else>收盘批次或数据来源待核对，已清除旧名单</h2>
      <LedgerFunds v-if="ledger && !warning" :ledger="ledger" />
      <router-link to="/signals">查看运行记录 →</router-link>
    </section>
    <section v-if="ready" class="pub-panel">
      <div class="pub-row">
        <h2>ETF 信号<template v-if="matched"> · {{ matched.rules.etf_max_positions ? '新单每笔 7 万元，最多 3 笔' : '每笔上限 10 万元' }}</template></h2>
        <router-link to="/research/next">试算 ETF 费用和保本涨幅 →</router-link>
      </div>
      <p v-if="matched?.rules.etf_max_positions && ready.close_day < matched.rules.reserve_from!">本批信号早于 {{ matched.rules.reserve_from }}，原始预算仍为每笔 10 万元。</p>
      <p v-if="!signals.length">本批次没有放行的 ETF 信号。</p>
      <div v-for="s in signals" :key="[s.code, s.kind, s.source].join('/')" class="signal">
        <span><b>{{ s.name }}</b> {{ s.code }}</span>
        <span>{{ kinds[s.kind] || s.kind }}</span>
        <b class="first">{{ s.first === ready.close_day ? '新增' : '重复 · ' + s.first }}</b>
        <span>{{ eventState(ready, s, matched) }}</span>
      </div>
      <p>拦截 {{ ready.blocked_count }} 只 ETF。重复提醒不加仓。</p>
      <div class="pub-row">
        <h2>个股候选 · 每笔上限 3 万元</h2>
        <span v-if="matched?.account.stock_used != null && !matched.rules.etf_limit">个股占用 {{ money(matched.account.stock_used) }} / 90,000 元</span>
      </div>
      <p v-if="stocks?.state !== 'ready'" class="pub-status" role="status">{{ stocks?.message || '当日个股账本待核对，暂不展示个股分配。' }}</p>
      <p v-else>{{ stocks.message }}</p>
      <div v-for="row in stocks?.rows" :key="row.event_id" class="signal" data-testid="stock-candidate">
        <span><b>{{ row.name }}</b> {{ row.code }}</span>
        <span>{{ context?.prices?.sectors.find(s => s.code === row.sector)?.name || row.sector }} · 行业首名</span>
        <b class="first">{{ row.planned === 0 ? '未分预算' : states[row.state] }}</b>
        <span>{{ stockAction(row, showPlan(ready, matched)) }}</span>
      </div>
      <p>按行业近 60 日涨幅分配，同股不加仓。个股需等日线确认成交。</p>
      <details>
        <summary>如何分配资金？</summary>
        <p v-if="ledger?.rules.reserve_from">从 {{ ledger.rules.reserve_from }} 收盘信号起，先为个股留足 9 万元，ETF 最多占用 21 万元。含费买入成本和暂留资金占额度，浮动盈亏不改变额度。两类共用现金、合计盈亏。</p>
        <p v-if="ledger?.rules.etf_max_positions">ETF 持仓和已暂留资金的订单各占一笔，满 3 笔即停止新增。预分配仅为开盘前的计划。旧订单按原预算核算，同一信号不追加。</p>
        <p>强势行业各取第 1 名。现金和剩余额度都要够 3 万元，额度按持仓成本和暂留资金计算。每个决策只尝试一次，收盘卖出款不能用于当天开盘。</p>
        <p>计划 {{ ready.for_day }} 开盘买入，第 20 个交易日收盘退出。信号查询于 {{ ready.as_of.slice(0,19).replace('T',' ') }}，名单在 {{ ready.for_day }} 15:00 失效。</p>
      </details>
    </section>
    <DecisionNotes v-if="research" :data="research" :ids="[1, 6, 7]" question="要不要择时、等待反弹或提前入场？" />

    <DecisionAccount v-if="ledger" :ledger="ledger" :marks="valuation" :warning="warning" />
    <p v-else class="pub-state" role="status">{{ accountError || '正在核对模拟账户与持仓…' }}</p>
    <DecisionNotes v-if="research" :data="research" :ids="[4, 5, 9, 10, 11, 12]" question="持有、回调与退出，历史上哪些做法有效？" />

    <DecisionMarket v-if="ready" :brief="ready" :held="matched?.account.complete ? held : undefined" :candidates="stocks?.rows" />
    <DecisionNotes v-if="research" :data="research" :ids="[2, 3, 8, 13]" question="怎么选行业和强股，要不要追新龙头？" />

    <section class="pub-panel">
      <div class="pub-row"><h2>历史研究 · 30 万元组合</h2><router-link to="/research/results">全部 13 个阶段 →</router-link></div>
      <template v-if="research">
        <p>{{ research.conclusion }}</p>
        <div class="periods">
          <div v-for="period in research.highlights" :key="period.band">
            <small>{{ periods[period.band] }} · {{ period.start }} 至 {{ period.end }}</small>
            <b>净盈亏 {{ gain(period.net) }} 元 · 最大回撤 {{ pct(period.dd) }}</b>
          </div>
        </div>
        <p>两段各以 30 万元起算，按历史组合扣除模拟交易费用、现金开支和时间折价。历史盈亏不计入当前模拟账户，各阶段差额不能相加。</p>
        <router-link to="/research/combined">比较成本情景和每月提取 3 万元的缺口 →</router-link>
      </template>
      <p v-else-if="failed" role="alert">历史研究未能核对，当前信号和账本仍可单独查看。<button type="button" @click="history">重新读取</button></p>
      <p v-else>正在核对研究目录…</p>
    </section>
  </main>
</template>

<style scoped>
.center { overflow-wrap:anywhere; grid-template-columns:minmax(0,1fr) }
.today { gap:13px; background:linear-gradient(115deg,#103344,#114e54); font-size:14px }
.today h2 { font-size:clamp(21px,3vw,30px) }
.today strong { font-size:clamp(20px,2.5vw,26px) }
.today .compact { gap:5px 10px }
.today .compact strong { display:inline; margin-left:6px; font-size:15px }
.digest { display:flex; flex-wrap:wrap; gap:5px 28px; color:#b6f3df }
.first { font-size:13px }
.today p { color:white; padding-top:10px; border-top:1px solid #518184; font-size:15px }
.today .caution { color:#ffe4a9 }
.signal,.periods { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:10px }
.signal { grid-template-columns:1fr 1.25fr 1fr 1fr; padding-top:8px; border-top:1px solid var(--line); font-size:14px }
.periods b { display:block }
@media(max-width:820px) { .signal { grid-template-columns:1fr 1fr } .periods { grid-template-columns:1fr } }
</style>
