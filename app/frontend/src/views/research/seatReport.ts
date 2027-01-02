import { checkCase, type CostCase } from './allocatedPortfolio'
import { books, etfReport, type Book, type EtfReport, type Trial } from './etfReport'
import { checkedPlan, ensure, ReportCheckError, type Catalog } from './resultLibrary'

export const methods = {
  fixed: '原顺序持有', rank: '只排序', wait: '排序等空位', direct: '原顺序换仓',
  switch: '排序择弱换仓', active: '积极换仓', combined: '到期近等、远换',
}
export const conditions = { standard: '标准费用', slip: 'ETF 滑点加倍', lag: '候选晚买一天', both: '两项叠加' }
export type Method = keyof typeof methods
export type Condition = keyof typeof conditions
export const methodKeys = Object.keys(methods) as Method[]
export const conditionKeys = Object.keys(conditions) as Condition[]
export const bookKeys = Object.keys(books) as Book[]

interface OrderInfo {
  first: number; prior: number; same: number; cash: number; mature: number
  big_first: number; big_prior: number; big_same: number; big_cash: number; big_late: number
  swaps: number; waits: number; swap_buys: number; wait_buys: number; failed: number; pending: number
  reserve: number; volume: number; commission: number; slippage: number; stock_cost: number
  stock_locked: number; stock_open: number; locked_gain: number
}

export interface SeatTrial {
  result: CostCase & { label: Method }
  info: OrderInfo
  impact: Trial['impact']
  ranked: Trial['impact']
}

export interface SeatReport {
  version: number; reference: string; dates: string[]; eligible: string
  books: Record<Book, Record<Condition, SeatTrial[]>>
  single: {
    count: number; filled: number; better: number; lower: number; both: number
    median: number; worst: number; best: number
    cases: { day: string; filled: boolean; delta: number; dd: number; drop: number }[]
  }
}

const counts = (...xs: number[]) => xs.every(n => Number.isSafeInteger(n) && n >= 0)
const buys = (i: OrderInfo) => i.first + i.swap_buys + i.wait_buys

function checkChange(trial: SeatTrial, ref: SeatTrial, key: 'impact' | 'ranked') {
  const m = trial[key]
  ensure(counts(m.added, m.displaced) && buys(trial.info) - m.added === buys(ref.info) - m.displaced
    && buys(trial.info) >= m.added && [m.common, m.added_net, m.displaced_net].every(Number.isFinite)
    && (m.added > 0 || m.added_net === 0) && (m.displaced > 0 || m.displaced_net === 0)
    && (trial !== ref || Object.values(m).every(n => n === 0))
    && Math.abs(trial.result.etf_gain - ref.result.etf_gain - m.common - m.added_net + m.displaced_net) < .016,
  '席位盈亏归因')
}

function checkSingle({ single: s, dates, books: b }: SeatReport) {
  const ref = b.base.standard[1].result
  const c = s.cases
  ensure(c.length === s.count && c.length > 0
    && c.every((x, i) => typeof x.filled === 'boolean' && dates.includes(x.day) && (!i || x.day > c[i-1].day)
      && [x.delta, x.drop, x.dd].every(Number.isFinite) && x.drop >= 0 && x.dd >= 0 && x.dd < 1), '单次换仓记录')
  const sorted = c.map(x => x.delta).sort((x, y) => x - y)
  const mid = (sorted.length - 1) / 2
  ensure(s.filled === c.filter(x => x.filled).length && s.better === c.filter(x => x.delta > 0).length
    && s.lower === c.filter(x => x.dd < ref.dd).length && s.both === c.filter(x => x.delta > 0 && x.dd < ref.dd).length
    && s.worst === sorted[0] && s.best === sorted[sorted.length - 1]
    && Math.abs(s.median - (sorted[Math.floor(mid)] + sorted[Math.ceil(mid)]) / 2) < .00501, '单次换仓汇总')
}

export function validateSeats(doc: SeatReport, reference: string, anchor: EtfReport) {
  ensure(doc.version === 1 && doc.reference === reference && doc.eligible === anchor.eligible
    && doc.dates.length === anchor.dates.length && doc.dates.every((v, i) => v === anchor.dates[i]), '席位研究版本与日期')
  for (const book of bookKeys) {
    const entries = doc.books[book]
    const source = anchor.books[book]
    const s = source.waves[1].signals
    for (const cost of conditionKeys) {
      const high = cost === 'slip' || cost === 'both'
      const fixed = source.trials[high ? 'slip' : 'standard'][0]
      const rows = entries[cost]
      ensure(rows.length === methodKeys.length && JSON.stringify(rows[0].result) === JSON.stringify(fixed.result)
        && rows[0].info.reserve === fixed.info.reserve && rows[0].info.first === fixed.info.buys, '席位研究基准')
      rows.forEach((trial, n) => {
        const { result: r, info: i } = trial
        checkCase(r, doc.dates)
        ensure(r.label === methodKeys[n] && r.overhead === fixed.result.overhead && r.time_cost === fixed.result.time_cost
          && counts(i.first, i.prior, i.same, i.cash, i.mature, i.big_first, i.big_prior, i.big_same, i.big_cash, i.big_late)
          && i.first + i.prior + i.same + i.cash === s.total && i.mature === s.mature
          && i.big_first + i.big_prior + i.big_same + i.big_cash === s.big && i.big_first <= i.first
          && i.big_prior <= i.prior && i.big_same <= i.same && i.big_cash <= i.cash
          && i.big_late <= Math.min(i.big_prior, i.swap_buys + i.wait_buys), '席位竞争统计')
        ensure(counts(i.swaps, i.waits, i.swap_buys, i.wait_buys, i.failed, i.pending, i.stock_open, i.stock_locked)
          && i.swaps + i.waits === i.swap_buys + i.wait_buys + i.failed + i.pending
          && i.swaps + i.waits <= i.prior && i.swaps >= i.swap_buys && i.waits >= i.wait_buys && i.pending <= 1
          && i.stock_locked <= i.stock_open && i.stock_open <= 3 && (i.stock_locked > 0 || i.locked_gain === 0)
          && r.trades_etf >= i.swaps && buys(i) >= r.trades_etf && buys(i) - r.trades_etf <= 3
          && (!i.waits || ['wait', 'combined'].includes(r.label))
          && (!i.swaps || ['direct', 'switch', 'active', 'combined'].includes(r.label)), '席位订单')
        ensure([i.reserve, i.locked_gain].every(Number.isFinite) && i.reserve <= r.net
          && [i.volume, i.commission, i.slippage, i.stock_cost].every(x => Number.isFinite(x) && x >= 0)
          && Math.abs(i.slippage - i.volume * (high ? .001 : .0005)) <= .00501
          && Math.abs(r.frictions - i.commission - i.slippage - i.stock_cost) < .01501
          && (book === 'base' || !(r.trades_stock || r.stock_gain || i.stock_open || i.stock_cost)), '席位成本')
        checkChange(trial, rows[0], 'impact')
        checkChange(trial, rows[1], 'ranked')
      })
    }
    const i = entries.standard[0].info
    ensure(i.big_first === s.bought && i.big_prior + i.big_same === s.slots && i.big_cash === s.cash
      && JSON.stringify(entries.standard.slice(0, 2)) === JSON.stringify(entries.lag.slice(0, 2))
      && JSON.stringify(entries.slip.slice(0, 2)) === JSON.stringify(entries.both.slice(0, 2)), '原始信号与延时范围')
  }
  checkSingle(doc)
  return doc
}

export async function seatReport(catalog: Catalog, signal: AbortSignal) {
  if (!catalog.seats || !catalog.etf) throw new ReportCheckError('本站尚未发布 ETF 席位研究。')
  const [doc, anchor] = await Promise.all([checkedPlan('seats', catalog.seats, signal), etfReport(catalog, signal)])
  return validateSeats(doc as SeatReport, catalog.etf, anchor)
}

// The largest loss in yuan may come from a later, higher equity peak.
export function cashFall(curve: number[]) {
  let high = 30000000, highIndex = -1, peak = -1, low = -1, worst = 0
  curve.forEach((value, i) => {
    const fen = Math.round(value * 100)
    if (fen > high) {
      high = fen
      highIndex = i
    }
    if (high - fen > worst) {
      worst = high - fen
      peak = highIndex
      low = i
    }
  })
  return { amount: worst / 100, peak, low }
}

export function compare(x: CostCase, y: CostCase) {
  const net = Math.round(x.net * 100 - y.net * 100) / 100
  const dd = (x.dd - y.dd) * 100
  const drop = Math.round(x.drop * 100 - y.drop * 100) / 100
  return { net, dd, drop, both: net > 0 && dd < 0, lessCashLoss: cashFall(x.curve).amount < cashFall(y.curve).amount }
}

export function outcomes(report: SeatReport, rule: Method, ref: 'fixed' | 'rank') {
  return bookKeys.flatMap(book => conditionKeys.map(cost => {
    const rows = report.books[book][cost]
    return { book, cost, ...compare(rows[methodKeys.indexOf(rule)].result, rows[methodKeys.indexOf(ref)].result) }
  }))
}

export function seatCsv(dates: string[], x: SeatTrial['result'], ref: SeatTrial['result']) {
  const header = ['日期', methods[x.label] + '净值（元）', '对照·' + methods[ref.label] + '净值（元）', '累计差额（元）',
    '所选回撤（%）', '对照回撤（%）', '所选距前高（元）', '对照距前高（元）'].join(',')
  const rows = [header, '期初,300000.00,300000.00,0.00,0.0000,0.0000,0.00,0.00']
  let peak = 300000, high = peak
  dates.forEach((day, i) => {
    const a = x.curve[i], b = ref.curve[i]
    peak = Math.max(peak, a)
    high = Math.max(high, b)
    rows.push([day, a.toFixed(2), b.toFixed(2), (a-b).toFixed(2),
      (100*(1-a/peak)).toFixed(4), (100*(1-b/high)).toFixed(4), (peak-a).toFixed(2), (high-b).toFixed(2)].join(','))
  })
  return '\uFEFF' + rows.join('\r\n') + '\r\n'
}
