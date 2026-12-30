<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, ApiError } from '../../api/client'
import { setAuthed } from '../../router'
import { briefCounts, briefSummary, kinds, verifyBrief, type Brief } from './nextSession'
import TradeCosts from './TradeCosts.vue'

const route = useRoute(), router = useRouter()
const result = shallowRef<Brief>()
const ready = computed(() => result.value?.state === 'ready' ? result.value : undefined)
const counts = computed(() => ready.value && briefCounts(ready.value))
const signals = computed(() => {
  if (!ready.value) return []
  const { close_day, watch } = ready.value
  return [...watch].sort((a, b) => Number(b.first === close_day) - Number(a.first === close_day))
})
const qualityLabels = {
  pending: '收盘信号已生成。17:50 单独检查数据质量。',
  ok: '收盘数据检查正常。',
  warning: '数据检查有异常。请查看本次运行记录，核对异常项。',
}
const busy = ref(false), error = ref('')
let signal: AbortController | undefined
let timeout: ReturnType<typeof setTimeout> | undefined
function reset() {
  signal?.abort()
  clearTimeout(timeout)
  result.value = undefined
}
function schedule(value: Brief, elapsed: number) {
  const wait = value.state === 'waiting' || value.state === 'unverified'
  const untilClose = value.for_day ? Date.parse(value.for_day + 'T15:00:00+08:00') - Date.parse(value.as_of) - elapsed : Infinity
  const lifetime = wait ? 60_000 : 300_000
  timeout = setTimeout(() => {
    result.value = undefined
    if (document.hidden) return
    if (wait || untilClose <= lifetime) void load()
    else error.value = '这次查询已过期。请刷新信号，查看最新记录。'
  }, Math.max(0, Math.min(lifetime, untilClose)))
}
async function load() {
  reset()
  const request = new AbortController()
  signal = request
  busy.value = true
  error.value = ''
  const started = performance.now()
  try {
    const value = verifyBrief(await api<Brief>('/research-library/session.json', {
      cache: 'no-store', redirect: 'error', signal: request.signal,
    }))
    if (request.signal.aborted) return
    result.value = value
    schedule(value, performance.now() - started)
  } catch (e) {
    if (request.signal.aborted) return
    if (e instanceof ApiError && e.status === 401) {
      setAuthed(false)
      await router.replace({ name: 'login', query: { redirect: route.fullPath } })
    } else error.value = '暂时无法读取最新收盘记录，请稍后刷新。'
  } finally {
    if (!request.signal.aborted) busy.value = false
  }
}
function visible() {
  if (!document.hidden) void load()
  else reset()
}
onMounted(() => {
  visible()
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
      <h1>{{ result?.for_day || '下一交易日' }} 信号</h1>
      <button :disabled="busy" @click="load">{{ busy ? '正在读取…' : '刷新信号' }}</button>
    </div>
    <p v-if="busy" class="pub-state" role="status">正在读取最新收盘信号…</p>
    <p v-else-if="error" class="pub-state" role="alert">{{ error }}</p>
    <template v-else-if="result">
      <template v-if="ready && counts">
        <section class="pub-banner">
          <div class="pub-row">
            <span>{{ ready.close_day }} 收盘后 · ETF 波段信号</span>
            <span class="check-tag">只读 · 不下单</span>
          </div>
          <h2 data-testid="next-decision">{{ briefSummary(counts) }}</h2>
          <div class="pub-summary">
            <div>扫描标的<strong>{{ ready.scanned }} 只</strong></div>
            <div>新信号<strong>{{ counts.fresh }} 条</strong></div>
            <div>重复提醒<strong>{{ counts.repeats }} 条</strong></div>
            <div>风控拦截<strong>{{ ready.blocked_count }} 只</strong></div>
          </div>
          <div class="pub-row">
            <p data-testid="data-quality" :class="{ warning: ready.quality === 'warning' }">{{ qualityLabels[ready.quality] }}</p>
            <router-link class="pub-action" data-testid="run-link" :to="{ path: '/signals', query: { run: ready.run_id } }">查看本次运行 →</router-link>
          </div>
        </section>
        <section v-if="signals.length" class="pub-panel watch-list">
          <h2>本次信号</h2>
          <div v-for="s in signals" :key="JSON.stringify([s.code, s.kind, s.source])" class="watch-row">
            <div><b>{{ s.name }}</b> <span>{{ s.code }}</span></div>
            <span>{{ kinds[s.kind] || s.kind }}</span>
            <span>信号数据日 {{ s.source }}</span>
            <span :class="{ fresh: s.first === ready.close_day }">{{ s.first === ready.close_day ? '本次新增' : '重复 · 首次 ' + s.first }}</span>
          </div>
          <p>相同代码、信号类型和数据日再次出现时，标为重复。一次提醒不代表实际成交。</p>
        </section>
        <section class="pub-panel action-list">
          <h2>接下来怎么看</h2>
          <p v-if="counts.fresh">新增信号排在前面。可在下方填写假设价格和个人开支，看看涨跌和费用对盈亏的影响。</p>
          <p v-else-if="counts.repeats">本次只有重复提醒。看首次出现的日期，就能分清这条信号从哪天开始。</p>
          <p v-else>本次没有新增或重复信号。风控拦截的标的可在本次运行中查看。</p>
          <p>这份名单在 {{ ready.for_day }} 15:00 收盘时失效。收盘任务通常在 15:30 开始，生成新信号后即可查看。</p>
          <div class="pub-links">
            <router-link to="/research/ledger">看信号账本、持仓盈亏和退出提醒 →</router-link>
            <router-link to="/signals/outcomes">查看模拟成交 →</router-link>
          </div>
        </section>
      </template>
      <section v-else class="pub-panel">
        <h2>{{ result.state === 'waiting' ? '等待本次收盘信号' : '暂时无法列出信号' }}</h2>
        <router-link to="/research/ledger">查看已有模拟持仓和退出提醒 →</router-link>
        <p v-if="result.state === 'calendar'">交易日历未覆盖，暂时无法确定下一个交易日。</p>
        <template v-else>
          <p v-if="result.state === 'waiting'">{{ result.close_day }} 的收盘任务通常在 15:30 开始，结果生成后即可查看。</p>
          <p v-else-if="result.state === 'unverified' && result.issue === 'signal_source'">
            请核对信号的来源日期、类型和数量。日线必须对应 {{ result.close_day }}，周线可以沿用上次的日期。
          </p>
          <p v-else>{{ result.close_day }} 的收盘数据或风控记录不完整，已清除旧名单。</p>
          <p>此页在前台时每分钟刷新一次，也可点击「刷新信号」。</p>
        </template>
        <router-link :to="{ path: '/signals', query: result.run_id ? { run: result.run_id } : {} }">查看信号运行记录 →</router-link>
      </section>
      <p class="pub-caption">查询时间 {{ result.as_of.slice(0, 19).replace('T',' ') }}（上海时间） · 未接入券商持仓和可用余额。</p>
    </template>
    <TradeCosts v-show="ready" />
    <div class="pub-links">
      <router-link to="/research/results">十三阶段简明结论 →</router-link>
      <router-link to="/research/combined">30 万元组合测算 →</router-link>
    </div>
  </main>
</template>
<style scoped>
.pub-banner h2 { font-size:clamp(21px,2.6vw,32px) }
.pub-banner p { font-size:15px; color:white }
.pub-banner .warning { color:#ffd396 }
.check-tag { color:#b8f0de }
.watch-row { display:grid; align-items:center; grid-template-columns:1.1fr 1fr 1.25fr 1.4fr; gap:8px; padding:12px 0; border-block-start:1px solid var(--line); overflow-wrap:anywhere }
.watch-row b { font-size:17px }
.watch-row span { font-size:14px; color:var(--muted) }
.watch-row .fresh { font-weight:600; color:var(--accent) }
.action-list p { font-size:15px }
@media(max-width:880px) { .watch-row { grid-template-columns:1fr 1fr } }
@media(max-width:590px) { .watch-row { grid-template-columns:1fr; gap:3px } .pub-banner p { font-size:14px } }
</style>
