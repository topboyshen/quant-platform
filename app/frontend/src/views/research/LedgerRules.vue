<script setup lang="ts">
import { etfFees, rateText, wan } from './ledgerRules'
import { legacyEtfBudget, type Ledger } from './signalLedger'

defineProps<{ rules: Ledger['rules']; detailed?: boolean }>()
</script>

<template>
  <p v-if="rules.reserve_from && rules.stock && rules.etf_limit">从 {{ rules.reserve_from }} 收盘信号起，个股预留 {{ wan(rules.stock.limit) }}，ETF 上限 {{ wan(rules.etf_limit) }}。两类共用现金和盈亏。持仓含费成本和暂留资金占用额度，市值涨跌不改变额度。原有超限持仓按原计划退出。</p>
  <p>ETF 新单每笔 {{ wan(rules.notional) }}。<template v-if="rules.etf_max_positions">最多 {{ rules.etf_max_positions }} 笔，持仓和暂留资金的订单均计入。{{ rules.reserve_from }} 之前的信号沿用每笔 {{ wan(legacyEtfBudget) }} 预算。</template>同一信号不追加。</p>
  <p v-if="rules.stock">个股取各强势行业首名，按行业近 60 日涨幅分配，同股不加仓。每笔上限 {{ wan(rules.stock.notional) }}，合计最多 {{ wan(rules.stock.limit) }}。可用现金与个股剩余额度均须覆盖整笔预算，等待日线确认成交。</p>
  <p>同次决策只尝试一次买入。按下一交易日开盘、持有第 {{ rules.horizon }} 个交易日收盘模拟。收盘卖出款不能用于当天开盘。开盘前按完整预算预分配，开盘时按整手含费实付核对。</p>
  <template v-if="detailed">
    <p v-if="rules.reserve_from"><template v-if="rules.etf_max_positions">ETF 满 {{ rules.etf_max_positions }} 笔时可用额为零，未满时</template><template v-else>ETF 可用额</template>取剩余额度与扣除个股预留后现金的较小值。</p>
    <p>ETF 按代码、类型和数据日排队，现金不足时不缩单、不借款。{{ etfFees(rules) }}按原值计算后显示到分。</p>
    <p v-if="rules.stock">个股一手 {{ rules.lot_size }} 股，佣金规则与 ETF 相同。按原价金额计算，每边过户费 {{ rateText(rules.stock.transfer_rate) }}、滑点 {{ rateText(rules.stock.slippage_rate) }}，卖出收印花税 {{ rateText(rules.stock.stamp_duty_rate) }}。各项分别四舍五入到分。</p>
    <p>成交额已计入滑点，实收减实付得到净盈亏。ETF 对照 {{ rules.benchmark_code }} 使用相同预算、买卖日期和费用，波动风险可能不同。暂留资金用于成交情况尚待核对的记录。</p>
  </template>
</template>
