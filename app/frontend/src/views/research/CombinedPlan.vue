<script setup lang="ts">
import { computed, ref } from 'vue'
import AccountCurve from './AccountCurve.vue'
import { bands, base, gain, models, money, pct, periods, type Band, type Catalog, type Model, type Portfolio } from './resultLibrary'

const props = defineProps<{ data: Catalog; plan: Portfolio }>()
const band = ref<Band>('recent')
const model = ref<Model>('core')
const controls = ref<HTMLElement>()
function choose(m: Model) {
  model.value = m
  controls.value?.scrollIntoView({ block: 'start' })
  controls.value?.querySelector('select')?.focus({ preventScroll: true })
}
const groups: { title: string; ids: Model[] }[] = [
  { title: '资金分配', ids: ['core', 'fund', 'w70', 'w30', 'picks'] },
  { title: '替换单项规则', ids: ['hold', 'peers', 'erR', 'erM', 'equal'] },
  { title: '不承担项目开支的对照', ids: ['Mr', 'Er', 'L', 'R'] },
  { title: '交易压力', ids: ['double', 'adverse', 'delay', 'lag_all'] },
  { title: '个人开支敏感性', ids: ['pure', 'm100', 'm500', 'm1000', 'm2000', 'outside'] },
]
const period = computed(() => props.plan[band.value])
const scenario = (m: Model, b = band.value) => props.plan[b].scenarios.find(s => s.model === m)!
const account = computed(() => scenario(model.value))
const costs = computed(() => {
  const s = account.value
  return [
    ['扣费前毛收益', gain(s.gross)], ['交易摩擦与税费', gain(-s.frictions)],
    ['现金开支', gain(-s.overhead)], ['时间折价', gain(-s.time_cost)], ['扣费后净盈亏', gain(s.net)],
  ]
})
const total = computed(() => bands.reduce((sum, b) => sum + props.plan[b].count, 0))
const covered = computed(() => bands.reduce((sum, b) => sum + props.plan[b].covered, 0))
</script>

<template>
  <main class="qp-publication">
    <div class="pub-row">
      <router-link to="/research/decision">← 交易决策</router-link>
      <router-link to="/research/results">十三项研究简明版</router-link>
      <div class="pub-links">
        <a :href="base + 'combined.pdf'" target="_blank" rel="noopener">旧版方案 PDF</a>
        <a :href="base + 'combined.xlsx'" download>下载旧版成本核算表</a>
      </div>
    </div>
    <div class="pub-row">
      <h1>30 万元组合 · 旧版情景</h1>
      <router-link to="/research/combined">查看 ETF 21 万与个股 9 万测算 →</router-link>
    </div>
    <p class="pub-status">旧版按两份独立资金测算。即使选择 ETF 占 70% 的情景，预算、信号和退出规则也与当前模拟账户不同。</p>
    <p>{{ data.conclusion }} 要换成你的成本，下载旧版核算表，只改「费用试算」里的 B4 到 B7。</p>
    <div ref="controls" class="pub-row">
      <div class="pub-options" aria-label="选择独立历史时段">
        <button v-for="b in bands" :key="b" :aria-pressed="band === b" @click="band = b">{{ periods[b] }}</button>
      </div>
      <label>测算情景
        <select v-model="model" aria-label="测算情景">
          <optgroup v-for="g in groups" :key="g.title" :label="g.title">
            <option v-for="m in g.ids" :key="m" :value="m">{{ models[m] }}</option>
          </optgroup>
        </select>
      </label>
      <button v-if="model !== 'core'" class="pub-reset" @click="model = 'core'">回到等额组合</button>
    </div>
    <section class="pub-banner" aria-live="polite">
      <div class="pub-row">
        <h2>{{ models[model] }}</h2>
        <span>{{ account.start }} 至 {{ account.end }} · {{ account.n }} 个交易日</span>
      </div>
      <div class="pub-summary">
        <div>扣费后净盈亏（元）<strong :class="account.net > 0 ? 'pub-plus' : 'pub-minus'">{{ gain(account.net) }}</strong></div>
        <div>最大回撤<strong>{{ pct(account.dd) }}</strong></div>
        <div>从高点跌了（元）<strong>{{ money(account.drop) }}</strong></div>
        <div>年化收益率<strong>{{ pct(account.cagr) }}</strong></div>
      </div>
      <p>按经济净值计算，含时间成本。期末经济净值 {{ money(account.economic) }} 元。
        {{ account.months }} 个完整月中 {{ account.wins }} 个月盈利，月盈亏中位数 {{ gain(account.med_month) }} 元。</p>
    </section>
    <p class="pub-caption">最大回撤指从一个高点到之后低点跌得最深的百分比。历史跌幅无法限定未来风险。</p>
    <div class="pub-split">
      <AccountCurve :account="account" :dates="period.dates" />
      <section class="pub-panel">
        <h2>盈亏拆解 <small>人民币元</small></h2>
        <dl>
          <div v-for="[label, value] in costs" :key="label"><dt>{{ label }}</dt><dd>{{ value }}</dd></div>
        </dl>
        <details>
          <summary>交易摩擦与税费明细</summary>
          <p>佣金 {{ money(account.etf_comm + account.stock_commission) }}，滑点 {{ money(account.etf_slip + account.stock_slippage) }}，印花税 {{ money(account.stock_stamp) }}，过户费 {{ money(account.stock_transfer) }}，权益税预留 {{ money(account.stock_tax) }}。逐笔取整可能产生分位差。</p>
        </details>
        <p>时间折价不扣现金。期末账户资产 <b>{{ money(account.wealth) }}</b> 元，账户最大回撤 <b>{{ pct(account.account_dd) }}</b>，对应减少 {{ money(account.account_drop) }} 元。</p>
      </section>
    </div>
    <div class="pub-split">
      <section class="pub-panel">
        <h2>这笔钱如何分配</h2>
        <div class="pub-allocation" aria-hidden="true">
          <div v-for="(size,i) in [account.etf, account.stocks, account.reserve]" :key="i" :style="{ width: size / 3000 + '%' }" />
        </div>
        <div class="pub-row">
          <span>ETF <b>{{ account.etf.toLocaleString() }}</b> 元</span>
          <span>股票 <b>{{ account.stocks.toLocaleString() }}</b> 元</span>
          <span>备用金 <b>{{ account.reserve.toLocaleString() }}</b> 元</span>
        </div>
        <p>交易后 ETF {{ gain(account.etf_gain) }} 元，股票 {{ gain(account.stock_gain) }} 元。平均资金仓位 {{ pct(account.mean_invested) }}。期末应收 {{ money(account.due) }} 元计入估值，到账前不可使用。</p>
        <p>期初开支 {{ account.initial }} 元，每个完整月现金与时间各 {{ account.monthly / 2 }} 元。{{ model === 'outside' ? '本情景另从账外支付现金，不能与只用本金的情景等同。' : '未用备用金留在账户，闲钱按零收益计算。' }}</p>
      </section>
      <section class="pub-panel">
        <h2>每月能取 3 万元吗</h2>
        <p><strong class="pub-loss">{{ covered }} / {{ total }}</strong> 个滚动年度足额取出 36 万元</p>
        <p v-for="b in bands" :key="b">{{ periods[b] }} {{ plan[b].count }} 个窗口，年度缺口中位数 <b>{{ money(plan[b].gap) }} 元</b>。</p>
        <p class="pub-caption">只检验等额组合，允许动用本金，两侧各取 1.5 万元，不动备用金。每个窗口从空仓重启，窗口相互重叠。以上净值曲线不提款。</p>
      </section>
    </div>
    <section class="pub-panel">
      <h2>等额组合与单做 ETF 动量</h2>
      <p v-for="b in bands" :key="b">{{ periods[b] }}按相同开支，等额组合与单做 ETF 动量的净盈亏差为
        <b>{{ gain(scenario('core',b).net - scenario('fund',b).net) }} 元</b>，
        最大回撤分别为 {{ pct(scenario('core',b).dd) }} 和 {{ pct(scenario('fund',b).dd) }}，
        平均仓位分别为 {{ pct(scenario('core',b).mean_invested) }} 和 {{ pct(scenario('fund',b).mean_invested) }}。</p>
    </section>
    <section class="pub-panel">
      <h2>两段历史并排比较</h2>
      <details>
        <summary>展开全部 24 个情景</summary>
      <p class="pub-caption">各期独立以 30 万元起算。下表列出扣费后净盈亏和最大回撤，点击情景可切换上方曲线。资金比例为期初交易本金占比。</p>
      <table>
        <thead><tr><th>情景</th><th v-for="b in bands" :key="b">{{ periods[b] }}（元）</th></tr></thead>
        <tbody v-for="g in groups" :key="g.title">
          <tr><th colspan="3" scope="rowgroup">{{ g.title }}</th></tr>
          <tr v-for="m in g.ids" :key="m" :class="{ chosen: m === model }">
            <th scope="row"><button :aria-pressed="m === model" @click="choose(m)">{{ models[m] }}</button></th>
            <td v-for="b in bands" :key="b">
              <b :class="scenario(m,b).net > 0 ? 'pub-profit' : 'pub-loss'">{{ gain(scenario(m,b).net) }}</b>
              <span>{{ pct(scenario(m,b).dd) }}</span>
            </td>
          </tr>
        </tbody>
      </table>
      </details>
      <p class="pub-caption">对照与压力测试用于检查结果是否稳定。这里没有按事后盈利重新挑选组合。</p>
    </section>
    <section class="pub-panel">
      <h2>组合规则与测算范围</h2>
      <p>{{ data.assumptions }}</p>
      <p>{{ data.mechanics }}</p>
      <div class="pub-links">
        <router-link to="/research/trend">01 市场趋势</router-link>
        <router-link to="/research/leaders">03 主线强股</router-link>
        <router-link to="/research/patience">12 退出规则</router-link>
        <router-link to="/research/competition">13 资金筛选</router-link>
      </div>
      <p>两段资料都已用于研究。未完月只估值，期末未强制清仓。历史最大回撤不代表未来亏损上限。</p>
    </section>
  </main>
</template>
