<script setup lang="ts">
import { computed, ref } from 'vue'
import { amount, changes, oneSided, reasons, tone, type Allocation, type Period, type Tier } from './competition'

const props = defineProps<{ period: Period; tier: Tier }>()
defineEmits<{ inspect: [event: string] }>()
const ledger = computed(() => props.period.cases[props.tier])
const cap = computed(() => ledger.value.capacity)
const rows = computed(() => ledger.value.attribution.map((a, i) => ({ a, e: props.period.events[i] })))
const stages = [
  { k: 'skip', left: 'P', right: 'R', title: '筛选留现', text: '只保留 R 已获配且占比增长的组，仍受自身名额和预算约束。' },
  { k: 'refill', left: 'F', right: 'P', title: '重新分配', text: '放开 R 名单限制，按原顺序把空位分给其余符合条件的机会。' },
  { k: 'order', left: 'C', right: 'F', title: '同日排序', text: '保留增长筛选，把同批次强度更高的组排在前面。' },
] as const
const step = ref(0), all = ref(false)
const pair = computed(() => stages[step.value])
const diffs = computed(() => rows.value.filter(({ a }) =>
  all.value || changes(a, pair.value.left, pair.value.right) || a[pair.value.k] !== 0))
const dates = (test: (a: Allocation) => boolean) => {
  const days = new Set(rows.value.flatMap(({ a, e }) => test(a) ? [e.entry] : []))
  const months = new Set(Array.from(days, d => d.slice(0, 7))).size
  return days.size + ' 日 · ' + months + ' 个月' + (days.size < 10 || months < 4 ? ' · 稀疏' : '')
}
const counts = computed(() => (['R', 'C'] as const).map(b => {
  const test = (fn: (d: Allocation['choices']['C']) => boolean) => rows.value.filter(({ a }) => fn(a.choices[b]))
  return {
    b, pass: test(d => d.eligible).length, contest: dates(a => a.choices[b].contest),
    overlap: test(d => d.reason === 'overlap').length,
    full: new Set(test(d => d.free === 0).map(x => x.e.entry)).size,
    capacity: test(d => d.reason === 'capacity').length,
    admitted: test(d => d.admitted).length, filled: test(d => d.buys > 0).length,
  }
}))
const controls = computed(() => [
  ['D − R', '不筛增长，先改排序', cap.value.priority],
  ['C − D', '已按强度排，再筛增长', cap.value.filter],
  ['N − R', '原顺序，只取未增长', cap.value.inverse],
  ['C − K', '与持满到期比较', cap.value.hold],
  ['C − V', '与统一提前退出比较', cap.value.universal],
] as const)
</script>

<template>
  <section class="ls-card">
    <h2>机会同时出现，有多少次真要争名额？</h2>
    <p>每账最多三组，每组预算上限为净资产的六分之一，总预算上限为半仓。先判原资格和筛选，再排除已占位的同行业。当天至少有一个空位、剩余候选数又超过空位时才算竞争。若一开始已满，调整当天的顺序也没有用。</p>
    <div class="ls-grid ls-two">
      <div v-for="r in counts" :key="r.b">
        <small>{{ r.b }} · {{ r.b === 'R' ? '原顺序' : '筛增长后按强度' }} · 有竞争的入场日</small>
        <strong>{{ r.contest }}</strong>
        <span>另有 {{ r.full }} 个入场日开场已满</span>
        <small>过筛 {{ r.pass }} 组，同行业占位挡住 {{ r.overlap }} 组，名额满挡住 {{ r.capacity }} 组。</small>
        <b>获配 {{ r.admitted }} 组 · 买成 {{ r.filled }} 组 · 未买成 {{ r.admitted - r.filled }} 组</b>
      </div>
    </div>
    <p>覆盖 {{ period.onsets }} 次启动，{{ rows.length }} 次成组三席，{{ period.random.pool }} 次满足原资格，其中 {{ period.random.planned }} 次成交额占比增长。获配并至少买成一席才计买成。没有买成的预留名额仍占到原到期。</p>
    <div class="ls-after">
      <b>比较两账获配名单不同的日期</b>
      <span>C 与 R · {{ dates(a => changes(a, 'C', 'R')) }}</span>
      <span>C 与 F · {{ dates(a => changes(a, 'C', 'F')) }}</span>
      <span>D 与 R · {{ dates(a => changes(a, 'D', 'R')) }}</span>
      <small>少于 10 日或不足 4 个入场月即标为稀疏。名单变化还可能来自之前的占位变化，不能都归因于同日排序。</small>
    </div>
  </section>

  <section class="ls-card">
    <h2>实际净差 C − R {{ amount(cap.total) }} 元，分三步核对</h2>
    <p v-if="!oneSided(tier) && !cap.order && !cap.reordered" class="cs-note">筛选后调整同日顺序没有改变获配名单。排序贡献为零，不能证明按强度排序更好或更差。</p>
    <p v-if="oneSided(tier)" class="cs-note">此情景单独改变 C 的执行条件。所有涉及 C 的差额都含执行影响，C − F 不能单独解释为排序效果。</p>
    <p>未扣新增个人开支。点选一步，对照原计划入场日和两账分配结果。三步净差可以相加，连同资金预算对后续交易的影响一起计算。</p>
    <div class="steps">
      <button v-for="(s, i) in stages" :key="s.k" :aria-label="s.title" :aria-pressed="step === i" @click="step = i">
        <b>{{ i + 1 }} · {{ s.title }}&emsp;{{ s.left }} − {{ s.right }}</b>
        <strong :class="tone(cap[s.k])">{{ amount(cap[s.k]) }} 元</strong>
        <small>{{ s.text }}</small>
      </button>
    </div>
    <div class="ls-row">
      <h3>{{ pair.title }} · {{ pair.left }} − {{ pair.right }}</h3>
      <label class="show-all"><input v-model="all" type="checkbox"> 包括结果相同的组</label>
    </div>
    <p v-if="!diffs.length">这一步没有改变获配或逐组盈亏。</p>
    <div v-else class="ls-table">
      <table aria-label="分配差异">
        <thead><tr><th>计划入场 · 查看</th><th>{{ pair.right }} 分配</th><th>{{ pair.left }} 分配</th><th>{{ pair.right }} 盈亏</th><th>{{ pair.left }} 盈亏</th><th>净差／元</th></tr></thead>
        <tbody>
          <tr v-for="{ a, e } in diffs" :key="a.event">
            <td><button class="ls-jump" @click="$emit('inspect', a.event)">{{ e.entry }} · {{ e.name }}</button></td>
            <td v-for="b in [pair.right, pair.left] as const" :key="b">
              {{ reasons[a.choices[b].reason] }}{{ a.choices[b].admitted ? ' · 买成 ' + a.choices[b].buys + ' 席' : '' }}
            </td>
            <td>{{ amount(a[pair.right]) }}</td><td>{{ amount(a[pair.left]) }}</td>
            <td :class="tone(a[pair.k])">{{ amount(a[pair.k]) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <h3>换个角度，按获配名单拆同一笔净差</h3>
    <div class="cs-three">
      <div><small>只在 C 获配 · {{ cap.added }} 组</small><strong>{{ amount(cap.new_net) }} 元</strong><small>其中买成 {{ cap.filled }} 组</small></div>
      <div><small>只在 R 获配 · {{ cap.lost }} 组</small><strong>{{ amount(cap.displaced) }} 元</strong><small>取放弃组 R 盈亏的相反数</small></div>
      <div><small>两边都获配</small><strong>{{ amount(cap.common) }} 元</strong><small>保留资金和成交差异</small></div>
    </div>
    <p>这是另一种拆法，不与上面的三步重复相加。共同获配也可能因买成数量或预算不同而产生差额。</p>
    <div class="ls-table">
      <table aria-label="筛选顺序与简单对照">
        <thead><tr><th>另外五种比较</th><th>账户</th><th>实际净差／元</th></tr></thead>
        <tbody><tr v-for="[name, desc, v] in controls" :key="name"><td>{{ desc }}</td><td>{{ name }}</td><td>{{ amount(v) }}</td></tr></tbody>
      </table>
    </div>
    <p>先改排序再筛选时，D − R 与 C − D 也合计为 C − R。两种顺序的分项回答不同问题。</p>
  </section>
</template>

<style scoped>
.steps {display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:9px}
.steps button {display:grid;text-align:left;gap:6px;align-content:start;padding:14px}
.steps button[aria-pressed=true] {background:#eef9f6;border-color:var(--brand);box-shadow:inset 0 3px var(--brand)}
.steps button:hover {border-color:var(--brand)}
.show-all {display:flex;align-items:center;gap:6px;font-size:14px;color:var(--muted)}
.show-all input {accent-color:var(--brand)}
.ls-table {max-height:385px}
.ls-table th {position:sticky;top:0}
@media(max-width:740px) {
  .steps {grid-template-columns:1fr}
  .steps button {display:flex;align-items:center;flex-wrap:wrap;justify-content:space-between;padding:11px}
  .steps small {flex-basis:100%}
  .ls-row label.show-all {display:flex}
}
</style>
