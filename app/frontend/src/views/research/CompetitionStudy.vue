<script setup lang="ts">
import { computed, nextTick, onMounted, ref, shallowRef } from 'vue'
import { type Band } from './industry'
import { amount, openCompetition, tiers, titles, type Control, type Report, type Tier } from './competition'
import CompetitionCosts from './CompetitionCosts.vue'
import CompetitionSeats from './CompetitionSeats.vue'
import CompetitionReview from './CompetitionReview.vue'
import CompetitionAccounts from './CompetitionAccounts.vue'
import CompetitionControls from './CompetitionControls.vue'
import './leaders.css'

const props = defineProps<{ embedded?: File }>()
const pages = ['成本与持续性', '名额竞争', '逐次决策', '八账与同额', '随机与剔除'] as const
const report = shallowRef<Report>()
const busy = ref(false), error = ref(''), band = ref<Band>('recent')
const tier = ref<Tier>('standard'), page = ref(0), focus = ref(''), nav = ref<HTMLElement>()
const expense = ref(0), benchmark = ref<Control>('R')
const period = computed(() => report.value?.bands[band.value])
const verdict = computed(() => period.value?.verdict)
const stops = computed(() => {
  const v = verdict.value
  if (!v) return ''
  return [v.profit <= 0 && 'C 净盈亏', v.direction <= 0 && '实际净差', v.matched <= 0 && '同额净差'].filter(Boolean).join('、')
})
function changeBand(key: Band) {
  if (band.value !== key) focus.value = ''
  band.value = key
}
function inspect(key: string) {
  if (page.value === 4) tier.value = 'standard'
  page.value = 2
  focus.value = key
  void nextTick(() => {
    nav.value?.scrollIntoView?.({ block: 'start' })
    nav.value?.querySelector<HTMLButtonElement>('[aria-pressed=true]')?.focus({ preventScroll: true })
  })
}
async function read(file?: File) {
  if (!file || busy.value) return
  busy.value = true
  report.value = undefined
  error.value = ''
  try {
    const next = await openCompetition(file)
    band.value = 'recent'
    tier.value = 'standard'
    page.value = expense.value = 0
    benchmark.value = 'R'
    focus.value = ''
    report.value = next
  } catch {
    error.value = '文件核验失败。请使用第十三阶段原件，保留带完整摘要的文件名。'
  } finally {
    busy.value = false
  }
}
function choose(e: Event) {
  const input = e.target as HTMLInputElement
  void read(input.files?.[0])
  input.value = ''
}
onMounted(() => { void read(props.embedded) })
</script>

<template>
  <article class="leaders-study competition-study">
    <header class="ls-row">
      <div>
        <span class="ls-kicker">第十三阶段&emsp;/&emsp;A 股历史模拟</span>
        <h1>主线之间的资金竞争与机会选择</h1>
      </div>
      <label v-if="!embedded" class="ls-upload">本机读取报告
        <input type="file" accept=".gz" :disabled="busy" @change="choose">
      </label>
    </header>
    <p v-if="busy" role="status">正在本机核对摘要、行业证据、名额和八本账…</p>
    <p v-else-if="error" role="alert" class="ls-alert">{{ error }}</p>
    <section v-else-if="!report" class="ls-card">
      <h2>30 万元只能同时投三组，先选哪一组？</h2>
      <p>选择本机第十三阶段 <code>competition-&lt;64 位摘要&gt;.json.gz</code> 原件，无需解压。文件只在本页读取，刷新后需重新选择。内嵌数据的 HTML 可直接在浏览器打开。</p>
      <div class="cs-three">
        <div><small>01 · 看净收益</small><h3>扣掉现金和工时，还能持续领先吗？</h3></div>
        <div><small>02 · 查每次分配</small><h3>是筛选、补位，还是同日顺序在起作用？</h3></div>
        <div><small>03 · 找反证</small><h3>打乱选择或跳过一次机会，结论变吗？</h3></div>
      </div>
      <p>研究文件含私人资料，请核对单独留存的摘要，只打开可信来源的文件。</p>
    </section>

    <template v-if="report && period && verdict">
      <section class="ls-banner">
        <div class="ls-row">
          <div class="ls-switch" aria-label="历史区间">
            <button :aria-pressed="band === 'recent'" @click="changeBand('recent')">主样本</button>
            <button :aria-pressed="band === 'early'" @click="changeBand('early')">早期反证</button>
          </div>
          <span>{{ period.from }} 至 {{ period.through }} · {{ period.sessions }} 个交易日</span>
        </div>
        <template v-if="page !== 2">
          <h2>{{ verdict.stop ? (band === 'recent' ? '停止本版盈利候选' : '早期反证触发停止') : '证据不足，不晋级' }}{{ stops ? ' · ' + stops + '未超过零' : ' · 三项为正仍需独立验证' }}</h2>
          <span>主账 C 只选成交额占比增长的行业，同日优先增长倍数高的组。上期 R 按原顺序分配。两账各从 30 万元空仓起步，最多同时三组。</span>
          <div class="cs-three">
            <div><span>实际净差 · C − R</span><strong>{{ amount(verdict.direction) }} 元</strong></div>
            <div><span>同额净差 · C − R</span><strong>{{ amount(verdict.matched) }} 元</strong></div>
            <div><span>主账 C 净盈亏</span><strong>{{ amount(verdict.profit) }} 元</strong></div>
          </div>
          <div class="reading">
            <b>R 净盈亏 {{ amount(period.cases.standard.stats.R.profit) }} 元。</b>
            <template v-if="verdict.direction < 0 && verdict.matched > 0">按较小投入折算，C 领先。按整账实际投入，C 落后。</template>
            <template v-else-if="verdict.profit < 0 && verdict.direction > 0">C 比 R 少亏，但本金仍有损失。</template>
            <template v-if="!verdict.order && !period.cases.standard.capacity.reordered">同日排序没有改变获配，贡献为零，无法判断排序优劣。</template>
          </div>
          <p>固定判断用标准交易费用、零新增个人开支、无提款。三项任一非正即停止该期。
            {{ band === 'recent' ? (report.bands.early.verdict.stop ? '早期反证触发停止。' : '早期反证亦缺独立前瞻。') : '早期仅作反证，不能替代主样本。' }}
            两期均已反复研究，实际开支与成交偏差未核实。</p>
        </template>
        <h2 v-else>先看收盘证据和入场前的名额，再查看成交与盈亏</h2>
      </section>
      <div class="ls-row cs-nav">
        <nav ref="nav" class="ls-switch" aria-label="研究主题">
          <button v-for="(label, i) in pages" :key="label" :aria-pressed="page === i" @click="page = i">{{ label }}</button>
        </nav>
        <label v-if="page !== 4">执行情景
          <select v-model="tier" aria-label="执行情景">
            <option v-for="k in tiers" :key="k" :value="k">{{ titles[k] }}</option>
          </select>
        </label>
        <small v-else>固定标准费用 · 未扣个人开支</small>
      </div>
      <small class="scroll-help">表格可左右滑动，查看完整列。</small>
      <CompetitionCosts v-if="page === 0" v-model:expense="expense" v-model:benchmark="benchmark" :tier="tier" :band="band" :bands="report.bands" />
      <CompetitionSeats v-else-if="page === 1" :period="period" :tier="tier" @inspect="inspect" />
      <CompetitionReview v-else-if="page === 2" :key="band" :period="period" :tier="tier" :initial="focus" :groups="report.groups" />
      <CompetitionAccounts v-else-if="page === 3" :period="period" :tier="tier" />
      <CompetitionControls v-else :period="period" @inspect="inspect" />
      <section v-if="page !== 2" class="ls-card">
        <details>
          <summary>研究边界、样本和文件核对</summary>
          <p>本期行业启动 {{ period.onsets }} 次，成组三席 {{ period.events.length }} 次，原到期账 K 获配 {{ period.admitted }} 次。沿用上期入场预算、十日判断和退出规则，不挤走旧仓，不用当日卖款买入。</p>
          <p>名额只用确认日收盘时已知的信息和原有占位预留。同一开盘内先模拟卖出再模拟买入，旧仓能否卖成可能改变买入预算。当日卖款不可用，不能据此认定集合竞价能这样成交。</p>
          <p>两段区间各自重置。成交额只反映活跃程度，不能推断资金净流入。历史资料当时是否可见、实际成交偏差、个人开支和可承受亏损仍待核实。</p>
          <p>本页核验压缩包摘要、行业截面、入场证据和分配表，复核账目关系。文件名摘要不能证明来源，行情、成交及独立复算须结合本机档案查验。</p>
          <p>研究协议 {{ report.protocol }}</p>
          <p>上期报告 {{ report.source.patience_digest }}</p>
          <p>上期成交 {{ report.source.trades_digest }}</p>
          <p>九行业截面 {{ report.table_roots.field }}</p>
          <p>机会证据 {{ report.table_roots.offers }}</p>
          <p>逐次分配 {{ report.table_roots.decisions }}</p>
          <p>逐日同额 {{ report.table_roots.matched }}</p>
        </details>
      </section>
    </template>
    <footer>仅供本机历史研究 · 独立前瞻样本为 0 · 不改变准入或观察安排，不触发交易</footer>
  </article>
</template>

<style>
.competition-study {gap:15px}
.competition-study h1,.competition-study h2 {text-wrap:balance}
.competition-study .scroll-help {display:none}
.competition-study .reading {font-size:14px;line-height:1.8;color:#e3f1f1}
.competition-study .cs-three {display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}
.competition-study .ls-card .cs-three>div {background:var(--wash);padding:14px;border-radius:9px}
.competition-study .cs-three strong {font-size:clamp(18px,2vw,24px)}
.competition-study .cs-focus {background:#e8f5f1}
.competition-study .cs-focus td:first-child {box-shadow:inset 3px 0 var(--brand)}
.competition-study .ls-table {overscroll-behavior-inline:contain}
.competition-study details .ls-table {margin-top:12px}
.competition-study .ls-table th:first-child,.competition-study .ls-table td:first-child {max-width:230px;white-space:normal}
.competition-study .ls-jump {width:auto;font-size:14px;padding:6px 9px;color:var(--brand)}
.competition-study .cs-note {padding:10px 14px;border-left:3px solid #c8842d;background:#fcf6e9;color:#75400c}
.competition-study .cs-nav nav {scroll-margin-block-start:14px}
.competition-study select {max-width:min(100%,310px);text-overflow:ellipsis}
.competition-study button:disabled {cursor:default;opacity:.52}
@media(max-width:750px) {
  .competition-study .scroll-help {display:block;text-align:right}
  .competition-study .ls-table button.ls-jump {min-width:111px}
  .competition-study .cs-three {grid-template-columns:1fr;gap:7px}
  .competition-study .cs-three>div {display:flex;gap:4px;justify-content:space-between;flex-wrap:wrap;align-items:center}
  .competition-study .cs-three small:last-child {flex-basis:100%}
  .competition-study nav.ls-switch {display:grid;grid-template-columns:repeat(6,minmax(0,1fr));width:100%}
  .competition-study nav.ls-switch button {padding-inline:0;grid-column:span 2}
  .competition-study nav.ls-switch button:nth-child(n+4) {grid-column:span 3}
  .competition-study .ls-table th:first-child,.competition-study .ls-table td:first-child {min-width:92px}
}
@media(max-width:600px) {
  .competition-study .ls-row label,.competition-study select {width:100%;max-width:100%}
  .competition-study .ls-row .ls-upload {width:auto;display:block}
}
</style>
