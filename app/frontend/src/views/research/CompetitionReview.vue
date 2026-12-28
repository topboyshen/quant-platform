<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { pct } from './leaders'
import { amount, books, changes, labels, reasons, type Allocation, type Book, type Period, type Report, type Tier } from './competition'

const props = defineProps<{ period: Period; tier: Tier; initial: string; groups: Report['groups'] }>()
const filters = {
  all: { name: '全部成组机会', test: () => true },
  original: { name: 'R 有同日竞争', test: (a: Allocation) => a.choices.R.contest },
  contest: { name: 'C 有同日竞争', test: (a: Allocation) => a.choices.C.contest },
  full: { name: 'R 开场已满', test: (a: Allocation) => a.choices.R.free === 0 },
  change: { name: 'C 与 R 获配不同', test: (a: Allocation) => changes(a, 'C', 'R') },
  priority: { name: 'C 与 F 获配不同', test: (a: Allocation) => changes(a, 'C', 'F') },
}
const filter = ref<keyof typeof filters>('all'), book = ref<Book>('C'), revealed = ref(false)
const rows = computed(() => props.period.cases[props.tier].attribution.map((a, i) => ({ a, e: props.period.events[i] })))
const available = computed(() => rows.value.filter(({ a }) => filters[filter.value].test(a)))
const chosen = ref(props.initial || available.value[0]?.a.event || '')
const index = computed(() => available.value.findIndex(({ a }) => a.event === chosen.value))
const event = computed(() => available.value[index.value]?.e)
const allocation = computed(() => available.value[index.value]?.a)
const decision = computed(() => allocation.value?.choices[book.value])
const batch = computed(() => rows.value.filter(r => r.e.entry === event.value?.entry)
  .sort((a, b) => a.a.choices[book.value].rank - b.a.choices[book.value].rank))
const records = computed(() => props.period.influence.filter(r => r.event === chosen.value))
const list = (keys: string[]) => keys.map(k => {
  const e = props.period.events.find(o => o.event === k)!
  return e.entry + ' ' + e.name
}).join('、') || '无'
const late = (b: Book) => Number(props.tier === 'lag_all' || (props.tier === 'delay' && b === 'C'))
const select = (i: number) => { chosen.value = available.value[i].a.event }
watch([chosen, filter, () => props.tier], () => { revealed.value = false })
watch(filter, () => { chosen.value = available.value[0]?.a.event || '' })
watch(() => props.tier, () => {
  if (index.value < 0) chosen.value = available.value[0]?.a.event || ''
})
</script>

<template>
  <section class="ls-card">
    <div class="ls-row">
      <label>筛选
        <select v-model="filter" aria-label="机会范围">
          <option v-for="(f, key) in filters" :key="key" :value="key">{{ f.name }}（{{ rows.filter(r => f.test(r.a)).length }}）</option>
        </select>
      </label>
      <label v-if="available.length">计划入场
        <select v-model="chosen" aria-label="研究机会">
          <option v-for="{ e } in available" :key="e.event" :value="e.event">{{ e.entry }} · {{ e.name }}</option>
        </select>
      </label>
      <div v-if="available.length" class="ls-switch browse">
        <button :disabled="index <= 0" @click="select(index - 1)">上一组</button>
        <span>{{ index + 1 }} / {{ available.length }}</span>
        <button :disabled="index >= available.length - 1" @click="select(index + 1)">下一组</button>
      </div>
    </div>
    <p v-if="!event" role="status">该范围没有机会。可切回全部成组机会。</p>
    <template v-else>
      <h2>{{ event.signal }} 收盘 · {{ event.name }} · {{ event.active ? '占比增长' : '占比未增长' }}</h2>
      <div class="cs-three">
        <div><small>前 20 日 → 近 20 日</small><strong>{{ pct(event.prior_share) }} → {{ pct(event.share) }}</strong></div>
        <div><small>占比之比 · 强度</small><strong>{{ event.strength.toFixed(4) }} 倍</strong></div>
        <div><small>原顺序 → 强度顺序</small><strong>第 {{ event.order }} → 第 {{ event.priority }}</strong></div>
      </div>
      <p>用确认日 t 的同一成分名单，比较 t−39 至 t−20 与 t−19 至 t 两段行业成交额占有效已分类总额的比例。只有严格上升才算增长。强度按比值保留十位小数排序，同值沿用原顺序。成交额体现活跃度，无法证明净流入。</p>
      <div class="ls-after">
        <b>共同池 {{ event.field.filter(x => x.common).length }} 个行业 · {{ event.qualifies ? '具备原资格' : '未满足原资格' }}</b>
        <span>固定三席&emsp;{{ event.names.map((name, i) => name + ' ' + event.codes[i]).join('、') }}</span>
        <small>名单在确认收盘时确定，之后的价格和成交不用于改选。</small>
      </div>
      <details>
        <summary>核对当天九个行业 · 确认为主线不等于当天刚启动</summary>
        <div class="ls-table">
          <table aria-label="九行业截面">
            <thead><tr><th>行业与 ETF</th><th>前 20 日</th><th>近 20 日</th><th>强度</th><th>增长</th><th>共同池</th><th>主线</th></tr></thead>
            <tbody>
              <tr v-for="s in event.field" :key="s.group" :class="{ 'cs-focus': s.group === event.group }">
                <td>{{ groups[s.group][1] }} · {{ s.etf }}</td><td>{{ pct(s.prior_share) }}</td><td>{{ pct(s.share) }}</td>
                <td>{{ s.strength?.toFixed(10) ?? '—' }}</td><td>{{ s.active === null ? '未知' : s.active ? '是' : '否' }}</td>
                <td>{{ s.common ? '是' : '否' }}</td><td>{{ s.leader === null ? '未知' : s.leader ? '是' : '否' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p>表中比例四舍五入，增长判定使用原值。未满足数据要求的行业不填零。</p>
        <p>收盘证据 {{ event.evidence }}</p>
      </details>
    </template>
  </section>

  <section v-if="event && allocation && decision" class="ls-card">
    <div class="ls-row">
      <h2>{{ event.entry }} 开盘前 · {{ book }} 的决定 · {{ reasons[decision.reason] }}</h2>
      <label>查看占位
        <select v-model="book" aria-label="占位账户">
          <option v-for="b in books" :key="b" :value="b">{{ b }} · {{ labels[b] }}</option>
        </select>
      </label>
    </div>
    <div class="cs-three">
      <div><small>批次开始前</small><strong>{{ decision.free }} 个空位</strong></div>
      <div><small>过筛且不与旧仓同行业</small><strong>{{ decision.contenders }} 组</strong></div>
      <div><small>同日竞争</small><strong>{{ decision.contest ? '有竞争' : decision.free ? '空位足够' : '开场已满' }}</strong></div>
    </div>
    <div class="ls-after" data-testid="reservation">
      <b>之前占位 {{ decision.held.length }} 组 · {{ list(decision.held) }}</b>
      <span>同日已先获配 {{ decision.earlier.length }} 组 · {{ list(decision.earlier) }}</span>
      <span>轮到本组还剩 {{ decision.free - decision.earlier.length }} 个名额，{{ decision.same ? '已有同行业占位' : '没有同行业占位' }}。{{ decision.eligible ? '通过筛选。' : '筛选未通过。' }}</span>
    </div>
    <p class="cs-note">名额预留只看确认日 t 的信号和已有占位。同一开盘内先模拟卖出、再模拟买入。旧仓能否卖成可能改变买入预算，当日卖款仍不可用。这种先后顺序无法证明集合竞价中能实际成交。</p>
    <p>判定顺序为原资格、账户筛选、旧仓同行业、剩余名额。P 只能在 R 已分配且增长的组中选，不能看 R 当天的成交。{{ decision.admitted ? book + ' 计划在 ' + (event.dates[late(book)] ?? '样本结束后') + ' 尝试买入。延期也不改选。' : book + ' 不为本组安排买入。' }}</p>
    <div class="ls-table">
      <table aria-label="同日队列">
        <thead><tr><th>{{ book }} 的同批顺序</th><th>强度</th><th>原序</th><th>按强度排</th><th>轮到时空位</th><th>分配</th></tr></thead>
        <tbody>
          <tr v-for="{ e, a } in batch" :key="e.event" :class="{ 'cs-focus': e.event === event.event }">
            <td>{{ a.choices[book].rank }} · {{ e.name }}</td><td>{{ e.strength.toFixed(4) }}</td><td>{{ e.order }}</td><td>{{ e.priority }}</td>
            <td>{{ a.choices[book].free - a.choices[book].earlier.length }}</td><td>{{ reasons[a.choices[book].reason] }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <h3>同一个机会，八本账如何处理？</h3>
    <div class="ls-table">
      <table aria-label="八账分配">
        <thead><tr><th>账户</th><th>分配</th><th>过筛</th><th>已有同业</th><th>开场空位</th><th>同日先获配</th><th>批次竞争</th></tr></thead>
        <tbody>
          <tr v-for="b in books" :key="b" :class="{ 'cs-focus': b === book }">
            <td>{{ b }} · {{ labels[b] }}</td><td>{{ reasons[allocation.choices[b].reason] }}</td>
            <td>{{ allocation.choices[b].eligible ? '是' : '否' }}</td><td>{{ allocation.choices[b].same ? '是' : '否' }}</td>
            <td>{{ allocation.choices[b].free }}</td><td>{{ allocation.choices[b].earlier.length }}</td><td>{{ allocation.choices[b].contest ? '有' : '无' }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="ls-switch"><button :aria-expanded="revealed" @click="revealed = !revealed">{{ revealed ? '收起结果' : '查看成交与结果' }}</button></div>
  </section>
  <section v-if="revealed && event && allocation" class="ls-card" data-testid="reveal">
    <h2>成交与后续影响 · 该组 C − R {{ amount(allocation.total) }} 元</h2>
    <p>十个交易间隔后，原三席等额涨幅 {{ pct(event.ten) }}，{{ event.eligible ? '仍亏且证据齐全，计划提前退出' : '不满足提前退出条件' }}。K 计划持有到期，V 统一提前退。提前退出的计划时点为 {{ event.dates[16 + Number(tier === 'lag_all')] ?? '样本未到' }}，原到期日 {{ event.dates[20] ?? '样本未到' }}。</p>
    <div class="ls-table">
      <table aria-label="逐组结果">
        <thead><tr><th>账户</th><th>分配与成交</th><th>计划买入</th><th>组净盈亏／元</th><th>提前可再用日</th><th>节省名额日</th></tr></thead>
        <tbody>
          <tr v-for="b in books" :key="b" :class="{ 'cs-focus': b === book }">
            <td>{{ b }}</td>
            <td>{{ !allocation.choices[b].admitted ? '未获配' : allocation.choices[b].buys ? '买成 ' + allocation.choices[b].buys + ' 席' : '获配未买成' }}</td>
            <td>{{ allocation.choices[b].admitted ? event.dates[late(b)] ?? '延迟越界' : '—' }}</td>
            <td>{{ amount(allocation[b]) }}</td><td>{{ allocation.choices[b].released ?? '—' }}</td><td>{{ allocation.choices[b].slot_days }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p>整组提前卖完后的下一个交易日才能再用名额。没有买成也不改选。净盈亏按模拟成交计算，含交易费与期末估值，未扣个人开支。每笔受阻原因须查本机成交与异常明细。</p>
    <template v-if="tier === 'standard' && records.length">
      <h3>只改变这一次，其他机会会怎样？</h3>
      <div v-for="x in records" :key="x.book" class="ls-after">
        <b>{{ x.book === 'C' ? 'C 反转本组增长标记' : 'R 跳过本组' }} · {{ x.before ? '获配' : '未获配' }} → {{ x.after ? '获配' : '未获配' }}</b>
        <span>本组 {{ amount(x.direct) }} 元 ＋ 其余机会 {{ amount(x.downstream) }} 元 ＝ {{ x.book }} 盈亏变化 {{ amount(x.difference) }} 元</span>
        <small>新 C − R {{ amount(x.versus) }} 元。{{ x.book === 'R' ? 'R 增加的盈亏从原差额中减去。' : '不改变本组的强度及排序。' }}每次重放单算，不能相加。</small>
      </div>
    </template>
    <p v-else>{{ tier === 'standard' ? '本组不在单次重放范围内。' : '单次改变只在标准情景重放。' }}</p>
  </section>
</template>

<style scoped>
.browse {align-items:center;gap:10px}
.browse span {color:var(--muted);font-size:14px}
.ls-switch [aria-expanded=false] {background:var(--brand);color:white}
</style>
