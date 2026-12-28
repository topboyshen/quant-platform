<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { pct } from './leaders'
import { industryName } from './industry'
import { amount, tiers, tone, type Period } from './competition'

const props = defineProps<{ period: Period }>()
defineEmits<{ inspect: [event: string] }>()
const base = computed(() => props.period.cases.standard)
const q = computed(() => props.period.random)
const v = computed(() => props.period.verdict)
const mode = ref<'C' | 'R'>('C')
const events = computed(() => new Map(props.period.events.map(e => [e.event, e])))
const tests = computed(() => props.period.influence.filter(x => x.book === mode.value))
const index = ref(0)
const sample = computed(() => tests.value[index.value])
const effects = computed(() => {
  const x = sample.value
  if (!x) return []
  const max = Math.max(1, Math.abs(x.direct), Math.abs(x.downstream), Math.abs(x.difference))
  return [['本组直接', x.direct], ['其余机会', x.downstream], ['合计变化', x.difference]].map(([label, v]) => {
    const value = Number(v)
    return { label, value, style: { left: 50 + Math.min(0, 49 * value / max) + '%', width: Math.abs(value) * 49 / max + '%' } }
  })
})
watch([mode, () => props.period], () => { index.value = 0 })
const reversal = (n: number) => (n > 0) !== (v.value.direction > 0)
const lost = computed(() => props.period.omissions.filter(x => reversal(x.spread)).length)
const stressed = computed(() => tiers.filter(k => props.period.cases[k].capacity.total <= 0).length)
const name = (k: string) => events.value.get(k)?.entry + ' · ' + events.value.get(k)?.name
</script>

<template>
  <section class="ls-card">
    <h2>打乱行业选择，有多少次赶上或超过 C？</h2>
    <p>按计划入场年份分组。把增长标记和强度成对打乱，仍按 C 的规则、实际名额和现金约束从头重放。保留各年的增长数，检验盈利是否依赖当初的选择。</p>
    <div class="cs-three">
      <div><small>原 C 净盈亏</small><strong>{{ amount(q.target) }} 元</strong></div>
      <div><small>随机净盈亏中位数</small><strong>{{ amount(q.median) }} 元</strong></div>
      <div><small>随机结果至少达到 C</small><strong>{{ q.at_least }} / {{ q.paths }} 次</strong></div>
    </div>
    <div class="ls-after">
      <b>原 C {{ v.above_random ? '超过' : '未超过' }}随机中位数，差额 {{ amount(q.target - q.median) }} 元</b>
      <span>随机中间 95% 范围 {{ amount(q.low) }} 至 {{ amount(q.high) }} 元 · 持平 {{ q.equal }} 次</span>
      <small>共 {{ q.pool }} 次原资格机会，{{ q.planned }} 次增长。随机结果含 {{ q.unique }} 种不同分配标记，平均仓位中位数 {{ pct(q.median_exposure) }}。随机种子 {{ q.seed }}，重放次数不能当成独立历史样本。</small>
    </div>
    <h3>固定研究判断 · {{ v.stop ? '本期停止' : '证据不足' }}</h3>
    <div class="ls-grid">
      <div><small>简单对照 K 与 V</small><b>{{ v.above_simple ? '全部超过' : '未全部超过' }}</b></div>
      <div><small>标准 C 回撤 {{ pct(base.stats.C.drawdown) }}</small><b>{{ base.stats.C.drawdown > base.stats.R.drawdown ? '高于' : '未高于' }} R 的 {{ pct(base.stats.R.drawdown) }}，{{ base.stats.C.drawdown > .15 ? '超过' : '未超' }} 15% 研究线</b></div>
      <div><small>实际差未超过零</small><b>{{ stressed }} / {{ tiers.length }} 个执行情景</b></div>
      <div><small>同日竞争和获配变化</small><b>{{ v.sparse ? '存在稀疏证据' : '达到数量下限' }}</b></div>
    </div>
    <p>即使标准账 C 盈利且实际、同额差都为正，仍要核对两期结果、开支、重抽区间、执行压力和集中度。当前缺独立前瞻与实际费用核验，不能据此晋级。</p>
  </section>
  <section class="ls-card">
    <h2>剔除一个行业或一年，再从空仓开始</h2>
    <p>每次删除全部对应机会，重新分配剩余名额。{{ period.omissions.length }} 次重放中，{{ lost }} 次使 C − R 在正值与非正值之间转换。每次仅用于检查依赖，不按结果挑选行业。</p>
    <div class="ls-table">
      <table aria-label="剔除重放">
        <thead><tr><th>剔除</th><th>C − R／元</th><th>C − K</th><th>C − V</th><th>C 盈亏</th><th>R 盈亏</th><th>K 盈亏</th><th>V 盈亏</th></tr></thead>
        <tbody>
          <tr v-for="x in period.omissions" :key="x.by + x.value">
            <td>{{ x.by === 'exclude_year' ? x.value + ' 入场年' : industryName(x.value, period.from) }}{{ reversal(x.spread) ? ' · 转向' : '' }}</td>
            <td :class="tone(x.spread)">{{ amount(x.spread) }}</td><td>{{ amount(x.hold) }}</td><td>{{ amount(x.universal) }}</td>
            <td>{{ amount(x.C) }}</td><td>{{ amount(x.R) }}</td><td>{{ amount(x.K) }}</td><td>{{ amount(x.V) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
  <section class="ls-card">
    <div class="ls-row">
      <h2>只改一次决定，其他机会受到什么影响？</h2>
      <div class="ls-switch">
        <button :aria-pressed="mode === 'C'" @click="mode = 'C'">C 反转标记</button>
        <button :aria-pressed="mode === 'R'" @click="mode = 'R'">R 跳过一次</button>
      </div>
    </div>
    <p>{{ mode === 'C' ? '逐一反转原资格组的增长标记，保持原强度和次序，重算同日与之后分配。' : '逐一跳过 R 已获配的一组，重算同日与之后分配。R 的盈亏变化要从原 C − R 中减去。' }}同业和名额限制继续有效。直接指该组盈亏变化，间接指其余机会合计变化。</p>
    <div class="ls-after">
      <b>{{ tests.length }} 次重放，有 {{ tests.filter(x => x.before !== x.after).length }} 次改变本组获配，{{ tests.filter(x => reversal(x.versus)).length }} 次改变 C − R 的正负判断</b>
      <small>原 C − R {{ amount(v.direction) }} 元。各次共享同一段历史，变化不能相加。点选计划入场可回看原分配。</small>
    </div>
    <template v-if="sample">
      <div class="ls-row">
        <label>单次重放
          <select v-model="index" aria-label="单次重放">
            <option v-for="(x, i) in tests" :key="x.event" :value="i">{{ name(x.event) }}</option>
          </select>
        </label>
        <button class="ls-jump" @click="$emit('inspect', sample.event)">回看原分配</button>
      </div>
      <div class="example" data-testid="impact" aria-live="polite">
        <div v-for="x in effects" :key="x.label" class="effect">
          <span>{{ x.label }}</span><i><em :class="{ loss: x.value < 0 }" :style="x.style" /></i>
          <b>{{ amount(x.value) }}</b>
        </div>
        <p>中线为零，单位为元。{{ sample.direct * sample.downstream < 0 ? '本组与其余机会的盈亏变化方向相反。' : '' }}{{ mode }} 重放后净盈亏 {{ amount(sample.profit) }} 元，新 C − R 为 {{ amount(sample.versus) }} 元。</p>
      </div>
    </template>
    <div class="ls-table tests">
      <table aria-label="逐次重放">
        <thead><tr><th>计划入场</th><th>获配变化</th><th>直接／元</th><th>间接／元</th><th>{{ mode }} 总变化</th><th>重放后 C − R</th></tr></thead>
        <tbody>
          <tr v-for="x in tests" :key="mode + x.event" :class="{ 'cs-focus': x === sample }">
            <td><button class="ls-jump" @click="$emit('inspect', x.event)">{{ name(x.event) }}</button></td>
            <td>{{ x.before ? '有' : '无' }} → {{ x.after ? '有' : '无' }}</td>
            <td>{{ amount(x.direct) }}</td><td>{{ amount(x.downstream) }}</td><td>{{ amount(x.difference) }}</td>
            <td :class="tone(x.versus)">{{ amount(x.versus) }}{{ reversal(x.versus) ? ' · 转向' : '' }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<style scoped>
.example {display:grid;gap:9px}
.effect {display:grid;grid-template-columns:70px 1fr 105px;gap:9px;align-items:center;font-size:14px}
.effect b {text-align:right}
.effect i {height:16px;background:var(--wash);position:relative}
.effect i::before {content:'';position:absolute;left:50%;height:100%;border-left:1px solid #839caa}
.effect em {position:absolute;height:10px;top:3px;background:var(--brand)}
.effect em.loss {background:#b75d42}
@media(max-width:430px) {.effect {grid-template-columns:56px 1fr 89px;gap:4px;font-size:12px}}
.tests {max-height:450px}
.tests th {position:sticky;top:0}
</style>
