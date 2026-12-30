<script setup lang="ts">
import { computed, onMounted, ref, shallowRef, watch } from 'vue'
import { books, labels, tiers, titles, openIndustry, pct, signed, statuses, yuan, type Band, type Report, type Tier } from './industry'
import IndustryChart from './IndustryChart.vue'
import IndustryMap from './IndustryMap.vue'
import './industry.css'

const props=defineProps<{embedded?:File}>()
const report=shallowRef<Report>()
const busy=ref(false), error=ref('')
const band=ref<Band>('recent'), tier=ref<Tier>('standard')
const tabs=['账户结果','逐期换位','行业图谱','开支与提款','证据边界']
const page=ref(0), expense=ref(0), anchor=ref(0), mapStart=ref('')
const changedOnly=ref(true)
const period=computed(()=>report.value?.bands[band.value])
const study=computed(()=>period.value?.cases[tier.value])
const stats=computed(()=>study.value?.stats)
const cases=computed(()=>study.value?.economics.cases.filter(c=>c.block===4)??[])
const cost=computed(()=>cases.value[expense.value])
const cycles=computed(()=>period.value?.cycles.map((c,i)=>({c,i})).filter(v=>!changedOnly.value || v.c.added.length)??[])
const picked=computed(()=>period.value?.cycles[anchor.value])
const block=computed(()=>study.value?.blocks[anchor.value])
const detail=computed(()=>period.value?.outcomes.filter(o=>o.day===picked.value?.day)??[])
const contrasts:Record<string,string>={confirmation:'主线确认 − 仅价格确认',replacement:'换入 − 换出',formation:'新出现 − 两期均无',
  persistence:'延续 − 消失',activity:'确认且活跃 − 确认未活跃'}
const names=(codes?:string[])=>codes?.map(c=>report.value?.market.mapping[c]?.label??c).join('、')||'—'
const tone=(v:number)=>v<0?'ix-loss':v>0?'ix-gain':''
function showMap(day:string) { mapStart.value=day; page.value=2 }
function reset() {
  changedOnly.value=!!period.value?.changed
  anchor.value=cycles.value[0]?.i??0
}
watch(band,reset)
watch(changedOnly,()=>{anchor.value=cycles.value[0]?.i??0})
async function read(file?:File) {
  if (busy.value || !file) return
  busy.value=true
  report.value=undefined
  error.value=''
  try {
    report.value=await openIndustry(file)
    band.value='recent'
    tier.value='standard'
    page.value=expense.value=0
    mapStart.value=''
    reset()
  } catch {
    error.value='无法核对文件，请检查摘要、协议、日期和账差。'
  } finally {busy.value=false}
}
function choose(event:Event) {
  const input=event.target as HTMLInputElement
  void read(input.files?.[0])
  input.value=''
}
onMounted(()=>read(props.embedded))
</script>
<template>
  <article class="industry-study">
    <header class="ix-row">
      <div><div class="ix-kicker">个人量化研究 / 第二阶段</div><h1>行业趋势与市场主线</h1></div>
      <div class="ix-actions">
        <span class="ix-tag">历史诊断 · 禁止晋级实盘</span>
        <label v-if="!embedded" class="ix-file">打开本机报告<input type="file" accept=".gz" :disabled="busy" @change="choose"></label>
      </div>
    </header>
    <section v-if="!report" class="ix-card">
      <p v-if="error" role="alert" class="ix-loss">{{ error }}</p>
      <p v-else-if="busy">正在核对历史证据、账户和费用…</p>
      <template v-else>
        <h2>价格领先后，行业内部扩散能多留下多少钱？</h2>
        <p>选择离线生成的 industry-摘要.json.gz。文件只在浏览器本机读取。可逐日检查行业扩散，复核调仓、费用、回撤和提款缺口。</p>
      </template>
    </section>
    <template v-else-if="period && study && stats && cost">
      <div class="ix-row ix-toolbar">
        <div class="ix-switch">
          <button :aria-pressed="band==='recent'" @click="band='recent'">主账</button>
          <button :aria-pressed="band==='early'" @click="band='early'">早期对照</button>
        </div>
        <span>{{ period.from }} — {{ period.through }} · {{ period.sessions }} 日</span>
        <label>成交情景 <select v-model="tier" aria-label="成交情景"><option v-for="k in tiers" :key="k" :value="k">{{ titles[k] }}</option></select></label>
      </div>
      <div class="ix-summary">
        <div>
          <div class="ix-kicker">D − P · 交易后差额 / 元</div>
          <strong>{{ signed(study.economics.spread) }}</strong>
          <div>行业扩散确认 {{ signed(stats.D.net) }} 价格确认 {{ signed(stats.P.net) }}</div>
        </div>
        <div>
          <div class="ix-kicker">改变名单</div>
          <strong>{{ period.changed }} <small>/ {{ period.selected }} 次</small></strong>
          <div>实际持仓名单不同 {{ study.blocks.reduce((s,b)=>s+b.actual_days_different,0) }} 日</div>
        </div>
        <div>
          <div class="ix-kicker">{{ band==='recent'?'主账判定':'早期诊断' }} · 依据固定规则</div>
          <h2>{{ statuses[period.verdict.status] }}</h2>
          <div>{{ period.verdict.pause.length?'回撤警报 · '+period.verdict.pause.map(k=>titles[k]).join('、'):'未触发预设回撤警报' }}</div>
        </div>
      </div>
      <nav aria-label="研究视图">
        <button v-for="(tab,i) in tabs" :key="tab" :aria-pressed="page===i" @click="page=i;mapStart=''">{{ tab }}</button>
      </nav>
      <template v-if="page===0">
        <div class="ix-grid">
          <section class="ix-card">
            <h2>同一笔 30 万元，分别走两条路径</h2>
            <IndustryChart :daily="study.daily" :cycles="period.cycles" />
          </section>
          <section class="ix-card ix-side">
            <h2>增量来自哪里</h2>
            <dl>
              <dt>行业毛贡献差</dt><dd>{{ signed(study.components.reduce((s,v)=>s+v.delta,0)) }}</dd>
              <dt>额外佣金及滑点</dt><dd>{{ signed(stats.D.commission+stats.D.slippage-stats.P.commission-stats.P.slippage) }}</dd>
              <dt>最大回撤 D / P</dt><dd>{{ pct(stats.D.drawdown) }} / {{ pct(stats.P.drawdown) }}</dd>
              <dt>D 峰谷亏损</dt><dd>{{ yuan(stats.D.drop) }} 元</dd>
              <dt>12 个月窗口胜出</dt><dd>{{ cases[0].wins }} / {{ study.rolling.length }}</dd>
            </dl>
            <p class="ix-note">零新增开支下的 95% 重抽区间</p>
            <h2>{{ signed(cases[0].low) }} 至 {{ signed(cases[0].high) }} 元</h2>
            <p>共 {{ study.economics.periods }} 个完整持有期，尾部 {{ study.economics.dropped_tail }} 日仅计入连续账。重叠窗口不独立。</p>
          </section>
        </div>
        <section class="ix-card">
          <h2>五个账户 · 无提款</h2>
          <div class="ix-table"><table>
            <thead><tr><th>账户</th><th>交易后盈亏</th><th>相对 P</th><th>最大回撤</th><th>峰谷亏损</th><th>平均仓位</th><th>交易成本</th><th>成交笔数</th><th>未全成订单</th></tr></thead>
            <tbody><tr v-for="k in books" :key="k"><th>{{ k }} {{ labels[k] }}</th><td>{{ signed(stats[k].net) }}</td>
              <td :class="tone(stats[k].net-stats.P.net)">{{ signed(stats[k].net-stats.P.net) }}</td><td>{{ pct(stats[k].drawdown) }}</td>
              <td>{{ yuan(stats[k].drop) }}</td><td>{{ pct(stats[k].avg_exposure) }}</td>
              <td>{{ yuan(stats[k].commission+stats[k].slippage) }}</td><td>{{ stats[k].fills }}</td><td>{{ stats[k].unfilled_orders }}</td>
            </tr></tbody>
          </table></div>
          <p class="ix-note">每 20 个开市日重选，目标仓位 50%，空位保留现金。D 优先选同时满足价格和扩散的行业，P 只看价格确认。R、E 和 V 只用于对照，不回选赢家。金额均为元，实际税费和账外支出待核。</p>
        </section>
      </template>
      <template v-else-if="page===1">
        <section class="ix-card">
          <div class="ix-row">
            <div><h2>调仓时点与持有代价</h2>
              <p>计划重选 {{ period.cycles.length }} 次，取消 {{ period.cycles.length-period.selected }} 次。{{ period.empty }} 次没有合格主线，{{ period.fills }} / {{ 3*period.selected }} 个席位为补位。</p>
            </div>
            <label><input v-model="changedOnly" type="checkbox" :disabled="!period.changed"> 只看发生替换的计划</label>
          </div>
          <div class="ix-table"><table>
            <thead><tr><th>计划开盘</th><th>D 持有</th><th>P 持有</th><th>D 换入</th><th>D 放弃</th><th>选择毛差</th><th>该段净差额变化</th></tr></thead>
            <tbody><tr v-for="{c,i} in cycles" :key="c.day" :class="{'ix-picked':anchor===i}">
              <td><button :aria-pressed="anchor===i" @click="anchor=i">{{ c.day }}</button></td><td>{{ names(c.baskets.D) }}</td><td>{{ names(c.baskets.P) }}</td>
              <td>{{ names(c.added) }}</td><td>{{ names(c.displaced) }}</td><td>{{ pct(c.choice) }}</td>
              <td :class="tone(study.blocks[i].edge)">{{ signed(study.blocks[i].edge) }}</td>
            </tr></tbody>
          </table></div>
          <p class="ix-note">选择毛差按原计划从开盘到 20 日后开盘计算，折合 50% 目标仓位。右列为实际账户在该段收盘间的净差变化，含隔夜、费用和前期余额差，覆盖到最后一个可用收盘。</p>
        </section>
        <section v-if="picked && block" class="ix-card">
          <div class="ix-row">
            <h2>{{ picked.signal }} 收盘证据 → {{ picked.day }} 计划</h2>
            <button v-if="picked.signal>=report.market.history[0].day" @click="showMap(picked.signal)">查看当天行业图谱</button>
          </div>
          <p>合格 {{ picked.common }} 组 确认主线 {{ names(picked.leaders) }} D 补位 {{ names(picked.fills) }} 下次计划开盘 {{ picked.end??'超出样本' }}</p>
          <div class="ix-table"><table>
            <thead><tr><th>行业代理</th><th>共同池</th><th>价格确认</th><th>主线确认</th><th>活跃度提高</th><th>ETF 后 20 日</th><th>股票等权</th><th>股票加权</th><th>端点覆盖</th></tr></thead>
            <tbody><tr v-for="r in detail" :key="r.code" :class="{'ix-picked':r.added||r.displaced}">
              <th>{{ names([r.code]) }} {{ r.code }} {{ r.added?'换入':r.displaced?'放弃':'' }}</th>
              <td>{{ r.common?'是':'否' }}</td><td v-for="(v,j) in [r.price,r.leader,r.active]" :key="j">{{ v==null?'未知':v?'是':'否' }}</td>
              <td>{{ pct(r.ret) }}</td><td>{{ pct(r.stock_ew) }}</td><td>{{ pct(r.stock_cap) }}</td><td>{{ r.stock_matched }} / {{ r.stock_count }}</td>
            </tr></tbody>
          </table></div>
          <p class="ix-note">按当日固定的股票名单，计算从次日收盘到再过 20 日收盘的收益。股票组合为描述值，不能视为 ETF 成交。缺少终点时显示横线。</p>
        </section>
        <section class="ix-card">
          <h2>同日比较 · 下一期 ETF 毛回报</h2>
          <div class="ix-table"><table>
            <thead><tr><th>分组差</th><th>可配对期数</th><th>左组</th><th>右组</th><th>平均差</th><th>左组胜出</th></tr></thead>
            <tbody><tr v-for="r in period.contrasts.filter(q=>q.metric==='ret')" :key="r.test">
              <th>{{ contrasts[r.test] }}</th><td>{{ r.n }}</td><td>{{ pct(r.left_mean) }}</td><td>{{ pct(r.right_mean) }}</td>
              <td>{{ pct(r.delta) }}</td><td>{{ r.n?r.wins:'—' }}</td>
            </tr></tbody>
          </table></div>
          <p class="ix-note">先在同日同组内等权，再对有两边观测的计划日取平均。新出现与消失比较相邻两个调仓日，均无表示两次都未确认。只用于解释。</p>
        </section>
      </template>
      <IndustryMap v-else-if="page===2" :report="report" :start="mapStart" />
      <template v-else-if="page===3">
        <section class="ix-card">
          <div class="ix-row">
            <h2>在交易费用之外，每月再花多少？</h2>
            <select v-model.number="expense" aria-label="新增开支"><option v-for="(r,i) in cases" :key="i" :value="i">{{ r.upfront?'期初 600 元 + ':'' }}每月 {{ yuan(r.monthly) }} 元</option></select>
          </div>
          <div class="ix-metrics">
            <div><small>D 扣名义开支后</small><h2>{{ signed(cost.profit) }} 元</h2></div>
            <div><small>增量支出终值</small><h2>{{ yuan(cost.future) }} 元</h2></div>
            <div><small>全成本 D−P</small><h2 :class="tone(cost.edge)">{{ signed(cost.edge) }} 元</h2></div>
            <div><small>一年期差额为正</small><h2>{{ cost.wins }} / {{ study.rolling.length }} 窗</h2></div>
          </div>
          <p>每个完整月末计入开支，现金与时间各半。绝对盈利扣名义开支 {{ yuan(cost.nominal) }} 元，增量比较按 P 的同期收益折至期末。实际费用、时薪与税费未核。</p>
          <div class="ix-table"><table>
            <thead><tr><th>成交情景</th><th>交易后差额</th><th>全成本差额</th><th>95% 重抽区间</th><th>最大回撤 D / P</th></tr></thead>
            <tbody><tr v-for="k in tiers" :key="k" :class="{'ix-picked':k===tier}">
              <th><button @click="tier=k">{{ titles[k] }}</button></th><td>{{ signed(period.cases[k].economics.spread) }}</td>
              <td>{{ signed(period.cases[k].economics.cases[expense].edge) }}</td>
              <td>{{ signed(period.cases[k].economics.cases[expense].low) }} 至 {{ signed(period.cases[k].economics.cases[expense].high) }}</td>
              <td>{{ pct(period.cases[k].stats.D.drawdown) }} / {{ pct(period.cases[k].stats.P.drawdown) }}</td>
            </tr></tbody>
          </table></div>
          <p class="ix-note">主区间按连续 4 期为一块重抽 10,000 次。标准佣金每边 0.03%，最低 5 元，滑点 0.05%。双倍档对所有账户生效，后三档只影响 D。</p>
        </section>
        <section class="ix-card">
          <h2>独立提款压力 · 每月尝试提取 3 万元</h2>
          <div class="ix-table"><table>
            <thead><tr><th>账户</th><th>全年提足</th><th>提足并保本</th><th>一年缺口中位数</th><th>连续全段累计缺口</th></tr></thead>
            <tbody><tr v-for="k in books" :key="k"><th>{{ k }} {{ labels[k] }}</th><td>{{ study.withdrawals[k].all_paid }} / {{ study.rolling.length }}</td>
              <td>{{ study.withdrawals[k].preserved }}</td><td>{{ yuan(study.withdrawals[k].median_gap) }}</td><td>{{ yuan(study.withdrawals[k].continuous_gap) }}</td></tr></tbody>
          </table></div>
          <p class="ix-note">每个完整月起点重置 30 万元，连续 12 个月合计尝试提取 36 万元。含可提本金，缺口未加账外开支。独立压力不计入主终点。</p>
        </section>
      </template>
      <section v-else class="ix-card">
        <h2>这批证据能回答什么</h2>
        <div class="ix-limits">
          <div><h3>先锁规则，再看结果</h3><p>价格领先要求 ETF 高于 60 日均线，60 日涨幅超过 510300。主线同时要求行业过线者过半、占比扩大、20 日等权收益为正且不低于加权。两种确认都要求今天满足且近五日内至少三日满足。</p></div>
          <div><h3>保留分类断档</h3><p>分类取自 {{ report.source.publications.length }} 期官方名单，发布日后生效，最多 366 日。{{ report.source.snapshots.length }} 期 000985.SH 权重至少滞后五个开市日，最多 75 日。共 {{ report.market.history.filter(d=>d.reason).length }} 日无法判断，不拼接两段账户。</p></div>
          <div><h3>同样仓位与时钟</h3><p>所有账户仅凭前一收盘计划。共同池至少五组才重选。D 与 P 各三席，D 不足时沿 P 补位。V 只在确认组内优先选取活跃度提高者。等权账户覆盖共同池，调仓间容许仓位漂移。</p></div>
          <div><h3>历史只能用于筛除</h3><p>主账标准费用零新增开支下 D−P 不为正即停止。任一档 D 回撤超过 15% 或大于 P 即暂停。15% 是研究筛查线。真实损失上限、逐时可得性、ETF 底层重叠和真实成交尚未验证。新增独立样本为零。</p></div>
        </div>
        <dl class="ix-verification">
          <dt>研究协议</dt><dd>{{ report.protocol }}</dd>
          <dt>股票输入</dt><dd>{{ report.source.stock_digest }}</dd>
          <dt>ETF 输入</dt><dd>{{ report.source.etf_digest }}</dd>
          <dt>信号链末端</dt><dd>{{ report.signal_root }}</dd>
          <dt>本段成交回执末端</dt><dd>{{ study.receipt }}</dd>
        </dl>
        <p class="ix-note">浏览器核对文件名摘要、主要规则和账差。校验值只能检出变动，不能证明资料在历史当日确已公开。ETF 名单为固定截面，有存续偏差。</p>
      </section>
    </template>
  </article>
</template>
