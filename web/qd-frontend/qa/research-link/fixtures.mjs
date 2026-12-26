// TEST ONLY. No production records, credentials, market data, or research execution.
export const contractHash = 'a'.repeat(64)
export const capability = {
  capabilityVersion: 'cta-research-capability/2.0', engine: 'cta_order_v2', engineVersion: '2.0.0',
  runnable: true, mode: 'order_intent', researchOnly: true, liveExecution: false,
  markets: ['CNStock'], frequencies: ['1D'], universeMode: 'single_symbol',
  accountModel: 'single_asset_cash_long_v1', positionMode: 'long_only', maxLeverage: 1,
  decisionTiming: 'bar_close', activationTiming: 'next_bar', marketFill: 'next_bar_open', noLookahead: true,
  orderTypes: ['market', 'limit'], timeInForce: ['NEXT_BAR'], maxIntentsPerBar: 1,
  sizingUnit: 'base_qty', amountAlias: 'base_qty', sizingModes: ['base_qty', 'allocation_pct'],
  allocationPctAtFill: true, lotSizeRounding: 'floor', dynamicSizing: true, supportsAdd: true,
  supportsPartialClose: true, supportsFullClose: true, supportsCancel: false, supportsPartialFill: false,
  oversizeClosePolicy: 'reject', insufficientCashPolicy: 'reject', scriptPriceRole: 'limit_constraint',
  arbitraryFillPrice: false, limitFillModel: 'next_bar_ohlc_touch_price_improvement_v1',
  marketSlippageModel: 'adverse_ratio_v1', limitPriceImprovement: true, limitSlippage: false,
  ledgerVersion: 'research_order_fill_v1', authoritativeLedger: ['orders', 'fills', 'account_points'],
  legacyTradesProjection: true, sandboxMode: 'in_process_legacy', isolated: false, reason: '', contractHash
}

export const sourceCode = `"""LOCAL SYNTHETIC QA ONLY — never execute this strategy."""
def on_init(ctx):
    ctx.period = ctx.param('vol_ratio_period', 20.0, min=2, max=100, step=2)
    ctx.threshold = ctx.param('vol_ratio_threshold', 1.1, min=0.1, max=5, step=0.1)
    ctx.weight = ctx.param('allocation_pct', 0.95, min=0, max=1, step=0.01)
    ctx.untouched = ctx.param( 'untouched' ,  20.0 , min=2, max=100, step=2 )

def on_bar(ctx, bar):
    pass
`
export const params = [
  { name: 'vol_ratio_period', type: 'integer', default: 20, min: 2, max: 100, step: 2 },
  { name: 'vol_ratio_threshold', type: 'number', default: 1.1, min: 0.1, max: 5, step: 0.1 },
  { name: 'allocation_pct', type: 'percent', default: 0.95, min: 0, max: 1, step: 0.01 },
  { name: 'untouched', type: 'integer', default: 20, min: 2, max: 100, step: 2 }
]
export const sources = [7, 8, 9].map(id => ({
  id, name: id === 7 ? 'QA 当前 A · 600875' : id === 8 ? 'QA 同标的另一份策略 · 600875' : 'QA 源码校验失败 B · 688002',
  asset_type: 'script', market: 'CNStock', market_category: 'CNStock', symbol: id === 9 ? '688002' : '600875',
  timeframe: '1D', code: sourceCode, code_hidden: false, template_key: '', param_schema: {},
  metadata: { last_run_config: { market_category: 'CNStock', symbol: id === 7 ? '600875' : '688002', initial_capital: 12345, timeframe: '1D' } },
  updated_at: '2026-09-22T09:00:00+08:00'
}))
export function compiled (source) {
  return {
    contractHash, capability, sourceRevision: { codeHash: 'b'.repeat(64), updatedAt: source.updated_at },
    manifest: { strategyType: 'cta', runnable: true, capability, primaryFrequency: '1D',
      universe: { instruments: [{ market: source.market, symbol: source.symbol }] } },
    param_schema: { params }, backtestRangePolicy: null
  }
}
export function result (symbol, pct, withCapital = true) {
  return {
    resultStatus: 'completed_trades', totalReturn: pct, maxDrawdown: 1.2, totalExecutions: 0,
    totalTrades: 0, winRate: 0, sharpeRatio: 0.2, benchmarkStatus: 'unavailable',
    ...(withCapital ? { initialCapital: 50000 } : {}),
    equityCurve: [{ time: '2025-01-02', value: 50000 }, { time: '2025-03-31', value: 50000 * (1 + pct / 100) }],
    executions: [], closedTrades: [], orderLedger: [], audit: { passed: true },
    attribution: { symbols: [{ symbol, industry: '合成验收', realizedProfit: 0, unrealizedProfit: 0, commission: 0, netContribution: 0 }] }
  }
}
const run = (id, symbol, title, extra = {}) => ({
  id, strategy_name: title, symbol, market: 'CNStock', timeframe: '1D',
  source_id: 7, status: 'success', result_status: 'completed_trades', strategy_version: `QA-version-${id}`,
  initial_capital: 50000, start_date: '2025-01-01', end_date: '2025-03-31', created_at: `2026-09-22T09:00:00+08:00`,
  total_return: id === 202 ? 22 : 11, params: { vol_ratio_period: 20, vol_ratio_threshold: 1.1 },
  result: result(symbol, id === 202 ? 22 : 11), ...extra
})
export const runs = [
  run(99, '688002', 'QA 历史 B · 688002'),
  run(100, '688003', 'QA 资金与版本缺失', { initial_capital: null, strategy_version: null, start_date: null, end_date: null, result: result('688003', 12, false) }),
  run(101, '688004', 'QA 详情读取失败'),
  run(102, '688002', 'QA 显式应用后编译失败', { source_id: 9 }),
  run(103, '688005', 'QA 确实无结果', { result: {} }),
  run(104, '688006', 'QA 真实零资金', { initial_capital: 0, result: { ...result('688006', 0, false), initialCapital: 0 } }),
  run(201, '688201', 'QA 先选 A · 延迟到达'),
  run(202, '688202', 'QA 后选 B · 立即返回'),
  run(301, '688301', 'QA 离开页面前所选行')
]
export const fakeUser = { id: 1, username: 'SYNTHETIC_LOCAL_QA', nickname: '本地合成验收', role: { id: 'admin', permissions: ['dashboard'] }, roles: [{ id: 'admin', permissionList: ['dashboard'] }], permissions: ['dashboard'], avatar: '', is_demo: false, must_change_initial_password: false }
export const fakeBrand = { app_name: 'QuantDinger · 本地合成验收', app_version: 'research-lab-local-QA', copyright: '仅本地合成数据', logos: { light: '', dark: '', collapsed: '', favicon: '' }, contact: { email: '', support_url: '', feature_request_url: '', live_chat_url: '' }, social_accounts: [], legal: { user_agreement_url: '', privacy_policy_url: '' }, mobile_app: { latest_version: '', download_url: '' } }

export const indicatorCode = 'def qa_indicator(ctx):\n    return ctx.close'
export const indicators = [
  {
    id: 12, name: 'QA 指标 A', code: indicatorCode, description: '仅本地合成数据',
    market: 'CNStock', symbol: '600875', timeframe: '1D', code_hidden: false
  },
  {
    id: 13, name: 'QA 指标 B', code: 'def qa_indicator_b(ctx):\n    return ctx.open',
    description: '同标的的第二份合成指标，不可替代 A',
    market: 'CNStock', symbol: '600875', timeframe: '1D', code_hidden: false
  }
]
