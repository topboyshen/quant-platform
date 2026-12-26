import { overhead } from './personal'
import { archive } from './researchArchive'

export const keys = ['M', 'E', 'Mr', 'Er', 'Mc', 'Ec'] as const
export type Key = typeof keys[number]
export const labels = { M: '原动量', E: '原等权', Mr: '动量（控波）', Er: '等权（控波）', Mc: '同仓动量', Ec: '同仓等权' }
export const reasons = {
  nonpositive_spread: '累计净增未超过零',
  concentrated_years: '剔除领先最多的两年后净增未超过零',
  drawdown_stress: '动量回撤超过 15% 研究压力档',
}
export type Level = '1' | '2'
export type Peak = 'Mr' | 'Er' | 'M'
interface Parts {
  spread: number; selection: number; sizing: number; m_resize: number; e_resize: number; uncapped: number
}
interface Fees {
  commission_delta: number; slippage_delta: number; rounding_delta: number; gross: number
}
interface Book {
  net: number; commission: number; slippage: number; rounding: number
}
interface Account extends Book {
  end: number; receivable: number; vol: number; cagr: number; drawdown: number; drop: number; peak: string; trough: string
  worst_month: string; worst_return: number; loss_months: number; avg_exposure: number; annual_turnover: number
  max_planned_vol: number; scaled: number; rebalances: number; blocked: number; stale: number
  stress: { level: number; first: string | null }[]
}
export type Line = Parts & Record<Key, number>
interface Period extends Fees, Parts {
  books: Record<Key, Book & { gross: number }>
  securities: (Line & { code: string })[]
}
type Month = Line & Fees & {
  month: string; complete: boolean; through: string; m_end: number; e_end: number; m_factor: number; e_factor: number
}
type Window = Line & {
  start: string; through: string; blocked: boolean; m_gap: number; e_gap: number; m_end_draw: number; e_end_draw: number
  matched_paid: number; m_end_matched: number; e_end_matched: number; draw_spread: number
}
interface Windows {
  count: number; positive: number; median: number; clean_count: number; clean_positive: number; clean_median: number | null
  years: number; positive_years: number; remaining: number | null; removed: string[]; m_paid: number; e_paid: number
  m_kept: number; e_kept: number; median_gap_m: number; median_gap_e: number; median_paired: number
}
export interface Scenario {
  continuous: Record<Key, Account>
  total: Period
  drawdowns: Partial<Record<Peak, Period & { peak: string; trough: string; first: string }>>
  months: Month[]
  rolling: Window[]
  windows: Windows
  interval: { low: number; high: number; months: number; draws: number; block: number; seed: number }
  screen: { stop: (keyof typeof reasons)[]; too_few_years: boolean; realized_vol_gap: number }
  expenses: {
    months: number; factor: number; nominal_break_even: number; opportunity_break_even: number; annualized_equivalent: number
    actual_cash: null; actual_time: null; actual_net: null
    cases: { cash: number; time: number; nominal_net: number; opportunity_net: number }[]
  }
}
export interface Report {
  format: 'qp.sources.v1'; manifest: string; protocol_sha256: string; signal: string; from: string; through: string
  simulation_only: true; promotion_allowed: false; history_only: true; forward_trials_added: 0; personal_loss_limit: null
  sessions: number; initial: 300000; monthly_target: 30000; budget: number; lookback: number
  names: Record<string, string>; costs: Record<Level, Scenario>; status: 'pause_candidate' | 'research_only' | 'insufficient'
}
export const levels: Level[] = ['1', '2']
export const protocol = 'd5e54939348c66c42557839f10a7643db9ad7a583b8d3c6debd969aff078ca1b'
const close = (a: number, b: number) => Number.isFinite(a) && Number.isFinite(b) && Math.abs(a - b) < 0.005
const day = (s: string) => /^\d{4}-\d\d-\d\d$/.test(s) && new Date(s).toISOString().slice(0, 10) === s
const count = (x: number) => Number.isSafeInteger(x) && x >= 0
const median = (xs: number[]) => {
  xs.sort((a, b) => a - b)
  return (xs[Math.floor(xs.length / 2)] + xs[Math.ceil(xs.length / 2) - 1]) / 2
}
function check(ok: unknown): asserts ok {
  if (!ok) throw new Error('历史报告的来源、风险标记或金额不一致。')
}

export function costs(s: Scenario, cash: string, time: string) {
  const fee = overhead(cash, time)
  if (fee === null) return null
  return { fee, nominal: s.total.spread - fee * s.expenses.months, opportunity: s.total.spread - fee * s.expenses.factor }
}

function parts(p: Parts, values: Record<Key, number>) {
  check(keys.every(k => Number.isFinite(values[k])))
  check(close(p.spread, values.Mr - values.Er) && close(p.selection, values.Mc - values.Ec))
  check(close(p.m_resize, values.Mr - values.Mc) && close(p.e_resize, values.Er - values.Ec))
  check(close(p.sizing, p.m_resize - p.e_resize) && close(p.uncapped, values.M - values.E))
}

function fees(p: Fees & Parts) {
  check([p.commission_delta, p.slippage_delta, p.rounding_delta].every(Number.isFinite))
  check(close(p.gross, p.spread + p.commission_delta + p.slippage_delta - p.rounding_delta))
}

function period(d: Report, p: Period) {
  const codes = new Set<string>()
  for (const r of p.securities) {
    check(Object.prototype.hasOwnProperty.call(d.names, r.code) && !codes.has(r.code))
    codes.add(r.code)
    parts(r, r)
  }
  check(codes.size === Object.keys(d.names).length)
  const net = {} as Record<Key, number>
  for (const k of keys) {
    const b = p.books[k]
    check(close(b.gross, p.securities.reduce((sum, r) => sum + r[k], 0)))
    check(close(b.net, b.gross - b.commission - b.slippage + b.rounding))
    net[k] = b.net
  }
  parts(p, net)
  fees(p)
  const { Mr, Er } = p.books
  check(close(p.commission_delta, Mr.commission - Er.commission) && close(p.slippage_delta, Mr.slippage - Er.slippage))
  check(close(p.rounding_delta, Mr.rounding - Er.rounding))
}

function inspectWindows(s: Scenario, full: Month[], d: Report) {
  const { rolling, windows: w } = s
  check(rolling.length === w.count && w.count === full.length - 11)
  rolling.forEach((r, i) => {
    check(r.start === full[i].month && r.through === full[i + 11].through && typeof r.blocked === 'boolean')
    parts(r, r)
    check([r.m_gap, r.e_gap, r.matched_paid].every(x => Number.isFinite(x) && x >= 0 && x <= 12 * d.monthly_target))
    check([r.m_end_draw, r.e_end_draw, r.m_end_matched, r.e_end_matched].every(x => Number.isFinite(x) && x >= 0))
    check(close(r.draw_spread, r.m_end_matched - r.e_end_matched))
  })
  const clean = rolling.filter(r => !r.blocked)
  const years = rolling.filter(r => r.start.endsWith('-01')).sort((a, b) => b.spread - a.spread)
  check(w.years === years.length && w.positive_years === years.filter(y => y.spread > 0).length)
  check(w.removed.join() === years.slice(0, 2).map(r => r.start.slice(0, 4)).join())
  check(w.years < 3 ? w.remaining === null : w.remaining !== null &&
    close(w.remaining, years.slice(2).reduce((sum, y) => sum + y.spread, 0)))
  check(w.positive === rolling.filter(r => r.spread > 0).length && close(w.median, median(rolling.map(r => r.spread))))
  check(w.clean_count === clean.length && w.clean_positive === clean.filter(r => r.spread > 0).length)
  check(clean.length ? w.clean_median !== null && close(w.clean_median, median(clean.map(r => r.spread))) : w.clean_median === null)
  check(w.m_paid === rolling.filter(r => !r.m_gap).length && w.e_paid === rolling.filter(r => !r.e_gap).length)
  check(w.m_kept === rolling.filter(r => !r.m_gap && r.m_end_draw >= d.initial).length)
  check(w.e_kept === rolling.filter(r => !r.e_gap && r.e_end_draw >= d.initial).length)
  check(close(w.median_gap_m, median(rolling.map(r => r.m_gap))) && close(w.median_gap_e, median(rolling.map(r => r.e_gap))))
  check(close(w.median_paired, median(rolling.map(r => r.draw_spread))))
}

function inspect(s: Scenario, d: Report) {
  const { continuous: books, total, months, expenses: x, interval, screen } = s
  const full = months.filter(m => m.complete)
  check(full.length >= 12 && full.length === interval.months && full.length === x.months)
  check(months[0].month === d.from.slice(0, 7) && months[months.length - 1].through === d.through)
  check(interval.draws === 10000 && interval.block === 4 && interval.seed === 20261210)
  check([interval.low, interval.high].every(Number.isFinite) && interval.low <= interval.high)
  months.forEach((r, i) => {
    const before = months[i - 1]
    check(day(r.through) && r.month === r.through.slice(0, 7) && typeof r.complete === 'boolean')
    if (before) check(new Date(before.month + '-01').setUTCMonth(Number(before.month.slice(-2))) === Date.parse(r.month + '-01'))
    if (i && i < months.length - 1) check(r.complete)
    parts(r, r)
    fees(r)
    check(close(r.m_end, (before?.m_end ?? d.initial) + r.Mr) && close(r.e_end, (before?.e_end ?? d.initial) + r.Er))
    check(r.m_end > 0 && r.e_end > 0 && close(r.m_factor * (before?.m_end ?? d.initial), r.m_end)
      && close(r.e_factor * (before?.e_end ?? d.initial), r.e_end))
  })
  period(d, total)
  for (const k of keys) {
    const a = books[k]
    check(close(a.end, d.initial + a.net) && close(a.net, total.books[k].net))
    check(close(a.net, months.reduce((sum, m) => sum + m[k], 0)))
    check(close(a.commission, total.books[k].commission) && close(a.slippage, total.books[k].slippage))
    check([a.vol, a.annual_turnover, a.drop, a.receivable, a.avg_exposure, a.drawdown, a.max_planned_vol]
      .every(v => Number.isFinite(v) && v >= 0))
    check(a.drawdown <= 1 && a.avg_exposure <= 1 && a.end > 0 && a.receivable <= a.end)
    check(Number.isFinite(a.cagr) && Math.abs((a.end / d.initial) ** (365.25 * 86400000 / (Date.parse(d.through) - Date.parse(d.signal))) - 1 - a.cagr) < 1e-9)
    check([a.rebalances, a.scaled, a.loss_months, a.blocked, a.stale].every(count) && a.scaled <= a.rebalances)
    check(full.some(m => m.month === a.worst_month) && Number.isFinite(a.worst_return))
    check(a.stress.length === 3 && a.stress.every((p, i) => p.level === [0.05, 0.1, 0.15][i] &&
      (p.first === null ? a.drawdown <= p.level + 1e-9 : day(p.first) && p.first >= d.from && p.first <= d.through && a.drawdown >= p.level - 1e-9)))
    if (k !== 'M' && k !== 'E') check(a.max_planned_vol <= d.budget + 1e-12)
  }
  for (const key of ['Mr', 'Er', 'M'] as const) {
    const a = books[key], loss = s.drawdowns[key]
    if (!loss) { check(a.drop === 0 && a.drawdown === 0); continue }
    period(d, loss)
    check(loss.peak === a.peak && loss.trough === a.trough && day(loss.first) && day(loss.trough))
    check((loss.peak === 'initial' || day(loss.peak) && loss.peak < loss.first) && loss.first <= loss.trough)
    check(close(loss.books[key].net, -a.drop))
  }
  inspectWindows(s, full, d)
  check(x.actual_net === null && x.actual_cash === null && x.actual_time === null && x.cases.length === 4)
  check(Math.abs(full.reduce((sum, r) => sum + books.Er.end / r.e_end, 0) - x.factor) < 1e-8)
  check(close(x.nominal_break_even * full.length, total.spread) && close(x.opportunity_break_even * x.factor, total.spread))
  check(close(x.annualized_equivalent, (books.Mr.cagr - books.Er.cagr) * d.initial / 12))
  x.cases.forEach((r, i) => {
    check(r.cash === r.time && r.cash === [0, 250, 500, 1000][i])
    const result = costs(s, String(r.cash), String(r.time))
    check(result && close(result.nominal, r.nominal_net) && close(result.opportunity, r.opportunity_net))
  })
  const flags = []
  if (total.spread <= 0) flags.push('nonpositive_spread')
  if (s.windows.remaining !== null && s.windows.remaining <= 0) flags.push('concentrated_years')
  if (books.Mr.drawdown > 0.15) flags.push('drawdown_stress')
  check(Array.isArray(screen.stop) && flags.length === screen.stop.length && flags.every((f, i) => f === screen.stop[i]) && screen.too_few_years === (s.windows.years < 3))
}

export function validate(d: Report) {
  check(d.format === 'qp.sources.v1' && d.history_only === true && d.simulation_only === true && d.promotion_allowed === false)
  check(d.forward_trials_added === 0 && d.personal_loss_limit === null && d.protocol_sha256 === protocol)
  check(d.initial === 300000 && d.monthly_target === 30000 && d.budget === 0.10 && d.lookback === 60)
  check(/^[0-9a-f]{64}$/.test(d.manifest) && day(d.signal) && d.signal < d.from && day(d.from) && day(d.through))
  check(count(d.sessions) && d.sessions > 0 && Object.keys(d.names).length >= 8)
  check(Object.entries(d.names).every(([key, n]) => /^\d{6}$/.test(key) && typeof n === 'string'))
  for (const key of levels) inspect(d.costs[key], d)
  const [a, b] = [d.costs[1], d.costs[2]]
  check(a.months.length === b.months.length && a.months.every((r, i) =>
    r.through === b.months[i].through && r.complete === b.months[i].complete))
  check(d.status === (a.screen.stop.length || b.screen.stop.length ? 'pause_candidate'
    : a.screen.too_few_years ? 'insufficient' : 'research_only'))
  return d
}

export async function openSources(file: File) {
  return validate(await archive(file, 'sources'))
}
