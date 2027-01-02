import { checkCase, type CostCase } from './allocatedPortfolio'
import { books, type Book } from './etfReport'
import { checkedPlan, ensure, gain, ReportCheckError, type Catalog } from './resultLibrary'
import { bookKeys, seatReport, type SeatReport } from './seatReport'

export const environments = { standard: '标准费用', slip: 'ETF 滑点加倍', late: 'ETF 首次申请晚一天', both: 'ETF 晚一天且滑点加倍' }
export type Environment = keyof typeof environments
export const modes = Object.keys(environments) as Environment[]
export const actions = [
  { bit: 1, title: '等突破', note: '5 日内收盘突破前 20 日收盘高点才申请' },
  { bit: 2, title: '强者先买', note: '同日新单按 20 日涨幅排队' },
  { bit: 4, title: '保护利润', note: '曾涨 10% 后回落 5%，下一开盘卖' },
  { bit: 8, title: '等空位', note: '满仓且 3 日内有到期，留一笔重试' },
] as const

interface Info {
  attempts: number; expired: number; pending: number; deferred: number; buys: number
  retries: number; retry_buys: number; retry_pending: number; protected: number
  capital_days: number; volume: number; commission: number; slippage: number
  stock_cost: number; stock_open: number; stock_locked: number; locked_gain: number; reserve: number
}
export interface Path { result: CostCase; info: Info }
export interface DriverReport {
  version: number; reference: string; dates: string[]; eligible: string; signals: number
  books: Record<Book, Record<Environment, Path[]>>
}

function checkPath(entry: Path, mask: number, doc: DriverReport, book: Book, mode: Environment, sessions: number) {
  const { result: r, info: i } = entry
  checkCase(r, doc.dates)
  ensure(r.label === 'd' + String(mask).padStart(2, '0') && r.overhead === 5400 && r.time_cost === 4800, '方案和成本')
  ensure([i.attempts, i.deferred, i.expired, i.pending, i.buys, i.retries, i.retry_buys, i.retry_pending,
    i.protected, i.stock_locked, i.stock_open].every(v => Number.isSafeInteger(v) && v >= 0)
    && i.attempts + i.expired + i.pending === doc.signals && i.deferred <= i.attempts
    && ((mask & 1) !== 0 || i.expired + i.deferred === 0)
    && r.trades_etf <= i.buys && i.buys <= Math.min(i.attempts, r.trades_etf + 3)
    && i.protected <= r.trades_etf && ((mask & 4) !== 0 || !i.protected)
    && ((mask & 8) !== 0 || !i.retries) && i.retry_pending <= 1 && i.retry_buys <= i.buys
    && i.retry_buys + i.retry_pending <= i.retries && i.retries <= i.attempts - i.buys + i.retry_buys, 'ETF 申请与成交')
  const slip = mode === 'slip' || mode === 'both' ? .001 : .0005
  ensure([i.capital_days, i.volume, i.commission, i.slippage, i.stock_cost].every(n => Number.isFinite(n) && n >= 0)
    && i.capital_days <= (book === 'etf30' ? 300000 : 210000) * sessions && (i.capital_days > 0) === (i.buys > 0)
    && i.stock_locked <= i.stock_open && i.stock_open <= 3 && Number.isFinite(i.locked_gain) && (i.stock_locked > 0 || !i.locked_gain)
    && (book === 'base' || !(r.stock_gain || r.trades_stock || i.stock_open || i.stock_cost))
    && Number.isFinite(i.reserve) && i.reserve <= r.net && Math.abs(i.slippage - i.volume * slip) <= .00501
    && Math.abs(r.frictions - i.commission - i.slippage - i.stock_cost) <= .01501, '交易费用和资金占用')
}

export function validateDrivers(doc: DriverReport, digest: string, seats: SeatReport) {
  ensure(doc?.version === 1 && doc.reference === digest && doc.signals === 135 && doc.eligible === seats.eligible
    && Array.isArray(doc.dates) && doc.dates.length === seats.dates.length && doc.dates.includes(doc.eligible)
    && doc.dates.every((d, i) => d === seats.dates[i]) && !!doc.books, 'ETF 历史来源')
  const sessions = doc.dates.length - doc.dates.indexOf(doc.eligible)
  const clocks = new Map<string, string>()
  for (const book of bookKeys) {
    for (const mode of modes) {
      const group = doc.books[book]?.[mode]
      ensure(Array.isArray(group) && group.length === 16, '16 种规则组合')
      group.forEach((path, mask) => {
        checkPath(path, mask, doc, book, mode, sessions)
        const info = path.info
        const key = String(mode === 'late' || mode === 'both') + (mask & 1)
        const clock = [info.attempts, info.expired, info.pending, info.deferred].join(',')
        ensure(!clocks.has(key) || clock === clocks.get(key), '申请时间')
        clocks.set(key, clock)
        const index = [0, 2, 10].indexOf(mask)
        if (index >= 0 && (mode === 'standard' || mode === 'slip')) {
          const reference = seats.books[book][mode][index]
          const r = path.result, ref = reference.result
          ensure(r.net === ref.net && r.curve.every((v, i) => v === ref.curve[i])
            && r.etf_gain === ref.etf_gain && r.stock_gain === ref.stock_gain
            && info.reserve === reference.info.reserve, '原席位方案')
        }
      })
    }
  }
  return doc
}

export async function driverReport(catalog: Catalog, signal: AbortSignal) {
  if (!catalog.drivers || !catalog.seats) throw new ReportCheckError('本站还没有发布 ETF 收益拆解。')
  const [doc, seats] = await Promise.all([checkedPlan('drivers', catalog.drivers, signal), seatReport(catalog, signal)])
  return validateDrivers(doc as DriverReport, catalog.seats, seats)
}

export const title = (mask: number) => mask === 12 ? '等空位＋保护利润' : actions.filter(a => mask & a.bit).map(a => a.title).join('＋') || '原规则'
// Compare the same cent amounts that appear in the account and CSV.
const fen = (n: number) => Math.sign(n) * Math.round(Math.abs(n) * 100)
const gap = (a: number, b: number) => (fen(a) - fen(b)) / 100
export function difference(path: Path, base: Path) {
  const x = path.result, y = base.result
  return {
    net: gap(x.net, y.net), dd: x.dd - y.dd,
    etf: gap(x.etf_gain, y.etf_gain), stock: gap(x.stock_gain, y.stock_gain),
    both: x.net > y.net && x.dd < y.dd,
  }
}

export function comparisons(doc: DriverReport, mask: number) {
  return bookKeys.flatMap(book => modes.map(mode => {
    const group = doc.books[book][mode]
    return { book, mode, ...difference(group[mask], group[0]) }
  }))
}

export function contributions(rows: Path[]) {
  return actions.map(a => {
    let paired = 0, net = 0, etf = 0, stock = 0
    for (let mask = 0; mask < 16; mask++) {
      if (mask & a.bit) continue
      const effect = difference(rows[mask | a.bit], rows[mask])
      if (effect.both) paired++
      // k! * (3 - k)! orders have exactly these k earlier switches.
      const size = actions.filter(x => mask & x.bit).length
      const weight = (size === 0 || size === 3 ? 6 : 2) / 24
      net += effect.net * weight
      etf += effect.etf * weight
      stock += effect.stock * weight
    }
    return { ...a, paired, net, etf, stock, single: difference(rows[a.bit], rows[0]) }
  })
}

export function months(dates: string[], x: CostCase, base: CostCase) {
  const deltas = new Map<string, number>()
  let prior = 0
  dates.forEach((date, i) => {
    const month = date.slice(0, 7)
    const now = fen(x.curve[i]) - fen(base.curve[i])
    deltas.set(month, (deltas.get(month) ?? 0) + now - prior)
    prior = now
  })
  const values = Array.from(deltas, ([month, v]) => ({ month, value: v / 100 }))
  const largest = values.reduce((a, b) => b.value > a.value ? b : a)
  const annual = (y: string) => values.reduce((s, p) => s + (p.month.startsWith(y) ? fen(p.value) : 0), 0) / 100
  return { values, largest, excluding: (prior - fen(largest.value)) / 100, a: annual('2025'), b: annual('2026'),
    behind: values.filter(p => p.value < 0).length }
}

export const points = (delta: number) => gain(delta * 100)
export const efficiency = (p: Path) => p.info.capital_days ? 200000 * p.result.etf_gain / p.info.capital_days : null

export function driverCsv(doc: DriverReport) {
  const lines = ['账户,执行情景,编号,规则,全期净盈亏（元）,最大回撤率（%）,较原规则盈亏差（元）,回撤率差（百分点）,ETF净贡献,个股净贡献,交易成本,个人成本,预留期末卖出费后净盈亏,ETF买入数,保护退出数,重试成交数,ETF成本元日,2025年差额,2026年差额,最大贡献月,该月差额,其余月份合计']
  for (const book of bookKeys) {
    for (const mode of modes) {
      const rows = doc.books[book][mode]
      rows.forEach((path, mask) => {
        const { result: r, info: i } = path
        const diff = difference(path, rows[0])
        const month = months(doc.dates, r, rows[0].result)
        lines.push([books[book], environments[mode], mask, title(mask), r.net.toFixed(2), (100 * r.dd).toFixed(6),
          diff.net.toFixed(2), (100 * diff.dd).toFixed(6), r.etf_gain.toFixed(2), r.stock_gain.toFixed(2),
          r.frictions.toFixed(2), r.overhead + r.time_cost, i.reserve.toFixed(2), i.buys, i.protected,
          i.retry_buys, i.capital_days.toFixed(2), month.a.toFixed(2), month.b.toFixed(2),
          month.largest.value > 0 ? month.largest.month : '', month.largest.value.toFixed(2), month.excluding.toFixed(2)].join(','))
      })
    }
  }
  return '\uFEFF' + lines.join('\r\n') + '\r\n'
}
