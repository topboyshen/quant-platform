<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, ApiError } from '../../api/client'
import { setAuthed } from '../../router'
import { briefCounts, briefSummary, verifyBrief, type Brief } from './nextSession'
import TradeCosts from './TradeCosts.vue'
import { base, pct } from './resultLibrary'

const route = useRoute(), router = useRouter()
const result = shallowRef<Brief>()
const checked = computed(() => result.value?.state === 'checked' ? result.value : undefined)
const counts = computed(() => checked.value && briefCounts(checked.value))
const busy = ref(false), error = ref('')
let signal: AbortController | undefined
let timeout: ReturnType<typeof setTimeout> | undefined
function reset() {
  signal?.abort()
  clearTimeout(timeout)
  result.value = undefined
}
async function load() {
  reset()
  const request = new AbortController()
  signal = request
  busy.value = true
  error.value = ''
  try {
    const value = verifyBrief(await api<Brief>('/research-library/session.json', {
      cache: 'no-store', redirect: 'error', signal: request.signal,
    }))
    if (request.signal.aborted) return
    result.value = value
    // Expire a tab left open at the exchange close, without running background jobs.
    const untilClose = value.for_day ? Date.parse(value.for_day + 'T15:00:00+08:00') - Date.parse(value.as_of) : Infinity
    timeout = setTimeout(() => {
      result.value = undefined
      error.value = '这次查询已过期。请刷新后再看，旧信号不作为今天的依据。'
    }, Math.min(300000, Math.max(1000, untilClose)))
  } catch (e) {
    if (request.signal.aborted) return
    if (e instanceof ApiError && e.status === 401) {
      setAuthed(false)
      await router.replace({ name: 'login', query: { redirect: route.fullPath } })
    } else error.value = '暂时无法核对最新记录。请先不按本站信号操作，稍后刷新。'
  } finally {
    if (!request.signal.aborted) busy.value = false
  }
}
function visible() {
  if (!document.hidden) void load()
  else reset()
}
onMounted(() => {
  void load()
  document.addEventListener('visibilitychange', visible)
})
onBeforeUnmount(() => {
  reset()
  document.removeEventListener('visibilitychange', visible)
})
</script>
<template>
  <main class="qp-publication next-session">
    <div class="pub-row">
      <h1>{{ result?.for_day || '下一交易日' }} 怎么做</h1>
      <button :disabled="busy" @click="load">{{ busy ? '正在核对…' : '刷新判断' }}</button>
    </div>
    <p v-if="busy" class="pub-state" role="status">正在核对交易日、收盘信号和已到期的结果…</p>
    <p v-else-if="error" class="pub-state" role="alert">{{ error }}</p>
    <template v-else-if="result">
      <template v-if="checked && counts">
        <section class="pub-banner">
          <div class="pub-row">
            <span>{{ checked.close_day }} 收盘后 · ETF 波段观察</span>
            <span class="check-tag">只读 · 不下单</span>
          </div>
          <h2 data-testid="next-decision">{{ briefSummary(checked) }}</h2>
          <p v-if="!counts.fresh && counts.repeats">这次没有新信号。下面 {{ counts.repeats }} 条此前已出现，不因重复提醒追买或加仓。</p>
          <p v-else-if="counts.fresh">本次新增 {{ counts.fresh }} 条，系统会继续模拟跟踪。新信号本身不能证明能赚钱。</p>
          <p v-else>这次没有通过当天筛选的信号，不需要为凑交易次数下单。</p>
          <p v-if="checked.gate === 'FAIL'">按这套信号，新增实盘投入 <b>0 元</b>。已有持仓按原计划单独管理。</p>
          <div class="pub-summary">
            <div>检查标的<strong>{{ checked.scanned }} 只</strong></div>
            <div>新信号<strong>{{ counts.fresh }} 条</strong></div>
            <div>重复提醒<strong>{{ counts.repeats }} 条</strong></div>
            <div>{{ checked.horizon }} 日结果 / 至少需要<strong>{{ checked.mature }} / {{ checked.required }}</strong></div>
          </div>
        </section>
        <section v-if="checked.watch.length" class="pub-panel watch-list">
          <h2>本次观察名单</h2>
          <div v-for="s in checked.watch" :key="[s.code,s.kind,s.source].join('/')" class="watch-row">
            <div><b>{{ s.name }}</b> <span>{{ s.code }}</span></div>
            <span>{{ s.kind === 'weekly_macd_golden_cross' ? '周线 MACD 金叉' : '趋势触发' }}</span>
            <span>{{ s.first === checked.close_day ? '本次首次出现' : '重复 · 首次 ' + s.first }}</span>
            <span>{{ s.due ? '预计 ' + s.due + ' 核对结果' : '结果日期待确认' }}</span>
          </div>
          <p>同一标的、同一种信号、同一个数据日只算一次。趋势提示无法保证下一笔盈利。核对日期只用来看结果。</p>
        </section>
        <div class="pub-split">
          <section class="pub-panel action-list">
            <h2>接下来怎么做</h2>
            <p><b>开盘前</b> 看日期和上方判断。没有新增，就不用为这套信号盯盘。</p>
            <p><b>有新信号时</b> 先看模拟。系统会自动记录，用下一交易日的开盘数据核对模拟成交，扣除模拟佣金和滑点。无需手抄或补填。</p>
            <p><b>{{ checked.for_day }} 17:50 后</b> 回来刷新，查看收盘检查。收盘后这份名单失效。若新数据不完整，等正常更新。</p>
            <div class="pub-links">
              <a :href="base + 'guide.pdf'" target="_blank" rel="noopener">一页说明</a>
              <a :href="base + 'practice.xlsx'" download>选填个人开支和模拟记录</a>
              <router-link :to="{ path: '/signals', query: { run: checked.run_id } }">核对本次信号 →</router-link>
              <router-link to="/signals/outcomes">查看模拟成交 →</router-link>
            </div>
          </section>
          <section class="pub-panel">
            <h2>什么时候才值得再评估？</h2>
            <p>{{ checked.decisions }} 次提醒，合并重复提醒后剩 {{ checked.events }} 条。走完 {{ checked.horizon }} 个交易日并已核实结果的有 {{ checked.mature }} 次，至少需 {{ checked.required }} 次。短期涨跌不提前算。</p>
            <p v-if="checked.overdue" class="pub-loss">已有 {{ checked.overdue }} 个结果逾期，先核对数据。</p>
            <p v-if="checked.next_due && checked.next_due > checked.close_day">全部记录中，最近一笔预计 <b>{{ checked.next_due }}</b> 可以复核。</p>
            <p v-if="checked.mean_excess !== null && checked.median_excess !== null && checked.win_rate !== null">
              扣除模拟交易成本后，与基准的平均收益差为 {{ pct(checked.mean_excess) }}，中位差 {{ pct(checked.median_excess) }}。自身盈利的比例为 {{ pct(checked.win_rate) }}。
            </p>
            <p v-else>还不能判断扣除模拟交易成本后能否持续跑赢基准。</p>
            <p>按当前规则，与基准相比，扣费后收益差的平均数和中位数都要大于零，至少一半的模拟交易盈利，数据检查也要通过。</p>
            <p>达到条件后再核对个人实际开支和能承担的亏损。30 万元组合单独验证，不能用这些信号替它交易。</p>
          </section>
        </div>
      </template>
      <section v-else class="pub-panel">
        <h2>先等核对完成，暂不用旧信号开新仓</h2>
        <p v-if="result.state === 'calendar'">交易日历未覆盖，无法可靠确定下一个交易日。没有用工作日猜测。</p>
        <p v-else-if="result.state === 'waiting'">{{ result.close_day }} 收盘记录尚未完成。请在该交易日 17:50 后刷新查看。</p>
        <p v-else>{{ result.close_day }} 的收盘数据、风险检查或定时验收尚未全部通过。请等记录完整后再看。</p>
        <router-link to="/signals">查看信号运行记录 →</router-link>
      </section>
      <p class="pub-caption">上海时间 {{ result.as_of.slice(0, 19).replace('T',' ') }} 查询 · 仅评估系统的新信号，不掌握你的券商持仓和可交易余额。</p>
    </template>
    <TradeCosts v-show="checked" />
    <div class="pub-links">
      <router-link to="/research/results">十三阶段简明结论 →</router-link>
      <router-link to="/research/combined">30 万元组合测算 →</router-link>
    </div>
  </main>
</template>
<style scoped>
.pub-banner h2 { font-size:clamp(21px,2.6vw,32px) }
.pub-banner p { font-size:16px; color:white }
.check-tag { color:#b8f0de }
.watch-row { display:grid; align-items:center; grid-template-columns:1.1fr 1fr 1.25fr 1.4fr; gap:8px; padding:12px 0; border-block-start:1px solid var(--line) }
.watch-row b { font-size:17px }
.watch-row span { font-size:14px; color:var(--muted) }
.action-list p { font-size:15px }
.action-list b { color:var(--accent) }
@media(max-width:880px) { .watch-row { grid-template-columns:1fr 1fr } }
@media(max-width:590px) { .watch-row { grid-template-columns:1fr; gap:3px } .pub-banner p { font-size:14px } }
</style>
