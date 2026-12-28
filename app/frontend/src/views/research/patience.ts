import { type Band } from './industry'
import { type EntryCase, validateLedger } from './entryLedger'
import { protocol as sourceProtocol, validateEvent, type Opportunity } from './rebound'
import { tiers, titles, type Tier } from './horizon'
import { archive } from './researchArchive'

export { tiers, titles, type Tier }
export const protocol = '24c94ccdae7835eefc4fd404bb3805ed5bf78a482acd5eecad4c717323a48825'
export const books = ['R', 'K', 'L', 'W', 'X', 'S', 'A', 'B', 'U', 'V'] as const
export const gridTiers = ['standard', 'double', 'lag_all'] as const
export const labels = {
  R: '等五日，腾位', K: '持满二十日', L: '首次可退就退', W: '等五日，留空',
  X: '首次可退就腾位', S: '十五日仍亏才退', A: '十五日未加速才退',
  B: '首轮走弱就退', U: '全部 t+17 退，留空', V: '全部 t+17 退，腾位',
}
export const clocks = {
  pre: '退场前已修复', open: '退出开盘首次修复', late: '退出后才修复',
  never: '到期仍未修复', unknown: '缺价或截尾',
}
const tables = [
  'signals', 'events', 'forecasts', 'comparisons', 'confirmations', 'breadth', 'diagnostics',
  'robustness', 'legs', 'matched', 'accounts', 'monthly', 'daily', 'trades', 'issues', 'holdings',
  'windows', 'costs', 'seats', 'attribution', 'random', 'profile', 'grid', 'influence', 'omissions', 'locked',
]
const anchors = ['accounts', 'confirmation', 'events', 'fills', 'predictions', 'signal_root', 'second']
type Num = number | null
type Clock = keyof typeof clocks
export type GridTier = typeof gridTiers[number]
export type Book = typeof books[number]
export type Reference = Exclude<Book, 'R'>
export interface EventRow extends Opportunity {
  waiting: Num
  red: boolean | null
  clock: Clock | 'other'
}

interface Group {
  events: number; n: number; big: number; wait: Num; after: Num; tail: Num
}
interface Sample extends Group {
  eligible: number; months: number; sparse: boolean; wait_positive: number; after_positive: number
}
interface Interval { low: Num; high: Num; defined: number; draws: number }
interface Test extends Sample {
  wait_interval: Interval
  after_interval: Interval
  profile: {
    extra: number; offset: number; known: number; recovered: number; unrecovered: number; unknown: number
    wait: Num; remaining: Num
  }[]
  clocks: (Group & { clock: Clock })[]
}
interface Split { by: 'exclude_year' | 'exclude_group'; value: string }
interface Movement { total: number; exit: number; wait: number; reuse: number }
interface Efficiency { capital_days: number; efficiency: Num }
type Base = EntryCase<Book, 'R', 'K'>
export interface Ledger extends Base {
  attribution: (Record<Book, number> & Movement & {
    event: string; group: string; original: boolean; selected: boolean; buys: number; exits: number
    released: string | null; slot_days: number
  })[]
  capacity: Movement & {
    added: number; filled: number; lost: number; freed: number; slot_days: number
    new_net: number; displaced: number; common: number
    late: number; timing: number; early_reuse: number; universal: number; red: number; acceleration: number
  }
  efficiency: Record<Book, Efficiency>
  locked: Base['equal']['K']
}
export interface GridRow extends Efficiency {
  case: GridTier; extra: number; offset: number; reuse: boolean; profit: number; costs: number
  drawdown: number; mean_exposure: number; buys: number; blocked: number; retries: number
  open_lots: number; admitted: number; freed: number; slot_days: number; spread: number; increment: Num
}
interface Verdict {
  status: 'stop' | 'insufficient'
  stop: boolean
  profit: number
  direction: number
  matched: number
  exit: number
  wait: number
  late: number
  reuse: number
  sparse: boolean
  above_random: boolean
  above_simple: boolean
  drawdown_flag: boolean
  promotion_allowed: false
}
export interface Period {
  from: string
  through: string
  sessions: number
  admitted: number
  onsets: number
  forecast_root: string
  confirmation_root: string
  parent: Record<string, string>
  events: EventRow[]
  test: Test
  all_test: Test
  robustness: (Split & Sample & { scope: 'all' | 'admitted' })[]
  cases: Record<Tier, Ledger>
  grid: GridRow[]
  random: {
    pool: number; planned: number; paths: number; at_least: number; median: number; unique: number; target: number
    seed: number; equal: number; low: number; high: number; median_exposure: number
  }
  influence: { event: string; profit: number; difference: number; direct: number; downstream: number; versus: number }[]
  omissions: (Split & { R: number; K: number; W: number; spread: number; reuse: number })[]
  verdict: Verdict
}
export interface Report {
  format: string
  protocol: string
  historical: true
  forward_samples: 0
  promotion_allowed: false
  actual_expenses: false
  initial: number
  withdrawal: number
  draws: number
  block: number
  seed: number
  books: Book[]
  table_roots: Record<string, string>
  source: {
    rebound_digest: string; rebound_protocol: string; trades_digest: string
    point_in_time: false; execution_digest: string; stock_digest: string; etf_digest: string; industry_root: string
  }
  bands: Record<Band, Period>
  verdict: Verdict & { early_direction: number }
}

function check(ok: boolean) {
  if (!ok) throw new Error('等待时间、退出规则或资金核验失败。')
}
const hash = (s: string) => typeof s === 'string' && /^[a-f0-9]{64}$/.test(s)
const count = (v: number) => Number.isSafeInteger(v) && v >= 0
const near = (a: number, b: number) => Number.isFinite(a) && Number.isFinite(b) && Math.abs(a - b) < 1e-6
const same = (a: Num, b: Num) => a === null || b === null ? a === b : near(a, b)
const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0)
const mean = (xs: number[]) => xs.length ? sum(xs) / xs.length : null
const unit = (v: number) => Number.isFinite(v) && v >= 0 && v <= 1
const pins = (p: Record<string, string>, keys: string[]) => Object.keys(p).length === keys.length && keys.every(k => hash(p[k]))
const growth = (a: Num, b: Num) => a === null || b === null ? null : (1 + b) / (1 + a) - 1
const clockKeys = Object.keys(clocks) as Clock[]

function verifyOpening(e: EventRow, days: string[]) {
  validateEvent(e, days)
  const timing = !e.eligible ? 'other' : e.recover === null ? (e.complete ? 'never' : 'unknown')
    : e.recover < 16 ? 'pre' : e.recover === 16 ? 'open' : 'late'
  check(e.clock === timing && e.red === (e.later.curve.every(v => v !== null) ? e.curve[15]! < 0 : null) &&
    same(e.waiting, growth(e.curve[11], e.curve[16])))
  if (e.waiting !== null && e.after !== null) check(same(e.tail, (1 + e.waiting) * (1 + e.after) - 1))
}

function verifyGroup(g: Group, events: EventRow[]) {
  const rows = events.filter(e => e.eligible && e.waiting !== null && e.after !== null && e.tail !== null)
  check(g.events === events.length && g.n === rows.length && g.big === rows.filter(e => e.big).length &&
    same(g.wait, mean(rows.map(e => e.waiting!))) && same(g.after, mean(rows.map(e => e.after!))) &&
    same(g.tail, mean(rows.map(e => e.tail!))))
  return rows
}
function verifySample(g: Sample, rows: EventRow[]) {
  const sample = verifyGroup(g, rows)
  const months = new Set(sample.map(e => e.entry.slice(0, 7))).size
  check(g.months === months && g.eligible === rows.filter(e => e.eligible).length &&
    g.sparse === (sample.length < 10 || months < 4) &&
    g.wait_positive === sample.filter(e => e.waiting! > 0).length && g.after_positive === sample.filter(e => e.after! > 0).length)
  return sample
}
function verifyProfile(t: Test, events: EventRow[]) {
  const sample = verifySample(t, events)
  const eligible = events.filter(e => e.eligible)
  check(t.profile.length === 10 && t.clocks.length === clockKeys.length)
  for (const [i, part] of t.clocks.entries()) {
    check(part.clock === clockKeys[i])
    verifyGroup(part, eligible.filter(e => e.clock === part.clock))
  }
  for (const z of [t.wait_interval, t.after_interval]) {
    check(z.draws === 10000 && count(z.defined) && z.defined <= z.draws &&
      (z.defined < 9500 ? z.low === null && z.high === null :
        z.low !== null && z.high !== null && Number.isFinite(z.low) && Number.isFinite(z.high) && z.low <= z.high))
  }
  t.profile.forEach((row, i) => {
    const j = i + 11
    const recovered = eligible.filter(e => e.recover !== null && e.recover <= j).length
    const unrecovered = eligible.filter(e => e.observed >= j - 10 && (e.recover === null || e.recover > j)).length
    const visible = sample.filter(e => e.curve[j] !== null)
    check(row.extra === i && row.offset === j + 1 && row.recovered === recovered && row.unrecovered === unrecovered &&
      row.known === recovered + unrecovered && row.unknown === eligible.length - row.known &&
      same(row.wait, mean(visible.map(e => growth(e.curve[11], e.curve[j])!))) &&
      same(row.remaining, mean(visible.map(e => growth(e.curve[j], e.curve[20])!))))
  })
}

function verifyEfficiency(row: Efficiency, profit: number) {
  check(Number.isFinite(row.capital_days) && row.capital_days >= 0 &&
    same(row.efficiency, row.capital_days ? profit * 10000 / row.capital_days : null))
}

// Match the two locked books independently so a P&L change from reusing seats
// cannot be passed off as a change in exit timing.
function verifyExposure(z: Ledger, standard: boolean) {
  const x = z.locked, k = z.equal.K, w = z.equal.W
  const size = Math.max(x.prior + x.post, x.A_prior + x.A_post)
  check(near(x.prior, w.A_prior) && near(x.post, w.A_post) && near(x.A_prior, k.A_prior) && near(x.A_post, k.A_post) &&
    x.common_prior >= 0 && x.common_prior <= Math.min(x.prior, x.A_prior) + 1e-6 &&
    x.common_post >= 0 && x.common_post <= Math.min(x.post, x.A_post) + 1e-6 &&
    same(x.overlap, size ? (x.common_prior + x.common_post) / size : null) &&
    near(x.net, z.stats.W.profit) && near(x.A_net, z.stats.K.profit) &&
    near(x.fees, z.stats.W.costs) && near(x.A_fees, z.stats.K.costs) &&
    near(x.actual, x.net - x.A_net) && near(x.actual, x.matched + x.unmatched) &&
    near(x.matched, x.matched_net - x.matched_A_net) &&
    near(x.matched_net, x.scaled_overnight + x.scaled_intraday - x.fees) &&
    near(x.matched_A_net, x.scaled_A_overnight + x.scaled_A_intraday - x.A_fees) &&
    x.intervals.length === 3 && x.intervals.every((v, i) => v.block === [4, 2, 6][i] &&
      v.defined === 10000 && Number.isFinite(v.low) && Number.isFinite(v.high) && v.low <= v.high))
  for (const b of books) {
    const pair = b === 'R' ? k : z.equal[b]
    const prior = b === 'R' ? k.prior : pair.A_prior, post = b === 'R' ? k.post : pair.A_post
    const stats = z.stats[b]
    check(near(pair.prior, k.prior) && near(pair.post, k.post) &&
      [stats.tax, stats.commission, stats.slippage, stats.stamp, stats.transfer].every(v => Number.isFinite(v) && v >= 0) &&
      near(z.efficiency[b].capital_days, (prior + post) / 2))
    verifyEfficiency(z.efficiency[b], stats.profit)
    if (!standard) continue
    const daily = z.daily[b]
    check(near(prior, sum(daily.slice(0, -1).map(d => d.invested))) &&
      near(stats.mean_exposure, mean(daily.map(d => d.exposure))!) &&
      Object.keys(daily[daily.length - 1].positions).length === stats.open_lots)
    if (b !== 'R') check(near(pair.common_prior, sum(daily.slice(0, -1).map((d, i) => Math.min(d.invested, z.daily.R[i].invested)))))
  }
  if (standard) check(near(x.common_prior, sum(z.daily.K.slice(0, -1).map((d, i) => Math.min(d.invested, z.daily.W[i].invested)))))
}

function verifyMonths(p: Period, z: Ledger, days: string[], standard: boolean) {
  const ends = days.flatMap((d, i) => days[i + 1]?.slice(0, 7) !== d.slice(0, 7) ? [i] : [])
  check(z.months.length === ends.length && z.months.every((m, i) =>
    m.through === days[ends[i]] && m.month === m.through.slice(0, 7) &&
    m.complete === (i < ends.length - 1 || p.through === '2022-10-31') &&
    m.active_end > 0 && m.reference_end > 0 && (!standard ||
      (near(m.active_end, z.daily.R[ends[i]].nav) && near(m.reference_end, z.daily.K[ends[i]].nav)))))
  const last = z.months[z.months.length - 1]
  check(near(last.active_end, z.stats.R.nav) && near(last.reference_end, z.stats.K.nav))
}

// Reconstruct the two independent calendars. The released date is the first
// permissible reallocation day, strictly later than the last sale.
function verifyCase(p: Period, tier: Tier, days: string[]) {
  const z = p.cases[tier], c = z.capacity, stats = z.stats, rows = z.attribution
  validateLedger(p, z, tier, books, 'R', 'K')
  verifyExposure(z, tier === 'standard')
  verifyMonths(p, z, days, tier === 'standard')
  check(rows.length === p.events.length && sum(rows.map(a => a.buys)) === stats.R.buys &&
    sum(rows.map(a => a.exits)) <= stats.R.sells)
  for (const b of books) {
    check(near(stats[b].profit, sum(rows.map(a => a[b]))))
    if (b !== 'R' && (tier === 'delay' || tier === 'adverse')) {
      const base = p.cases.standard.stats[b]
      check(stats[b].seal === base.seal && near(stats[b].profit, base.profit) && near(stats[b].costs, base.costs))
    }
  }
  const original = new Map<string, number>(), reuse = new Map<string, number>()
  const delay = Number(tier === 'lag_all' || tier === 'delay')
  let last = -1
  for (const [j, e] of p.events.entries()) {
    const a = rows[j], i = days.indexOf(e.entry)
    check(last <= i && a.event === e.event && a.group === e.group && a.original === (e.admission === 'admitted') &&
      near(a.exit, a.L - a.K) && near(a.wait, a.W - a.L) && near(a.reuse, a.R - a.W) && near(a.total, a.R - a.K) &&
      (a.original || [a.K, a.L, a.W, a.S, a.A, a.B, a.U].every(v => v === 0)) &&
      count(a.buys) && count(a.exits) && a.exits <= a.buys && a.buys <= 3 && (a.selected || a.buys === 0) &&
      (a.buys > 0 || a.R === 0) && (!a.exits || (e.eligible && i + 16 + delay < days.length)))
    last = i
    for (const slots of [original, reuse]) {
      for (const [key, end] of slots) if (end <= i) slots.delete(key)
      const why = e.admission === 'thin_market' ? 'thin_market' :
        slots.has(e.group) ? 'overlap' : slots.size >= 3 ? 'capacity' : 'admitted'
      check(slots === original ? e.admission === why : a.selected === (why === 'admitted'))
      if (why === 'admitted') slots.set(e.group, i + 20)
    }
    if (a.released === null) check(a.slot_days === 0)
    else {
      const released = days.indexOf(a.released)
      check(a.selected && a.exits > 0 && a.exits === a.buys &&
        released > i + 16 + delay && released < i + 20 && a.slot_days === Math.min(days.length, i + 20) - released)
      reuse.set(e.group, released)
    }
  }
  const added = rows.filter(a => a.selected && !a.original), lost = rows.filter(a => !a.selected && a.original)
  const common = rows.filter(a => a.selected && a.original)
  check(c.added === added.length && c.filled === added.filter(a => a.buys > 0).length &&
    c.lost === lost.length && c.freed === rows.filter(a => a.released !== null).length &&
    c.slot_days === sum(rows.map(a => a.slot_days)) &&
    near(c.new_net, sum(added.map(a => a.R))) && near(c.displaced, -sum(lost.map(a => a.W))) &&
    near(c.common, sum(common.map(a => a.reuse))) && near(c.reuse, c.new_net + c.displaced + c.common) &&
    near(c.total, z.economics.spread) && near(c.exit, stats.L.profit - stats.K.profit) &&
    near(c.wait, stats.W.profit - stats.L.profit) && near(c.late, z.locked.actual) && near(c.reuse, z.equal.W.actual) &&
    near(c.timing, z.equal.X.actual) && near(c.early_reuse, stats.X.profit - stats.L.profit) &&
    near(c.universal, stats.V.profit - stats.U.profit) && near(c.red, stats.S.profit - stats.W.profit) &&
    near(c.acceleration, stats.A.profit - stats.W.profit))
}

export function timeline(p: Period, tier: GridTier, reuse: boolean) {
  return p.grid.filter(g => g.case === tier && g.reuse === reuse)
}
function verifyGrid(p: Period) {
  check(p.grid.length === gridTiers.length * 2 * 10)
  for (const tier of gridTiers) {
    const z = p.cases[tier]
    for (const reuse of [false, true]) {
      const line = timeline(p, tier, reuse)
      check(line.length === 10)
      line.forEach((g, i) => {
        verifyEfficiency(g, g.profit)
        check(g.extra === i && g.offset === i + 12 && near(g.spread, g.profit - z.stats.K.profit) &&
          same(g.increment, i ? g.profit - line[i - 1].profit : null) && Number.isFinite(g.costs) && g.costs >= 0 &&
          unit(g.drawdown) && unit(g.mean_exposure) &&
          [g.buys, g.blocked, g.retries, g.open_lots, g.admitted, g.freed, g.slot_days].every(count) &&
          g.open_lots <= g.buys && g.buys <= 3 * g.admitted && g.admitted <= p.events.length &&
          g.freed <= g.admitted && g.slot_days >= g.freed && g.slot_days <= g.freed * Math.max(0, 20 - g.offset) &&
          (g.freed > 0 || g.admitted === p.admitted) && (reuse || g.freed === 0))
        const b = i === 9 ? 'K' : i === 5 ? (reuse ? 'R' : 'W') : i === 0 ? (reuse ? 'X' : 'L') : null
        if (b) {
          const stats = z.stats[b]
          check((['profit', 'costs', 'drawdown', 'mean_exposure', 'buys', 'blocked', 'retries', 'open_lots'] as const)
            .every(k => near(g[k], stats[k])) && near(g.capital_days, z.efficiency[b].capital_days))
          if (b === 'R') check(g.freed === z.capacity.freed && g.slot_days === z.capacity.slot_days &&
            g.admitted === p.admitted + z.capacity.added - z.capacity.lost)
        }
      })
    }
  }
}
function verifyControls(p: Period, admitted: EventRow[]) {
  let checks = 0, omissions = 0
  for (const scope of ['admitted', 'all'] as const) {
    const events = scope === 'admitted' ? admitted : p.events
    for (const by of ['exclude_year', 'exclude_group'] as const) {
      const key = (e: EventRow) => by === 'exclude_year' ? e.entry.slice(0, 4) : e.group
      for (const value of new Set(events.map(key))) {
        verifySample(p.robustness.find(t => t.by === by && t.value === value && t.scope === scope)!,
          events.filter(e => key(e) !== value))
        checks++
        if (scope !== 'all') continue
        const x = p.omissions.find(t => t.by === by && t.value === value)!
        check(near(x.spread, x.R - x.K) && near(x.reuse, x.R - x.W))
        omissions++
      }
    }
  }
  const base = p.cases.standard, q = p.random, v = p.verdict
  const pool = p.events.filter(e => e.votes !== null && e.dates[20] !== null)
  const changed = p.events.filter((e, i) => e.eligible && e.dates[16] !== null && base.attribution[i].selected)
  check(checks === p.robustness.length && omissions === p.omissions.length && changed.length === p.influence.length &&
    q.pool === pool.length && q.planned === pool.filter(e => e.eligible).length && q.paths === 999 && q.seed === 20261210 &&
    count(q.unique) && q.unique >= 1 && q.unique <= q.paths && count(q.at_least) && q.at_least <= q.paths &&
    count(q.equal) && q.equal <= q.at_least && near(q.target, base.stats.R.profit) &&
    [q.low, q.median, q.high].every(Number.isFinite) && q.low <= q.median && q.median <= q.high && unit(q.median_exposure))
  for (const e of changed) {
    const x = p.influence.find(a => a.event === e.event)!
    check(near(x.difference, x.profit - base.stats.R.profit) && near(x.difference, x.direct + x.downstream) &&
      near(x.versus, x.profit - base.stats.K.profit))
  }
  const stop = Math.min(v.profit, v.direction, v.matched) <= 0
  check(near(v.profit, base.stats.R.profit) && near(v.direction, base.economics.spread) && near(v.matched, base.equal.K.matched) &&
    (['exit', 'wait', 'reuse', 'late'] as const).every(k => near(v[k], base.capacity[k])) &&
    v.sparse === p.test.sparse && v.above_random === (v.profit > q.median) &&
    v.above_simple === (['K', 'L', 'W', 'X', 'U', 'V'] as const).every(b => v.profit > base.stats[b].profit) &&
    v.drawdown_flag === (base.stats.R.drawdown > Math.min(base.stats.K.drawdown, .15)) &&
    v.stop === stop && v.status === (stop ? 'stop' : 'insufficient') && v.promotion_allowed === false)
}
export function validate(r: Report) {
  const s = r.source
  check(r.format === 'qp.patience.v1' && r.protocol === protocol && r.historical === true && r.forward_samples === 0 &&
    r.promotion_allowed === false && r.actual_expenses === false && r.initial === 300000 && r.withdrawal === 30000 &&
    r.draws === 10000 && r.block === 4 && r.seed === 20261210 && JSON.stringify(r.books) === JSON.stringify(books) &&
    pins(r.table_roots, tables) && s.rebound_protocol === sourceProtocol && s.point_in_time === false &&
    [s.rebound_digest, s.trades_digest, s.execution_digest, s.industry_root, s.stock_digest, s.etf_digest].every(hash) &&
    Object.keys(r.bands).length === 2 &&
    r.bands.recent.from === '2024-03-01' && r.bands.recent.through === '2026-11-13' &&
    r.bands.early.from === '2020-01-02' && r.bands.early.through === '2022-10-31')
  for (const p of [r.bands.recent, r.bands.early]) {
    const admitted = p.events.filter(e => e.admission === 'admitted')
    check(count(p.sessions) && p.sessions > 0 && count(p.onsets) && p.events.length <= p.onsets &&
      new Set(p.events.map(e => e.event)).size === p.events.length && p.admitted === admitted.length &&
      pins(p.parent, anchors) && p.forecast_root === p.parent.confirmation && p.confirmation_root === p.parent.second &&
      Object.keys(p.cases).length === tiers.length)
    const days = p.cases.standard.daily.R.map(d => d.day)
    for (const e of p.events) verifyOpening(e, days)
    verifyProfile(p.test, admitted)
    verifyProfile(p.all_test, p.events)
    for (const tier of tiers) verifyCase(p, tier, days)
    verifyGrid(p)
    verifyControls(p, admitted)
  }
  const main = r.bands.recent.verdict
  check(near(r.verdict.early_direction, r.bands.early.verdict.direction) &&
    (Object.keys(main) as (keyof Verdict)[]).every(key => main[key] === r.verdict[key]))
}
export async function openPatience(file: File): Promise<Report> {
  const result = await archive(file, 'patience')
  validate(result)
  return result
}
