<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '../../api/client'
import { setAuthed } from '../../router'
import DecisionAccount from './DecisionAccount.vue'
import DecisionMarket from './DecisionMarket.vue'
import DecisionNotes from './DecisionNotes.vue'
import EtfSignals from './EtfSignals.vue'
import LedgerRules from './LedgerRules.vue'
import { wan } from './ledgerRules'
import LedgerFunds from './LedgerFunds.vue'
import TradeCosts from './TradeCosts.vue'
import { allocation, decisionTitle, marketContext, pairedLedger, riskLabel, showPlan, stockAction, stockBatch } from './decision'
import { catalog, gain, money, pct, periods, type Catalog } from './resultLibrary'
import { states } from './signalLedger'
import { qualityLabels, useBrief } from './useBrief'
import { useLedgerFeed } from './useLedgerFeed'
import './publication.css'

const { result, ready, signals, counts, busy, error, load } = useBrief(true)
const { result: ledger, summary, busy: reading, error: accountError, warning, load: refreshAccount } = useLedgerFeed()
const router = useRouter(), route = useRoute()
const research = shallowRef<Catalog>()
const failed = ref(false)
const held = computed(() => summary.value?.holdings.map(({ r }) => r.code) ?? [])
const matched = computed(() => ready.value && !warning.value ? pairedLedger(ready.value, ledger.value) : undefined)
const context = computed(() => ready.value && marketContext(ready.value))
const budget = computed(() => ready.value && allocation(ready.value, matched.value))
const stocks = computed(() => ready.value && stockBatch(ready.value, matched.value))
const headline = computed(() => ready.value && decisionTitle(ready.value, summary.value, matched.value))
let request: AbortController | undefined

async function history() {
  if (request || research.value) return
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
  } finally { request = undefined }
}
function toggleHistory(event: Event) {
  if ((event.currentTarget as HTMLDetailsElement).open && !failed.value) void history()
}
function refresh() {
  void load()
  void refreshAccount()
}
onBeforeUnmount(() => request?.abort())
</script>

<template>
  <main class="qp-publication center">
    <header>
      <div class="pub-row">
        <h1>每日交易决策中心</h1>
        <button type="button" :disabled="busy || reading" @click="refresh">刷新数据</button>
      </div>
      <small>ETF 和个股共用<template v-if="ledger"> {{ wan(ledger.rules.capital) }} </template>模拟账户 · 只读，不连接券商</small>
    </header>
    <section v-if="ready && counts" class="pub-banner today" aria-label="今日安排">
      <div class="pub-row"><b>{{ ready.for_day }} 交易日</b><span>依据 {{ ready.close_day }} 收盘 · {{ riskLabel(ready) }}</span></div>
      <h2>{{ headline }}</h2>
      <p>{{ budget }}</p>
      <LedgerFunds v-if="matched && summary" :summary="summary" />
      <span v-if="!matched?.account.complete" class="caution">当批账户待核对</span>
      <div class="pub-row">
        <span :class="{ caution: ready.quality === 'warning' }">{{ qualityLabels[ready.quality] }}</span>
        <router-link :to="{ path: '/signals', query: { run: ready.run_id } }">查看本批次 →</router-link>
      </div>
    </section>
    <section v-else class="pub-panel" role="status">
      <h2 v-if="busy">正在读取收盘信号…</h2>
      <p v-else-if="error" role="alert">{{ error }}</p>
      <h2 v-else-if="result?.state === 'calendar'">交易日历不完整，无法确定下个交易日</h2>
      <h2 v-else-if="result?.state === 'waiting'">等待 {{ result.close_day }} 收盘任务，通常 15:30 开始</h2>
      <h2 v-else>收盘批次或数据来源待核对，已清除旧名单</h2>
      <LedgerFunds v-if="summary && !warning" :summary="summary" />
      <router-link to="/signals">查看运行记录 →</router-link>
    </section>
    <DecisionAccount v-if="summary" :summary="summary" :warning="warning"
      :show-cash="!!warning || (!!ready && !matched)" />
    <p v-else class="pub-state" role="status">{{ accountError || '正在核对模拟账户与持仓…' }}</p>
    <router-link to="/research/combined">ETF 21 万与个股 9 万 · 查看历史净盈亏与最大回撤 →</router-link>

    <section v-if="ready && counts" class="pub-panel">
      <div class="pub-row">
        <h2>ETF 信号</h2>
        <router-link to="/research/next">轻量查看 ETF →</router-link>
      </div>
      <p>扫描 {{ ready.scanned }} 只 · 新增 {{ counts.fresh }} 条 · 重复 {{ counts.repeats }} 条 · 拦截 {{ ready.blocked_count }} 只。重复提醒不加仓。</p>
      <EtfSignals :ready="ready" :signals="signals" :ledger="matched" center />
      <div class="pub-row">
        <h2>个股候选<template v-if="matched?.rules.stock"> · 每笔上限 {{ wan(matched.rules.stock.notional) }}</template></h2>
        <span v-if="matched?.account.stock_used != null && matched.rules.stock && !matched.rules.etf_limit">个股占用 {{ money(matched.account.stock_used) }} / {{ money(matched.rules.stock.limit) }} 元</span>
      </div>
      <p v-if="stocks?.state !== 'ready'" class="pub-status" role="status">{{ stocks?.message || '当日个股账本待核对，暂不展示个股分配。' }}</p>
      <p v-else>{{ stocks.message }}</p>
      <div v-for="row in stocks?.rows" :key="row.event_id" class="signal" data-testid="stock-candidate">
        <span><b>{{ row.name }}</b> {{ row.code }}</span>
        <span>{{ context?.prices?.sectors.find(s => s.code === row.sector)?.name || row.sector }} · 行业首名</span>
        <b class="first">{{ row.planned === 0 ? '未分预算' : states[row.state] }}</b>
        <span>{{ stockAction(row, showPlan(ready, matched)) }}</span>
      </div>
      <details>
        <summary>如何分配资金？</summary>
        <LedgerRules v-if="matched" :rules="matched.rules" />
        <p v-else>当批账户规则待核对，暂不展示资金分配规则。</p>
        <p>计划 {{ ready.for_day }} 开盘买入。信号查询于 {{ ready.as_of.slice(0,19).replace('T',' ') }}，名单在 {{ ready.for_day }} 15:00 失效。</p>
      </details>
    </section>
    <details class="trial">
      <summary>试算 ETF 单笔费用和保本涨幅</summary>
      <TradeCosts :rules="matched?.rules" :day="ready?.close_day" />
    </details>
    <DecisionMarket v-if="ready" :brief="ready" :held="matched?.account.complete ? held : undefined" :candidates="stocks?.rows" />

    <details class="history" @toggle="toggleHistory">
      <summary>历史研究 · 13 个阶段和 30 万元组合</summary>
      <section class="pub-panel">
        <div class="pub-links">
          <router-link to="/research/results">查看全部 13 个阶段 →</router-link>
          <router-link to="/research/combined?plan=legacy">旧版等额组合与每月提款缺口 →</router-link>
        </div>
        <template v-if="research">
          <p><b>旧版等额组合</b> · {{ research.conclusion }}</p>
          <div class="periods">
            <div v-for="period in research.highlights" :key="period.band">
              <small>{{ periods[period.band] }} · {{ period.start }} 至 {{ period.end }}</small>
              <b>净盈亏 {{ gain(period.net) }} 元 · 最大回撤 {{ pct(period.dd) }}</b>
            </div>
          </div>
          <p>以上旧版结果各以 30 万元起算，已扣模拟交易费用、现金开支和时间折价。历史盈亏不计入当前模拟账户，各阶段差额不能相加。</p>
          <DecisionNotes :data="research" :ids="[1, 6, 7]" question="要不要择时、等待反弹或提前入场？" />
          <DecisionNotes :data="research" :ids="[4, 5, 9, 10, 11, 12]" question="持有、回调与退出，历史上哪些做法有效？" />
          <DecisionNotes :data="research" :ids="[2, 3, 8, 13]" question="怎么选行业和强股，要不要追新龙头？" />
        </template>
        <p v-else-if="failed" role="alert">历史研究未能核对，当前信号和账本仍可单独查看。<button type="button" @click="history">重新读取</button></p>
        <p v-else>正在核对研究目录…</p>
      </section>
    </details>
  </main>
</template>

<style scoped>
.center { overflow-wrap:anywhere; grid-template-columns:minmax(0,1fr) }
.today { gap:10px; background:linear-gradient(115deg,#103344,#114e54); font-size:14px }
.today .pub-row { gap:3px 14px }
.today h2 { font-size:clamp(21px,3vw,30px) }
.today a { color:#b6f3df }
.first,.signal small { font-size:13px }
.signal small { display:block }
.today p { color:white; font-size:15px }
.today .caution { color:#ffe4a9 }
.center > details > summary { padding:11px 16px; background:#eef6f6; border-radius:9px }
.history .notes { margin-top:0 }
.signal,.periods { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:10px }
.signal { grid-template-columns:1fr 1.25fr 1fr 1fr; padding-top:8px; border-top:1px solid var(--line); font-size:14px }
.periods b { display:block }
@media(max-width:820px) { .signal { grid-template-columns:1fr 1fr } .periods { grid-template-columns:1fr } }
</style>
