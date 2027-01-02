import { allocatedPortfolio, checkCase, type AllocationPeriod, type CostCase } from './allocatedPortfolio'
import { checkedPlan, ensure, ReportCheckError, type Catalog } from './resultLibrary'

export const books = { base: 'ETF 21 万＋个股 9 万', etf21: 'ETF 21 万＋现金 9 万', etf30: '纯 ETF 30 万' }
export const rules = {
  fixed: '固定 20 日', weak: '转弱就卖', trail: '回落止盈', extend: '强势延长', combined: '转弱卖＋强势延长',
}
export const costs = { standard: '标准费用', slip: 'ETF 滑点加倍', delay: '信号卖出晚一天' }
export type Book = keyof typeof books
export type Rule = keyof typeof rules
export type Stress = keyof typeof costs

export interface WindowSummary {
  total: number; big: number; full: number; partial: number; denied: number; silent: number
  capture: number | null; neutral: number | null
}
export interface Wave {
  threshold: number
  windows: WindowSummary[]
  signals: { total: number; mature: number; big: number; bought: number; slots: number; cash: number; net: number }
}
interface Peak {
  n: number; positive: number; reversed: number; peak: number; kept: number; back: number; loss: number; net: number
}
export interface Profits {
  all: Peak; groups: Record<'big' | 'faded' | 'other', Peak>; open: number; marked: number
  turn: { n: number; better: number; worse: number; peak: number; signal: number; next: number; final: number; difference: number }
}
export interface Trial {
  result: CostCase & { label: Rule }
  info: { buys: number; extended: number; signals: number; reserve: number; top: number }
  impact: { added: number; added_net: number; displaced: number; displaced_net: number; common: number }
}
export interface EtfBook {
  waves: Wave[]
  profits: Profits
  trials: Record<Stress, Trial[]>
}
export interface EtfReport {
  version: number; reference: string; dates: string[]; eligible: string
  books: Record<Book, EtfBook>
}

const counts = (...ns: number[]) => ns.every(x => Number.isSafeInteger(x) && x >= 0)
const near = (x: number, y: number, tolerance = .011) => Math.abs(x - y) < tolerance

function checkWaves(waves: Wave[], sessions: number, ref: Wave[]) {
  ensure(waves.length === 3, '行情分组')
  waves.forEach(({ windows, signals: s, threshold }, i) => {
    ensure(threshold === [8, 10, 15][i] && windows.length === 20, '涨幅与起点')
    const r = ref[i].signals
    ensure(counts(s.total, s.mature, s.big, s.bought, s.slots, s.cash) && Number.isFinite(s.net)
      && s.total >= s.mature && s.mature >= s.big && s.big === s.bought + s.slots + s.cash
      && s.total === r.total && s.mature === r.mature && s.big === r.big
      && (s.bought > 0 || s.net === 0), '信号覆盖')
    windows.forEach((w, k) => {
      ensure(counts(w.big, w.full, w.partial, w.denied, w.silent)
        && w.total === 40 * Math.floor((sessions - k) / 20) && w.total >= w.big
        && w.big === w.full + w.partial + w.denied + w.silent && w.big === ref[i].windows[k].big
        && (w.big ? [w.capture, w.neutral].every(Number.isFinite) : w.capture === null && w.neutral === null), '行情覆盖')
    })
  })
}

function checkProfit(p: Profits, w: Wave, { result: baseline, info }: Trial) {
  const groups = [p.groups.big, p.groups.faded, p.groups.other]
  const { all, turn } = p
  for (const part of [all, ...groups]) {
    ensure(counts(part.n, part.positive, part.reversed) && part.n >= part.positive && part.positive >= part.reversed
      && [part.peak, part.back, part.kept, part.loss, part.net].every(Number.isFinite)
      && part.back >= 0 && part.kept >= 0 && part.loss <= 0
      && near(part.peak, part.kept + part.back) && near(part.net, part.kept + part.loss), '逐笔回吐')
  }
  for (const key of Object.keys(all) as (keyof Peak)[]) {
    ensure(near(all[key], groups.reduce((n, g) => n + g[key], 0), .021), '回吐合计')
  }
  ensure(counts(p.open) && Number.isFinite(p.marked) && all.n === baseline.trades_etf
    && all.n + p.open === info.buys && near(all.net + p.marked, baseline.etf_gain)
    && p.groups.big.n === w.signals.bought && p.groups.big.net === w.signals.net, 'ETF 总额')
  ensure(counts(turn.n, turn.better, turn.worse) && turn.n <= all.positive && turn.better + turn.worse <= turn.n
    && [turn.peak, turn.signal, turn.next, turn.final, turn.difference].every(Number.isFinite)
    && turn.peak >= Math.max(turn.signal, 0) && near(turn.next - turn.final, turn.difference), '转弱对照')
}

function checkTrials(data: EtfBook, book: Book, dates: string[], ref: CostCase) {
  for (const stress of Object.keys(costs) as Stress[]) {
    const rows = data.trials[stress]
    ensure(rows.length === 5, '卖出情景')
    const fixed = rows[0]
    rows.forEach(({ result: r, info: t, impact: a }, i) => {
      checkCase(r, dates)
      ensure(r.label === Object.keys(rules)[i] && r.overhead === ref.overhead && r.time_cost === ref.time_cost
        && (book === 'base' || (r.stock_gain === 0 && r.trades_stock === 0)), '资金与费用')
      ensure(counts(t.buys, t.extended, t.signals, a.added, a.displaced)
        && t.buys >= r.trades_etf && t.buys - r.trades_etf <= 3 && t.extended <= t.buys && t.signals <= r.trades_etf
        && t.reserve <= r.net && [t.top, t.reserve, a.added_net, a.displaced_net, a.common].every(Number.isFinite)
        && t.buys - a.added >= 0 && t.buys - a.added === fixed.info.buys - a.displaced
        && near(r.etf_gain - fixed.result.etf_gain, a.common + a.added_net - a.displaced_net, .016), '换仓差额')
    })
    if (stress !== 'slip') {
      const r = fixed.result
      ensure(r.net === ref.net && r.trades_etf === ref.trades_etf && r.trades_stock === ref.trades_stock
        && r.curve.every((v, i) => v === ref.curve[i])
        && (['gross', 'frictions', 'etf_gain', 'stock_gain'] as const).every(k => near(r[k], ref[k], .005001)), '固定 20 日基准')
    }
  }
}

export function validateEtf(doc: EtfReport, reference: string, recent: AllocationPeriod) {
  const { dates } = doc
  ensure(doc.version === 1 && doc.reference === reference && !!recent.comparison
    && dates.length === recent.dates.length && dates.every((v, i) => v === recent.dates[i]), 'ETF 版本与日期')
  const first = dates.indexOf(doc.eligible)
  ensure(first >= 0 && dates.length - first >= 39, '可测区间')
  for (const key of Object.keys(books) as Book[]) {
    const data = doc.books[key]
    checkWaves(data.waves, dates.length - first, doc.books.base.waves)
    checkTrials(data, key, dates, key === 'base' ? recent.scenarios[0] : recent.comparison[key][0])
    checkProfit(data.profits, data.waves[1], data.trials.standard[0])
  }
  return doc
}

export async function etfReport(catalog: Catalog, signal: AbortSignal) {
  if (!catalog.etf || !catalog.allocation) throw new ReportCheckError('本站尚未发布 ETF 退出研究。')
  const [doc, reference] = await Promise.all([
    checkedPlan('etf', catalog.etf, signal), allocatedPortfolio(catalog, signal),
  ])
  return validateEtf(doc as EtfReport, catalog.allocation, reference.periods[0])
}

// Keep the original portfolio path. This is a contribution check, not a re-trade.
export function differences(dates: string[], selected: number[], fixed: number[]) {
  const years = new Map<string, number>(), months = new Map<string, number>()
  let previous = 0
  dates.forEach((day, i) => {
    const current = Math.round((selected[i] - fixed[i]) * 100)
    for (const [map, k] of [[years, day.slice(0, 4)], [months, day.slice(0, 7)]] as const) {
      map.set(k, (map.get(k) ?? 0) + current - previous)
    }
    previous = current
  })
  const [best, contribution] = [...months].sort((a, b) => b[1] - a[1])[0]
  return { years: [...years].map(([year, n]) => ({ year, value: n / 100 })), best,
    contribution: contribution / 100, without: (previous - contribution) / 100 }
}
