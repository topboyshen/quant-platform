<script setup lang="ts">
import { computed, onMounted, ref, shallowRef, watch } from 'vue'
import TrendChart from './TrendChart.vue'
import { books, labels, openTrend, statuses, tiers, titles, type Report, type Tier } from './trend'

const props = defineProps<{ embedded?: File }>()
const report = shallowRef<Report>()
const tier = ref<Tier>('standard')
const page = ref(0), cursor = ref(0), selected = ref(0), cost = ref(0)
const busy = ref(false), error = ref(''), sortLoss = ref(true)
const tabs = ['账户与信号','退出与恢复','择时归因','开支与提款','核验记录']
const data = computed(()=>report.value?.cases[tier.value])
const summary = computed(()=>data.value?.economics)
const account = computed(()=>data.value?.stats)
const day = computed(()=>data.value?.daily[cursor.value])
const signals = computed(()=>report.value?.signals.slice(-report.value.sessions-1) ?? [])
const signal = computed(()=>signals.value[cursor.value])
const active = computed(()=>data.value?.episodes[selected.value])
const ordered = computed(()=>{
  const all = (data.value?.episodes || []).map((r,i)=>({r,i}))
  return sortLoss.value ? all.sort((a,b)=>a.r.net-b.r.net) : all
})
const attr = computed(()=>data.value?.attribution)
const scenarios = computed(()=>summary.value?.cases.filter(s=>s.block===4) ?? [])
const scenario = computed(()=>scenarios.value[cost.value])
const gaps = computed(()=>signals.value.slice(0,-1).filter(s=>s.raw===null))
const changed = computed(()=>signals.value.slice(0,cursor.value+1).reverse().find(s=>s.change))
const issue = (v: string) => v.startsWith('missing:') ? v.slice(8)+' 缺行情' :
  ({benchmark:'缺宽基报价',membership:'名单未知',too_few:'合格不足八只'} as Record<string,string>)[v] ?? v
const category: Record<string,string> = { broad: '宽基', dividend: '红利', sector_theme: '行业主题' }
const yuan = (x?: number|null,digits=0) => x==null?'未知':x.toLocaleString('zh-CN',{minimumFractionDigits: digits,maximumFractionDigits: digits})
const delta = (x?: number|null) => (x!=null && x>0.5?'+':'')+yuan(x)
const pct = (x?: number|null) => x==null?'—':(100*x).toFixed(2)+'%'
const state = (x?: number|null) => x==null?'资料不足':x===1?'广泛走强':x===0?'广泛走弱':'局部分化'
const tone = (x: number) => x<0?'loss':x>0?'gain':''
function pick(day: string) {
  const i = data.value?.daily.findIndex(r=>r.day===day) ?? -1
  if (i>=0) { cursor.value=i; page.value=0 }
}
function resetEpisode() {
  selected.value = ordered.value[0]?.i ?? 0
}
watch(tier,resetEpisode)
async function read(file?: File) {
  if (!file || busy.value) return
  busy.value=true
  report.value=undefined
  error.value=''
  try {
    const result = await openTrend(file)
    report.value=result
    tier.value='standard'
    page.value=cost.value=0
    cursor.value=result.sessions-1
    resetEpisode()
  } catch {
    error.value='无法核对文件，请确认版本、摘要、日期、账户和账差。'
  } finally { busy.value=false }
}
function loadFile(e:Event) {
  const input=e.target as HTMLInputElement
  void read(input.files?.[0])
  input.value=''
}
onMounted(()=>read(props.embedded))
</script>

<template>
  <article class="trend">
    <header class="between">
      <div><div class="eyebrow">第一阶段 / 市场趋势研究</div><h1>A 股 ETF 的择时价值</h1></div>
      <div v-if="report" class="stamp">历史模拟 · 固定池 {{ Object.keys(report.scope.included).length }} 只<br>{{ report.from }} — {{ report.through }}</div>
      <label v-if="!embedded" class="import">打开本地文件<input type="file" accept=".gz" :disabled="busy" @change="loadFile"></label>
    </header>
    <section v-if="!report" class="panel">
      <p v-if="error" role="alert" class="loss">{{ error }}</p>
      <p v-else-if="busy">正在核验本地数据与账目…</p>
      <template v-else><h2>比较降低仓位和判断趋势的效果</h2>
        <p>选择离线生成的 trend-摘要.json.gz。浏览器在本机读取文件，无需上传。报告只做历史模拟，不生成交易指令。</p></template>
    </section>
    <template v-if="report && data && summary && account && day && signal && attr && scenario">
      <div class="decision between">
        <div><strong>{{ statuses[report.verdict.status] }}</strong>
          <p>标准费下 T 比 M {{ report.cases.standard.economics.spread > 0 ? '多' : '少' }}留 {{ yuan(Math.abs(report.cases.standard.economics.spread)) }} 元。真实开支与历史成交未核实。</p></div>
        <label>成交条件 <select v-model="tier" aria-label="成交条件"><option v-for="k in tiers" :key="k" :value="k">{{ titles[k] }}</option></select></label>
      </div>
      <div class="metrics">
        <div><small>T 相对原动量 M · 元</small><strong :class="tone(summary.spread)">{{ delta(summary.spread) }}</strong><small>交易后，未扣账外开支</small></div>
        <div><small>趋势账户 T 盈亏 · 元</small><strong>{{ delta(account.T.net) }}</strong><small>本金 30 万 · 未提款</small></div>
        <div><small>T 最大回撤</small><strong>{{ pct(account.T.drawdown) }}</strong><small>M {{ pct(account.M.drawdown) }} K {{ pct(account.K.drawdown) }}</small></div>
        <div><small>恢复后未跑赢的区间</small><strong>{{ data.losing }} / {{ data.closed }}</strong><small>另有 {{ data.episodes.length-data.closed }} 段未闭合</small></div>
      </div>
      <nav><button v-for="(name,i) in tabs" :key="i" :aria-pressed="page===i" @click="page=i">{{ name }}</button></nav>
      <template v-if="page===0">
        <div class="split">
          <TrendChart :days="data.daily" :cursor="cursor" @pick="cursor=$event"/>
          <section class="panel signal">
            <div class="between"><h3>收盘判断</h3><span>{{ signal.day }}</span></div>
            <h2>{{ state(signal.raw) }}</h2>
            <p v-if="signal.raw===null" class="loss">中断确认，保留原仓和未完成的降险。{{ signal.reasons.map(issue).join(' · ') }}</p>
            <p v-else>连续两日相同才切换。上次确认变化在 {{ changed?.day || '预热期' }}。</p>
            <dl>
              <dt>宽基收盘 / 均线</dt><dd>{{ yuan(signal.benchmark,3) }} / {{ yuan(signal.ma60,3) }}</dd>
              <dt>站上均线的 ETF</dt><dd>{{ signal.up }} / {{ signal.eligible }}</dd>
              <dt>当日报价 / 固定池</dt><dd>{{ signal.coverage }} / {{ signal.universe }}</dd>
              <dt>250 日领涨类别</dt><dd>{{ category[signal.leader || ''] || '未知' }}</dd>
              <dt>已确认状态</dt><dd>{{ state(signal.confirmed) }}</dd>
            </dl>
            <h3>{{ day.day }} · 模拟执行</h3>
            <dl><dt>T 采用的决定</dt><dd>{{ day.T.decision || '无新决定' }}</dd>
              <dt>基础预算 × 系数</dt><dd>{{ pct(day.T.base) }} × {{ day.T.level }}</dd>
              <dt>{{ day.T.decision ? '目标' : '原目标' }} / 收盘仓位</dt><dd>{{ pct(day.T.target) }} / {{ pct(day.T.exposure) }}</dd>
              <dt>未成交估值 / 未定价</dt><dd>{{ yuan(day.T.unfilled_value) }} 元 / {{ day.T.unpriced }} 笔</dd>
            </dl>
            <div class="between"><button :disabled="!cursor" @click="cursor--">前一日</button>
              <input type="date" aria-label="执行日期" :value="day.day" :min="report.from" :max="report.through" @change="pick(($event.target as HTMLInputElement).value)">
              <button :disabled="cursor===report.sessions-1" @click="cursor++">后一日</button></div>
          </section>
        </div>
        <section class="panel">
          <div class="between"><h3>相同起点，独立记账</h3><small>全期金额含分红应收，单位元</small></div>
          <div class="scroll"><table><thead><tr><th>账户</th><th>期末资产</th><th>平均仓位</th><th>最大回撤</th><th>峰谷损失</th><th>最差 5% 日均</th><th>成交笔数</th><th>佣金与滑点</th></tr></thead>
            <tbody><tr v-for="k in books" :key="k" :class="{focus:k==='T'}"><th>{{ k }} · {{ labels[k] }}</th>
              <td>{{ yuan(account[k].end,2) }}</td><td>{{ pct(account[k].avg_exposure) }}</td><td>{{ pct(account[k].drawdown) }}</td>
              <td>{{ yuan(account[k].drop) }}</td><td>{{ pct(account[k].tail_5pct) }}</td><td>{{ account[k].fills }}</td>
              <td>{{ yuan(account[k].commission+account[k].slippage) }}</td></tr></tbody></table></div>
          <p>宽基买入持有期末 {{ yuan(account.B.end) }} 元，仅供参考。T 有 {{ account.T.flat }} 天没有持仓。单只最高占净资产 {{ pct(account.T.max_single) }}。缺行业穿透资料。</p>
        </section>
        <section class="panel">
          <h3>{{ day.day }} 收盘账 · 元</h3>
          <div class="scroll"><table><thead><tr><th>账户</th><th>净资产</th><th>现金</th><th>应收</th><th>仓位</th><th>买入份额</th><th>卖出份额</th></tr></thead>
            <tbody><tr v-for="k in books" :key="k"><th>{{ k }} · {{ labels[k] }}</th><td>{{ yuan(day[k].nav,2) }}</td><td>{{ yuan(day[k].cash,2) }}</td>
              <td>{{ yuan(day[k].receivable,2) }}</td><td>{{ pct(day[k].exposure) }}</td><td>{{ yuan(day[k].buys) }}</td><td>{{ yuan(day[k].sells) }}</td></tr></tbody></table></div>
          <p>若宽基方向或 ETF 过均线比例改变，原判断就可能失效。名次第一只代表单品种的历史动量，缺少逐日指数身份。</p>
        </section>
      </template>
      <template v-if="page===1">
        <section v-if="active" class="panel">
          <div class="between"><h3>{{ active.start }} 至 {{ active.through }} · {{ active.closed?'完成恢复':'末日估值，尚未恢复' }}</h3>
            <button @click="pick(active.start)">查看起点账目</button></div>
          <p>从同一笔 {{ yuan(active.opening,2) }} 元和相同份额起算。平行账按 M 的时钟运行。各段净差不能相加当作全期增量。</p>
          <div class="timeline">
            <div v-for="(v,k) in {'首见走弱':active.weak,'减仓确认':active.confirm,'首个执行日':active.start,'卖出成交':active.sold,'首见修复':active.repair,'回满确认':active.full_confirm,'恢复执行':active.restore_open,'买回成交':active.bought}" :key="k"><small>{{ k }}</small><b>{{ v || '—' }}</b></div>
          </div>
          <div class="metrics mini">
            <div><small>每日正贡献合计</small><strong class="gain">{{ delta(active.positive) }}</strong></div>
            <div><small>每日负贡献合计</small><strong class="loss">{{ delta(-active.negative) }}</strong></div>
            <div><small>新增佣金及滑点</small><strong>{{ delta(active.commission_delta+active.slippage_delta) }}</strong></div>
            <div><small>局部净差 · 元</small><strong :class="tone(active.net)">{{ delta(active.net) }}</strong></div>
          </div>
          <p>平行账上涨时错过 {{ yuan(active.missed_up) }} 元，已计入负贡献。最大优势回吐 {{ yuan(active.giveback) }} 元。空仓 {{ active.flat }} 日，未成交申请累计估值 {{ yuan(active.unfilled_value) }} 元，未定价 {{ active.unpriced }} 笔。{{ active.partial_restore?'回补只完成一部分。':'' }}</p>
        </section>
        <section class="panel">
          <div class="between"><h3>所有减仓区间</h3><label><input v-model="sortLoss" type="checkbox"> 按净差从低到高</label></div>
          <div class="scroll"><table><thead><tr><th>选择区间</th><th>截至</th><th>开市日</th><th>卖出延迟</th><th>买回延迟</th><th>错过上涨</th><th>局部净差</th><th>恢复</th></tr></thead>
            <tbody><tr v-for="{r,i} in ordered" :key="r.start" :class="{focus:i===selected}"><th><button @click="selected=i">{{ r.start }}</button></th><td>{{ r.through }}</td>
              <td>{{ r.days }}</td><td>{{ r.exit_lag ?? '—' }}</td><td>{{ r.entry_lag ?? '—' }}</td><td>{{ yuan(r.missed_up) }}</td>
              <td :class="tone(r.net)">{{ delta(r.net) }}</td><td>{{ !r.closed?'未闭合':r.partial_restore?'部分成交':'已闭合' }}</td></tr></tbody></table></div>
        </section>
      </template>
      <template v-if="page===2">
        <div class="halves">
          <section class="panel"><h3>T 相对 M 的差额从何而来</h3>
            <p>把每次开盘前已确定的参与度差，乘以接下来同一篮子的复权涨跌。以固定 30 万元为基数。</p>
            <dl class="bridge">
              <template v-for="(v,k) in {'平均降仓影响':attr.less_risk,'择时共同变动':attr.timing,'额外佣金的影响':-attr.commission,'额外滑点的影响':-attr.slippage,'舍入':attr.rounding,'整手、漂移、复利及其他差额':attr.residual}" :key="k">
                <dt>{{ k }}</dt><dd :class="tone(v)">{{ yuan(v,2) }}</dd>
              </template>
              <dt>交易后净差</dt><dd>{{ yuan(attr.net,2) }} 元</dd>
            </dl>
            <p>缺价或信号未知的 {{ attr.missing }} 段未计入前两项。延迟和部分成交偏差也留在余项。共同变动只作事后解释，不能单独提取为收益。</p>
          </section>
          <section class="panel"><h3>不同成交条件下的结果</h3>
            <div class="scroll"><table><thead><tr><th>条件</th><th>T − M</th><th>T − K</th><th>T 回撤</th></tr></thead>
              <tbody><tr v-for="k in tiers" :key="k" :class="{focus:k===tier}">
                <th><button @click="tier=k">{{ titles[k] }}</button></th><td>{{ delta(report.cases[k].economics.spread) }}</td>
                <td>{{ delta(report.cases[k].comparisons.K.spread) }}</td><td>{{ pct(report.cases[k].stats.T.drawdown) }}</td>
              </tr></tbody></table></div>
            <p>标准费每边佣金 0.03%，最低 5 元，滑点 0.05%。双倍费三项翻倍。另三档仅改变 T，部分成交按每次申请一半向上取整手，减持余量重试。</p>
            <h3>少参与时的强反弹</h3>
            <p>按同篮子开盘至次开盘涨幅排序。点击查看起点。</p>
            <div class="links"><button v-for="r in attr.rebounds" :key="r.day" @click="pick(r.day)">{{ r.day }} {{ pct(r.basket_return) }}</button></div>
          </section>
        </div>
        <section class="panel"><h3>逐个完整自然年重置 · 各自从 30 万元开始</h3>
          <div class="scroll"><table><thead><tr><th>年份</th><th>M 期末</th><th>T 期末</th><th>K 期末</th><th>L 期末</th><th>T − M</th><th>T 回撤</th></tr></thead>
            <tbody><tr v-for="w in data.windows.filter(w=>w.start.endsWith('-01'))" :key="w.start">
              <th>{{ w.start.slice(0,4) }} {{ summary.best.includes(w.start.slice(0,4))?'· 前二':'' }}</th>
              <td>{{ yuan(w.M_end) }}</td><td>{{ yuan(w.T_end) }}</td><td>{{ yuan(w.K_end) }}</td><td>{{ yuan(w.L_end) }}</td>
              <td :class="tone(w.spread)">{{ delta(w.spread) }}</td><td>{{ pct(w.T_drawdown) }}</td></tr></tbody></table></div>
          <p>按交易后净差剔除最强两年，其余年份合计 {{ delta(scenarios[0].without_top_two) }} 元。单年重新起算，不等于连续持有。</p>
        </section>
      </template>
      <template v-if="page===3">
        <section class="panel">
          <div class="between"><h3>T 的增量开支 · 假设其他账户无新增开支</h3>
            <select v-model="cost" aria-label="增量开支"><option v-for="(r,i) in scenarios" :key="i" :value="i">每月 {{ yuan(r.monthly) }} 元{{ r.upfront?' + 期初 600 元':'' }}</option></select></div>
          <div class="metrics mini">
            <div><small>T 扣除假设开支后</small><strong>{{ delta(scenario.profit) }}</strong></div>
            <div><small>相对 M · 含机会成本</small><strong :class="tone(scenario.edge)">{{ delta(scenario.edge) }}</strong></div>
            <div><small>相对 K · 含机会成本</small><strong>{{ delta(data.comparisons.K.spread-scenario.monthly*data.comparisons.K.factor-scenario.upfront*data.comparisons.K.initial_factor) }}</strong></div>
            <div><small>12 个月重置领先 M</small><strong>{{ scenario.wins }} / {{ data.windows.length }}</strong></div>
          </div>
          <p>{{ summary.months }} 个完整月末按期支付，现金和时间各半。用各对照支付日净值计算机会成本。真实费用覆盖 {{ data.external.covered_months }} 个月，填报口径 T−M {{ yuan(data.external.summary.economic_edge) }}。交割和实际税费未核实。</p>
        </section>
        <div class="halves">
          <section class="panel"><h3>配对移动分块重抽 · T − M</h3>
            <p>{{ summary.periods }} 个完整的 20 日周期，余 {{ summary.dropped_tail }} 日不抽。每档 10,000 次，主设定 4 期一块。所示净差区间为 2.5% 至 97.5% 分位，单位元。</p>
            <div class="scroll"><table><thead><tr><th>块长</th><th>下界</th><th>上界</th></tr></thead>
              <tbody><tr v-for="r in summary.cases.filter(v=>v.monthly===scenario.monthly && v.upfront===scenario.upfront)" :key="r.block" :class="{focus:r.block===4}">
                <th>{{ r.block }} 期</th><td>{{ delta(r.low) }}</td><td>{{ delta(r.high) }}</td></tr></tbody></table></div>
          </section>
          <section class="panel"><h3>每月提取 3 万元 · 独立提款</h3>
            <div class="scroll"><table><thead><tr><th>账户</th><th>全年取足</th><th>取足且保本</th></tr></thead>
              <tbody><tr v-for="k in books" :key="k"><th>{{ k }} · {{ labels[k] }}</th><td>{{ data.withdrawals[k].full }} / {{ data.windows.length }}</td><td>{{ data.withdrawals[k].preserved }} / {{ data.windows.length }}</td></tr></tbody></table></div>
            <p>单列提款压力，未另扣账外费用。重叠窗口描述同一段历史。</p>
          </section>
        </div>
        <section class="panel"><h3>所有 12 个月窗口 · 元</h3>
          <div class="scroll limits"><table><thead><tr><th>起跑月</th><th>不提款 T − M</th><th>T 未全成笔数</th><th>T 独立提款缺口</th><th>共同提款</th><th>共同提款后 T − M</th></tr></thead>
            <tbody><tr v-for="w in data.windows" :key="w.start"><th>{{ w.start }}</th><td>{{ delta(w.spread) }}</td><td>{{ w.T_shortfalls }}</td><td>{{ yuan(w.T_gap) }}</td><td>{{ yuan(w.matched_paid) }}</td><td>{{ delta(w.matched_spread) }}</td></tr></tbody></table></div>
        </section>
      </template>
      <template v-if="page===4">
        <div class="halves">
          <section class="panel">
            <h3>已核对的收盘记录</h3><p>用 {{ report.scope.snapshot }} 的分类筛出固定池。代码暂代指数，缺历史存续、指数变更和退市处置核验。最后一天仅有观察记录，未推定次日成交。</p>
            <dl><dt>开市日</dt><dd>{{ report.sessions }}</dd><dt>未知判断</dt><dd>{{ gaps.length }}</dd>
              <dt>末日判断</dt><dd>{{ state(signals[signals.length-1].raw) }}</dd><dt>新增独立样本</dt><dd>0</dd>
            </dl>
            <div class="links"><button v-for="g in gaps" :key="g.day" @click="pick(data.daily[signals.indexOf(g)].day)">{{ g.day }} · {{ g.reasons.map(issue).join(' ') }}</button></div>
            <p>点击缺报日期查看下一次执行。每日摘要来自本地重放，无法证明历史上已在开盘前封存。</p>
          </section>
          <section class="panel"><h3>独立观察的可行性</h3>
            <p>基于标准费历史配对差的探索性模拟。按不同的年净增假设，估计检出正差的比例。这些比例不代表盈利概率。</p>
            <div class="scroll"><table><thead><tr><th>开市日</th><th>年净增假设</th><th>检出比例</th></tr></thead><tbody>
              <tr v-for="p in report.feasibility.cases" :key="p.annual+'-'+p.sessions" :class="{focus:p.sessions===480}">
                <th>{{ p.sessions }}</th><td>{{ yuan(p.annual) }} 元</td><td>{{ pct(p.detection) }}</td></tr>
            </tbody></table></div>
            <p>没有启动新观察。真实费用、个人亏损限额和成交可行性均待核实。</p>
          </section>
        </div>
        <section class="panel seals"><h3>本机摘要 · SHA-256</h3>
          <div v-for="(v,k) in {'事前规则':report.protocol_sha256,'冻结数据':report.manifest,'选中信号':signal.seal,'末日账本':data.receipt}" :key="k"><small>{{ k }}</small> <code>{{ v }}</code></div>
        </section>
      </template>
      <footer>仅限历史研究 · 交易费用已内扣，实际全成本未知 · 15% 是研究筛选线，个人亏损限额未设定</footer>
    </template>
  </article>
</template>

<style src="./trend.css"></style>
