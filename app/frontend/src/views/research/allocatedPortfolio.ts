import { checkedPlan, drawdown, ensure, ReportCheckError, validDay, type Catalog } from './resultLibrary'

interface CostCase {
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

export interface AllocationReport {
  version: number
  capital: number
  etf_limit: number
  stock_limit: number
  source: string
  assumptions: string
  limitations: string
  periods: { label: string; dates: string[]; scenarios: CostCase[] }[]
}

const titled = (s: string) => typeof s === 'string' && !!s.trim()
const sameAmount = (x: number, y: number) => Math.abs(x - y) < .005

function checkCase(s: CostCase, dates: string[]) {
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

export async function allocatedPortfolio(catalog: Catalog, signal: AbortSignal) {
  if (catalog.allocation === undefined) throw new ReportCheckError('本站尚未发布 21 万 ETF 与 9 万个股的测算。')
  const report = await checkedPlan('allocation', catalog.allocation, signal) as AllocationReport
  ensure(report.version === 1 && report.capital === 300000 && report.etf_limit === 210000
    && report.stock_limit === 90000 && [report.source, report.assumptions, report.limitations].every(titled), '资金上限和测算说明')
  ensure(Array.isArray(report.periods) && report.periods.length === 2, '历史时段')
  const labels = report.periods[0].scenarios.map(s => s.label)
  ensure(labels.length > 0 && labels.every(titled) && new Set(labels).size === labels.length, '测算情景')
  for (const { label, dates, scenarios } of report.periods) {
    ensure(titled(label) && Array.isArray(dates) && dates.length > 0 && dates.length < 10000
      && dates.every((d, i) => validDay(d) && (!i || dates[i - 1] < d)), '交易日期')
    ensure(Array.isArray(scenarios) && scenarios.length === labels.length
      && scenarios.every((s, i) => s.label === labels[i]), '两期情景')
    for (const s of scenarios) checkCase(s, dates)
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
