import { checkedPlan, drawdown, ensure, ReportCheckError, validDay, type Catalog } from './resultLibrary'

export interface CostCase {
  label: string
  curve: number[]
  gross: number
  frictions: number
  overhead: number
  time_cost: number
  net: number
  dd: number
  drop: number
  etf_gain: number
  stock_gain: number
  trades_etf: number
  trades_stock: number
}

export const costLabels = ['全成本', '每月千元成本', '预留期末卖出费', '限制成长'] as const

export interface AllocationComparison {
  etf21: CostCase[]
  etf30: CostCase[]
  retry: CostCase
  both: CostCase
  impact: {
    actions: number; limits: number; marked: number; sold: number
    added: number; added_net: number; displaced: number; displaced_net: number
  }
}

export interface AllocationPeriod {
  label: string
  dates: string[]
  scenarios: CostCase[]
  comparison?: AllocationComparison
}

export interface AllocationReport {
  version: number
  capital: number
  etf_limit: number
  stock_limit: number
  source: string
  assumptions: string
  limitations: string
  periods: AllocationPeriod[]
}

const titled = (s: string) => typeof s === 'string' && !!s.trim()
const sameAmount = (x: number, y: number) => Math.abs(x - y) < .005

export function checkCase(s: CostCase, dates: string[]) {
  ensure([s.trades_etf, s.trades_stock].every(n => Number.isSafeInteger(n) && n >= 0), '交易笔数')
  ensure([s.gross, s.stock_gain, s.etf_gain, s.net].every(Number.isFinite)
    && [s.frictions, s.overhead, s.time_cost, s.dd, s.drop].every(v => Number.isFinite(v) && v >= 0), '盈亏和费用')
  ensure(sameAmount(s.gross - s.frictions, s.stock_gain + s.etf_gain)
    && sameAmount(s.gross - s.frictions - s.overhead - s.time_cost, s.net), '组合盈亏拆解')
  ensure(Array.isArray(s.curve) && s.curve.length === dates.length
    && s.curve.every(v => Number.isFinite(v) && v > 0)
    && sameAmount(s.curve[dates.length - 1] - 300000, s.net), '逐日净值')
  const { dd, drop } = drawdown(s.curve, dates)
  ensure(Math.abs(dd - s.dd) < 1e-7 && sameAmount(drop, s.drop), '最大回撤')
}

function checkComparison({ comparison, dates, scenarios }: AllocationPeriod) {
  const mixed = new Map(scenarios.map(s => [s.label, s]))
  const base = mixed.get('全成本'), resolved = mixed.get('除权核清假设')
  ensure(!!comparison && !!base && scenarios[0] === base && !!resolved && costLabels.every(label => mixed.has(label)), '对照情景')
  const { etf21, etf30, both, retry, impact } = comparison
  const checkCosts = (s: CostCase, reference: CostCase) =>
    ensure(s.overhead === reference.overhead && s.time_cost === reference.time_cost, '对照开支')
  for (const group of [etf21, etf30]) {
    ensure(Array.isArray(group) && group.length === costLabels.length
      && group.every((s, i) => s?.label === costLabels[i]), '纯 ETF 情景')
    for (const s of group) {
      checkCase(s, dates)
      checkCosts(s, mixed.get(s.label)!)
      ensure(s.stock_gain === 0 && s.trades_stock === 0, '纯 ETF 个股归因')
    }
    const [standard, expensive, provision] = group
    ensure(standard.trades_etf === expensive.trades_etf && standard.trades_etf === provision.trades_etf
      && standard.gross === expensive.gross && standard.frictions === expensive.frictions
      && provision.curve.slice(0, -1).every((v, i) => v === standard.curve[i])
      && provision.net <= standard.net, '纯 ETF 成本情景')
  }
  ensure(retry?.label === '仅跌停顺延' && both?.label === '核清除权并顺延', '退出情景')
  checkCosts(resolved, base)
  for (const s of [retry, both]) {
    checkCase(s, dates)
    checkCosts(s, base)
  }
  ensure(!!impact && [impact.actions, impact.limits, impact.added, impact.displaced]
    .every(n => Number.isSafeInteger(n) && n >= 0)
    && [impact.marked, impact.sold, impact.added_net, impact.displaced_net].every(Number.isFinite), '受阻笔数与盈亏')
  ensure((impact.actions + impact.limits > 0 || (impact.marked === 0 && impact.sold === 0))
    && (impact.added > 0 || impact.added_net === 0) && (impact.displaced > 0 || impact.displaced_net === 0)
    && sameAmount(both.stock_gain - base.stock_gain, impact.sold - impact.marked + impact.added_net - impact.displaced_net), '退出盈亏归因')
}

export async function allocatedPortfolio(catalog: Catalog, signal: AbortSignal) {
  if (catalog.allocation === undefined) throw new ReportCheckError('本站尚未发布 21 万 ETF 与 9 万个股的测算。')
  const report = await checkedPlan('allocation', catalog.allocation, signal) as AllocationReport
  ensure([1, 2].includes(report.version) && report.capital === 300000 && report.etf_limit === 210000
    && report.stock_limit === 90000 && [report.source, report.assumptions, report.limitations].every(titled), '资金上限和测算说明')
  ensure(Array.isArray(report.periods) && report.periods.length === 2, '历史时段')
  const labels = report.periods[0].scenarios.map(s => s.label)
  ensure(labels.length > 0 && labels.every(titled) && new Set(labels).size === labels.length, '测算情景')
  for (const period of report.periods) {
    const { label, dates, scenarios } = period
    ensure(titled(label) && Array.isArray(dates) && dates.length > 0 && dates.length < 10000
      && dates.every((d, i) => validDay(d) && (!i || dates[i - 1] < d)), '交易日期')
    ensure(Array.isArray(scenarios) && scenarios.length === labels.length
      && scenarios.every((s, i) => s.label === labels[i]), '两期情景')
    for (const s of scenarios) checkCase(s, dates)
    if (report.version === 2) checkComparison(period)
    else ensure(period.comparison === undefined, '对照版本')
  }
  const [recent, early] = report.periods
  ensure(early.label !== recent.label && early.dates[early.dates.length - 1] < recent.dates[0], '历史区间顺序')
  return report
}

export function curveCsv(dates: string[], curve: number[]) {
  const rows = ['日期,经济净值（元）,累计净盈亏（元）,距前高回撤（%）', '期初,300000.00,0.00,0.0000']
  let peak = 300000
  curve.forEach((value, i) => {
    peak = Math.max(peak, value)
    rows.push([dates[i], value.toFixed(2), (value - 300000).toFixed(2), (100 * (1 - value / peak)).toFixed(4)].join(','))
  })
  return '\uFEFF' + rows.join('\r\n') + '\r\n'
}
