<script setup lang="ts">
import { computed, onMounted, ref, shallowRef, watch } from 'vue'
import { tiers, type Band, type Tier } from './industry'
import { books, labels, money, openLeaders, pct, pp, reasons, signed, spans, titles, type Horizon, type Report } from './leaders'
import LeadersChart from './LeadersChart.vue'
import './leaders.css'

const props = defineProps<{embedded?:File}>()
const report = shallowRef<Report>()
const busy=ref(false), error=ref('')
const pages=['账户比较','收益集中度','逐次主线','开支与提款','研究边界']
const page=ref(0), band=ref<Band>('recent'), tier=ref<Tier>('standard')
const horizon=ref<Horizon>(20), scope=ref<'admitted'|'all'>('admitted')
const group=ref(''), focus=ref(''), expense=ref(0)
const period=computed(()=>report.value?.bands[band.value])
const base=computed(()=>period.value?.cases.standard)
const book=computed(()=>period.value?.cases[tier.value])
const gap=computed(()=>book.value?.impact.event_edge)
const costs=computed(()=>book.value?.costs.filter(c=>c.block===4)??[])
const selectedCost=computed(()=>costs.value[expense.value])
const contrasts=computed(()=>period.value?.contrasts.filter(c=>c.scope===scope.value))
const contrast=computed(()=>contrasts.value?.find(c=>c.horizon===horizon.value))
const filtered=computed(()=>period.value?.events.filter(e=>
  (!group.value || e.group===group.value) && (scope.value==='all' || e.admission==='admitted'))??[])
const event=computed(()=>filtered.value.find(e=>e.event===focus.value)??filtered.value[0])
const outcome=computed(()=>period.value?.outcomes.find(o=>o.event===event.value?.event && o.horizon===horizon.value))
const attributions=computed(()=>new Map(book.value?.attribution.filter(a=>a.dimension==='event').map(x=>[x.key,x])))
const net=computed(()=>attributions.value.get(event.value?.event))
const largest=computed(()=>Array.from(attributions.value.values()).sort((a,b)=>b.edge-a.edge).slice(0,2))
const dimensions=[['code','一只股票'],['group','一个行业'],['event','两次机会']]
function label(key:string) {
  const entry=period.value?.events.find(e=>e.event===key)
  const name=entry?report.value?.groups[entry.group][1]:report.value?.groups[key]?.[1]
  return entry?entry.signal+' · '+name:(name??key)
}
const tone=(v:number)=>v<0?'ls-negative':v>0?'ls-positive':''
function inspect(key:string) {
  group.value=''
  scope.value='admitted'
  focus.value=key
  page.value=2
}
watch(band,()=>{ group.value=''; focus.value='' })
async function read(file?:File) {
  if (busy.value || !file) return
  report.value=undefined
  busy.value=true
  error.value=''
  try {
    const result=await openLeaders(file)
    band.value='recent'
    tier.value='standard'
    horizon.value=20
    scope.value='admitted'
    group.value=focus.value=''
    page.value=expense.value=0
    report.value=result
  } catch {
    error.value='无法核对文件。请使用本机生成、文件名含完整摘要的个股研究原件。'
  } finally {
    busy.value=false
  }
}
function choose(e:globalThis.Event) {
  const input=e.target as HTMLInputElement
  void read(input.files?.[0])
  input.value=''
}
onMounted(()=>{ void read(props.embedded) })
</script>

<template>
  <article class="leaders-study">
    <header class="ls-row">
      <div>
        <span class="ls-kicker">第三阶段&emsp;/&emsp;A 股历史研究</span>
        <h1>主线内部，先行股能否持续领先？</h1>
      </div>
      <label v-if="!embedded" class="ls-upload">本机读取报告
        <input type="file" accept=".gz" :disabled="busy" @change="choose">
      </label>
    </header>
    <p v-if="busy" role="status">正在本机核对报告与账户流水…</p>
    <p v-else-if="error" role="alert" class="ls-alert">{{ error }}</p>
    <p v-else-if="!report" class="ls-card">选择 leaders-&lt;摘要&gt;.json.gz，查看同一主线中的个股、同行和行业 ETF。文件仅在当前页面读取，不上传、不写入观察记录。</p>
    <template v-if="report && period && base && book && gap && selectedCost && contrast">
      <section class="ls-banner">
        <div class="ls-row">
          <div class="ls-switch" role="group" aria-label="历史区间">
            <button v-for="b in (['recent','early'] as const)" :key="b" :aria-pressed="band===b" @click="band=b">{{ b==='recent'?'主账':'早期反证' }}</button>
          </div>
          <span>{{ period.from }} 至 {{ period.through }}&emsp;·&emsp;{{ period.sessions }} 个交易日</span>
        </div>
        <div class="ls-row">
          <strong>{{ period.verdict.stop?'停止本版盈利候选':'证据不足' }}{{ period.verdict.pause.length?' · 风险暂停':'' }}</strong>
          <span>历史复用&emsp;/&emsp;独立前瞻 0&emsp;/&emsp;不得晋级实盘</span>
        </div>
        <p>每次行业主线刚确认，用确认前已领先的三只股票，与同行业内权重和成交额相近的三只股票比较。各账户独立从 30 万元起步。</p>
      </section>
      <nav class="ls-switch" aria-label="研究内容">
        <button v-for="(tab,i) in pages" :key="tab" :aria-pressed="page===i" @click="page=i">{{ tab }}</button>
      </nav>
      <div v-if="page===0 || page===2 || page===3" class="ls-row">
        <label>账户情景
          <select v-model="tier" aria-label="账户情景"><option v-for="key in tiers" :key="key" :value="key">{{ titles[key] }}</option></select>
        </label>
        <small>连续账含交易成本及应收权益，未扣个人新增开支。</small>
      </div>
      <template v-if="page===0">
        <div class="ls-grid">
          <div><small>先行股 A 账面净收益</small><strong>{{ signed(book.stats.A.profit) }} 元</strong><small>含应收 {{ money(book.stats.A.receivable,2) }} 元</small></div>
          <div><small>多留的钱 · A − M</small><strong :class="tone(book.economics.spread)">{{ signed(book.economics.spread) }} 元</strong><small>对行业 ETF {{ signed(book.stats.A.profit-book.stats.F.profit) }} 元</small></div>
          <div><small>A 最大回撤</small><strong>{{ pct(book.stats.A.drawdown) }}</strong><small>峰谷相差 {{ money(book.stats.A.drop) }} 元</small></div>
          <div><small>拿掉最强两次后的差额</small><strong :class="tone(gap.remaining)">{{ signed(gap.remaining) }} 元</strong><small>机械扣除，未重新分配</small></div>
        </div>
        <section class="ls-card">
          <h2>同样的 {{ period.admitted }} 次机会 <small>共 {{ period.onsets }} 次新确认</small></h2>
          <div class="ls-table"><table>
            <thead><tr><th>账户</th><th>净收益 / 元</th><th>交易费与滑点</th><th>最大回撤</th><th>平均仓位</th><th>买入 / 未买入</th><th>卖出重试</th></tr></thead>
            <tbody><tr v-for="k in books" :key="k"><td>{{ k }} · {{ labels[k] }}</td>
              <td :class="tone(book.stats[k].profit)">{{ signed(book.stats[k].profit,2) }}</td><td>{{ money(book.stats[k].costs,2) }}</td>
              <td>{{ pct(book.stats[k].drawdown) }}</td><td>{{ pct(book.stats[k].mean_exposure) }}</td>
              <td>{{ book.stats[k].buys }} / {{ book.stats[k].blocked }}</td><td>{{ book.stats[k].retries }}</td>
            </tr></tbody>
          </table></div>
          <p>A 按 t−20 至 t−5 的同行相对收益排序，L 按最后五日，R 按全部二十日。M 与 A 一一配对。F 在相同机会买行业 ETF。</p>
        </section>
        <LeadersChart v-if="tier==='standard'" class="ls-card" :active="base.daily.A" :reference="base.daily.M" />
        <div class="ls-grid ls-two">
          <section class="ls-card">
            <h2>差额最大的两次机会</h2>
            <button v-for="item in largest" :key="item.key" class="ls-jump ls-row" @click="inspect(item.key)">
              <span>{{ label(item.key) }}</span><b>{{ signed(item.edge,2) }} 元&emsp;›</b>
            </button>
            <p>合计 {{ signed(gap.removed,2) }} 元，占所有正差额之和的 {{ pct(gap.positive_share) }}<template v-if="gap.total>0">，占正负抵消后净差额的 {{ pct(gap.removed/gap.total) }}</template>。</p>
          </section>
          <section class="ls-card">
            <h2>换成随机三只会怎样？ <small>仅标准费用</small></h2>
            <strong>{{ period.random.at_least }} / {{ period.random.paths }} 条路径不低于 A</strong>
            <p>同组均匀抽取，同一预算和交易约束。净收益中位数 {{ signed(period.random.median) }} 元，中央 95% 为 {{ signed(period.random.low) }} 至 {{ signed(period.random.high) }} 元。路径共用一段行情，不能当作未来胜率。</p>
          </section>
        </div>
        <section class="ls-card">
          <h2>单项改变后，差额还剩多少？</h2>
          <div class="ls-table"><table><thead><tr><th>固定情景</th><th>A − M / 元</th><th>四个月成块的 95% 区间 / 元</th><th>A 最大回撤</th><th>滚动领先</th></tr></thead>
            <tbody><tr v-for="k in tiers" :key="k"><td>{{ titles[k] }}</td><td :class="tone(period.cases[k].economics.spread)">{{ signed(period.cases[k].economics.spread,2) }}</td>
              <td>{{ signed(period.cases[k].costs[0].low) }} 至 {{ signed(period.cases[k].costs[0].high) }}</td><td>{{ pct(period.cases[k].stats.A.drawdown) }}</td>
              <td>{{ period.cases[k].rolling.wins }} / {{ period.cases[k].rolling.count }}</td></tr></tbody>
          </table></div>
          <p>区间由完整月份同步成对重抽 10,000 次得出。连续账保留末尾不足月，滚动账每次重新以空仓起算 12 个月。</p>
        </section>
      </template>
      <div v-if="page===1 || page===2" class="ls-row">
        <label>机会范围
          <select v-model="scope" aria-label="机会范围"><option value="admitted">已分配</option><option value="all">全部新确认</option></select>
        </label>
        <div class="ls-switch" role="group" aria-label="收益统计区间">
          <button v-for="h in spans" :key="h" :aria-pressed="horizon===h" @click="horizon=h">{{ h }} 日</button>
        </div>
      </div>
      <template v-if="page===1">
        <section class="ls-card">
          <h2>涨幅集中在多少只股票上？ <small>后 {{ horizon }} 个交易日</small></h2>
          <p>每只合格股票假设投入相同金额，按正收益之和计算占比。下图前三项是各组比例的中位数，后两项是均值。</p>
          <div v-for="[name,value] in [['最强一只',contrast.top1],['最强三只',contrast.top3],['最强一成',contrast.top10pct],['先行股三只',contrast.captured],['随机三只期望',contrast.expected_share]] as const" :key="name" class="ls-meter">
            <span>{{ name }}</span><div><i :style="{width:((value??0)*100)+'%'}"></i></div><b>{{ pct(value) }}</b>
          </div>
          <p>{{ contrast.positive_groups }} 组有正贡献，按正贡献集中度倒数计算的有效贡献数中位数为 {{ contrast.effective?.toFixed(1)??'—' }}。没有正收益时不计算占比。</p>
        </section>
        <div class="ls-grid ls-two">
          <section class="ls-card">
            <h2>先行股后来仍是赢家吗？</h2>
            <strong>命中 {{ contrast.hits==null?'—':Math.round(contrast.hits*contrast.available_hits) }} 席 <small>随机期望 {{ contrast.expected_hits==null?'—':(contrast.expected_hits*contrast.available_hits).toFixed(2) }} 席</small></strong>
            <p>{{ contrast.available_hits }} 组可核对先行股与事后涨幅前三的交集。形成期的先行股有 {{ contrast.retained==null?'—':Math.round(contrast.retained*contrast.matured) }} / {{ 3*contrast.matured }} 席在确认前最后五日仍排前三。</p>
          </section>
          <section class="ls-card">
            <h2>拿掉事后涨幅前三</h2>
            <strong>{{ pct(contrast.ew) }} → {{ pct(contrast.excluding_top3) }}</strong>
            <p>同行等权组平均收益的变化。共 {{ contrast.stocks }} 个股票观察点，其中 {{ contrast.stocks-contrast.matched }} 个缺起止报价，不能按零收益处理。</p>
          </section>
        </div>
        <section class="ls-card">
          <h2>同一批股票，观察多久？</h2>
          <div class="ls-table"><table>
            <thead><tr><th>开盘至开盘</th><th>A 领先 / 成对</th><th>A − M</th><th>同日先平均</th><th>全员有价时</th><th>A − 同行等权</th></tr></thead>
            <tbody><tr v-for="x in contrasts" :key="x.horizon"><td>{{ x.horizon }} 日</td><td>{{ x.wins }} / {{ x.pairs }}</td>
              <td>{{ pp(x.edge) }}</td><td>{{ pp(x.per_day) }}</td><td>{{ pp(x.complete_edge) }}</td><td>{{ pp(x.vs_ew) }}</td></tr></tbody>
          </table></div>
          <p>只看可形成名单的机会，以确认次日复权开盘为起点。A 与 M 都有完整端点才配对。这里没有交易成本或成交限制，账户结果另计。</p>
        </section>
      </template>
      <template v-if="page===2">
        <div class="ls-row">
          <label>行业
            <select v-model="group" aria-label="行业"><option value="">全部行业</option><option v-for="(v,k) in report.groups" :key="k" :value="k">{{ v[1] }}</option></select>
          </label>
          <label v-if="filtered.length">信号日
            <select :value="event.event" aria-label="信号日" @change="focus=($event.target as HTMLSelectElement).value">
              <option v-for="e in filtered" :key="e.event" :value="e.event">{{ label(e.event) }} · {{ reasons[e.admission] }}</option>
            </select>
          </label>
          <small>共 {{ filtered.length }} 次</small>
        </div>
        <section v-if="event && outcome" class="ls-card">
          <div class="ls-row">
            <h2>{{ label(event.event) }} <small>{{ reasons[event.admission] }}</small></h2>
            <b>{{ event.members }} 只成员中 {{ event.eligible }} 只合格</b>
          </div>
          <p>确认日收盘形成名单。标准计划于 {{ event.entry }} 尝试买入。以下名单不随成交结果或收益统计区间改变。</p>
          <div v-for="k in books.slice(0,4)" :key="k" class="ls-picks">
            <b>{{ k }} · {{ labels[k] }}</b>
            <span v-for="c in event.picks[k]" :key="c">{{ event.names[c] }} <small>{{ c }}</small></span>
          </div>
          <div class="ls-after">
            <h3>事后核对 · 后 {{ horizon }} 日</h3>
            <template v-if="outcome.end">
              <p>截至 {{ outcome.end }}，涨幅前三为 {{ outcome.winners?.join('、')||'—' }}。A 命中 {{ outcome.hits??'—' }} 席。前三占正贡献 {{ pct(outcome.top3) }}。</p>
              <p>开盘至开盘收益&emsp;A {{ pct(outcome.A) }}&emsp;M {{ pct(outcome.M) }}&emsp;同行等权 {{ pct(outcome.ew) }}</p>
            </template>
            <p v-else>观察终点越过区间边界。</p>
          </div>
          <p v-if="net"><b>{{ titles[tier] }} · 按原定退出日模拟</b>&emsp;A {{ signed(net.A,2) }} 元&emsp;M {{ signed(net.M,2) }} 元&emsp;差额 {{ signed(net.edge,2) }} 元</p>
          <p v-else>本次机会没有可归属的账户成交。</p>
        </section>
        <p v-else class="ls-card">当前范围没有该行业的机会。</p>
        <p>分配时共用三个名额，每次占用二十个交易日，同一行业不叠加。买入失败也不补选。切换收益统计区间只影响事后核对。</p>
      </template>
      <template v-if="page===3">
        <section class="ls-card">
          <div class="ls-row">
            <h2>每月额外投入多少钱？</h2>
            <label>开支假设
              <select v-model.number="expense" aria-label="开支假设"><option v-for="(c,i) in costs" :key="i" :value="i">{{ c.upfront?'期初 600 元 + ':'' }}每月 {{ c.monthly }} 元</option></select>
            </label>
          </div>
          <div class="ls-grid">
            <div><small>新增开支终值</small><strong>{{ money(selectedCost.future) }} 元</strong></div>
            <div><small>扣开支后 A − M</small><strong :class="tone(selectedCost.edge)">{{ signed(selectedCost.edge) }} 元</strong></div>
            <div><small>滚动领先</small><strong>{{ selectedCost.wins }} / {{ book.rolling.count }}</strong></div>
            <div><small>零期初时的月开支临界值</small><strong>{{ book.economics.break_even>0?money(book.economics.break_even,2)+' 元':'无正余量' }}</strong></div>
          </div>
          <p>按 M 后续净值计算开支的机会成本，完整月末共 {{ book.economics.months }} 次。四个月成块的 95% 区间为 {{ signed(selectedCost.low) }} 至 {{ signed(selectedCost.high) }} 元。现金和时间各半，个人实际成本待定。</p>
        </section>
        <section class="ls-card">
          <h2>每月提取 3 万元，能否连续一年？</h2>
          <strong>{{ book.payouts.A.full }} / {{ book.rolling.count }} 个窗口提足</strong>
          <p>提足且保住 30 万元本金的有 {{ book.payouts.A.preserve }} 个。全年缺口中位数 {{ money(book.payouts.A.median_gap,2) }} 元。允许动用本金，提款单独重跑，未额外扣除上方开支。重叠窗口不独立。</p>
          <div class="ls-table"><table><thead><tr><th>起始月</th><th>不提款 A − M</th><th>提款合计</th><th>全年缺口</th><th>提款后期末净资产</th></tr></thead>
            <tbody><tr v-for="w in book.windows" :key="w.start"><td>{{ w.start }}</td><td>{{ signed(w.spread,2) }}</td><td>{{ money(w.A_paid,2) }}</td><td>{{ money(w.A_gap,2) }}</td><td>{{ money(w.A_nav,2) }}</td></tr></tbody>
          </table></div>
        </section>
      </template>
      <template v-if="page===4">
        <section class="ls-card">
          <h2>如果少赚了最重要的几笔 <small>标准费用 · 元</small></h2>
          <div class="ls-table"><table><thead><tr><th>机械去除</th><th>贡献者</th><th>去掉的净差额</th><th>剩余净差额</th></tr></thead>
            <tbody><tr v-for="[k,name] in dimensions" :key="k"><td>{{ name }}</td><td>{{ base.impact[k+'_edge'].keys.map(label).join('、') }}</td>
              <td>{{ signed(base.impact[k+'_edge'].removed,2) }}</td><td>{{ signed(base.impact[k+'_edge'].remaining,2) }}</td></tr></tbody>
          </table></div>
          <p>两账按相同标的或机会相减后排序。直接扣除最大差额，没有改变后续可用本金。三行可能包含同一笔贡献，不能相加。</p>
        </section>
        <section class="ls-card">
          <h2>哪些证据仍然缺失？</h2>
          <p>历史行情可能修订。分类公布日和权重可用日已限制，但没有每日风险警示、真实排队和逐笔成交记录。只看 00 和 60 开头的主板股票。ETF 存续与行业代理也有偏差。</p>
          <p>股票按限价、整手、最低佣金、滑点、印花税及过户费模拟，未到账权益不能再投资或提款。个人实际时间成本、费率和亏损上限待定。</p>
          <p>任一情景 A 回撤超过 15% 或高于 M 会标记风险暂停。触发情景为 {{ period.verdict.pause.map(k=>titles[k]).join('、')||'无' }}。研究筛查线不代表账户止损授权。</p>
          <details><summary>查看本机协议和输入摘要</summary>
            <p>协议&emsp;{{ report.protocol }}</p><p>主线信号&emsp;{{ report.source.industry_root }}</p>
            <p>行业与个股&emsp;{{ report.source.stock_digest }}</p><p>交易&emsp;{{ report.source.execution_digest }}</p>
            <p>ETF&emsp;{{ report.source.etf_digest }}</p><p>本段信号&emsp;{{ period.signal_root }}</p>
          </details>
        </section>
      </template>
      <footer>仅供本机历史诊断&emsp;·&emsp;收益以人民币计&emsp;·&emsp;没有下单或数据上传功能</footer>
    </template>
  </article>
</template>
