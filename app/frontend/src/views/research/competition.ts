import { mapping, type Band } from './industry'
import { money, signed } from './leaders'
import { validateLedger, type EntryCase } from './entryLedger'
import { validateEvent } from './rebound'
import { protocol as prior, tiers, type Tier, type EventRow, type Period as PriorPeriod } from './patience'
import { archive } from './researchArchive'

export { tiers, type Tier }
export const protocol = 'e12d35ecdce21514efb41999d59c3c457b29fd214e69b099aaca652c21e6eea6'
export const books = ['C', 'R', 'P', 'F', 'D', 'N', 'K', 'V'] as const
export const controls = ['R', 'K', 'V'] as const
export type Book = typeof books[number]
export type Control = typeof controls[number]
export type Reference = Exclude<Book, 'C'>
export const labels = {
  C: '只选增长，强度优先', R: '沿用上期原顺序', P: '只留 R 中增长的组', F: '只选增长，原顺序补位',
  D: '全部按强度排', N: '只选未增长', K: '原顺序，持满到期', V: '原顺序，统一提前退',
}
export const titles = {
  standard: '标准费用', double: '各账佣金、最低额与滑点翻倍', adverse: '仅 C 买卖各多 10 基点',
  delay: '仅 C 买入晚一天', lag_all: '各账买入和提前卖出晚一天',
}
export const reasons = {
  thin_market: '共同池不足五个', thin_group: '未成组三席', inactive: '占比未增长', growth: '排除增长',
  shadow: 'R 未获配', overlap: '已有同行业', capacity: '名额已满', admitted: '获配',
}
const tables = [
  'signals', 'events', 'forecasts', 'confirmations', 'breadth', 'seats', 'comparisons', 'field', 'offers',
  'decisions', 'legs', 'matched', 'accounts', 'monthly', 'daily', 'trades', 'issues', 'holdings', 'windows',
  'costs', 'attribution', 'random', 'influence', 'omissions', 'benchmarks',
]
const anchors = ['accounts', 'confirmation', 'events', 'fills', 'predictions', 'signal_root', 'second']
type Num = number | null
interface Sector {
  group: string; etf: string; share: Num; prior_share: Num; active: boolean | null; strength: Num
  leader: boolean | null; common: boolean; source: string
}
export interface Offer extends EventRow {
  order: number; priority: number; share: number; prior_share: number; active: boolean; strength: number
  qualifies: boolean; evidence: string; field: Sector[]; field_root: string; entry_protocol: string
}
export interface Decision {
  admitted: boolean; reason: keyof typeof reasons; eligible: boolean; held: string[]; earlier: string[]
  free: number; same: boolean; contenders: number; contest: boolean; rank: number
  buys: number; released: string | null; slot_days: number
}
type Base = EntryCase<Book, 'C', Control>
interface Movement { total: number; skip: number; refill: number; order: number }
export type Allocation = Record<Book, number> & Movement & {
  event: string; group: string; choices: Record<Book, Decision>
}
type Window = Base['windows'][number] & Base['economics'] & { standalone: boolean }
type Cost = Base['costs'][number] & {
  both: boolean; cash_profit: number; matched_edge: number; solo_wins: number; solo_total: number; both_wins: number
}
interface Comparison {
  costs: Cost[]
  months: Base['months']
  economics: Base['economics']
  windows: (Base['economics'] & Pick<Window, 'start' | 'through' | 'standalone'>)[]
}
export interface Ledger extends Base {
  costs: Cost[]
  windows: Window[]
  benchmarks: Record<Control, Comparison>
  efficiency: Record<Book, { capital_days: number; efficiency: Num }>
  attribution: Allocation[]
  capacity: Movement & {
    priority: number; filter: number; inverse: number; hold: number; universal: number
    new_net: number; displaced: number; common: number; added: number; lost: number; filled: number
    contests: number; competing: number; changed: number; reordered: number; priority_changed: number
    sparse: boolean; change_sparse: boolean; order_sparse: boolean
  }
}
interface Verdict {
  status: 'stop' | 'insufficient'; stop: boolean; profit: number; direction: number; matched: number
  skip: number; refill: number; order: number; sparse: boolean; above_random: boolean
  above_simple: boolean; drawdown_flag: boolean; promotion_allowed: false
}
export interface Period extends Pick<PriorPeriod,
  'from' | 'through' | 'sessions' | 'admitted' | 'onsets' | 'forecast_root' | 'confirmation_root' | 'parent' | 'random'> {
  events: Offer[]
  cases: Record<Tier, Ledger>
  influence: {
    book: 'C' | 'R'; event: string; before: boolean; after: boolean; profit: number
    difference: number; direct: number; downstream: number; versus: number
  }[]
  omissions: {
    by: 'exclude_year' | 'exclude_group'; value: string; C: number; R: number; K: number; V: number
    spread: number; hold: number; universal: number
  }[]
  verdict: Verdict
}
export interface Report {
  format: string; protocol: string; historical: true; forward_samples: 0; promotion_allowed: false; actual_expenses: false
  initial: number; withdrawal: number; draws: number; block: number; seed: number; books: Book[]
  groups: Record<string, [string, string]>
  table_roots: Record<string, string>
  source: {
    patience_digest: string; patience_protocol: string; trades_digest: string; point_in_time: false
    execution_digest: string; stock_digest: string; etf_digest: string; industry_root: string
  }
  bands: Record<Band, Period>
  verdict: Verdict & { early_direction: number }
}

export const tone = (v: number) => v > 0 ? 'ls-positive' : v < 0 ? 'ls-negative' : ''
export const amount = (v: number) => signed(Math.abs(v) < .005 ? 0 : v, 2)
export const charge = (x: Cost) => '每月 ' + money(x.monthly) + ' 元' + (x.upfront ? ' ＋ 期初 ' + money(x.upfront) + ' 元' : '')
export const oneSided = (tier: Tier) => tier === 'delay' || tier === 'adverse'
export const changes = (a: Allocation, b: Book, k: Book) => a.choices[b].admitted !== a.choices[k].admitted
export function rolling(z: Ledger, ref: Control, expense: number) {
  const b = z.benchmarks[ref], c = b.costs[expense]
  return b.windows.map((w, i) => {
    const future = w.factor * c.monthly + w.initial_factor * c.upfront
    const profit = z.windows[i].C_profit - 12 * c.monthly - c.upfront
    return { ...w, future, profit, edge: w.spread - future }
  })
}
function check(ok: boolean) {
  if (!ok) throw new Error('行业筛选、名额或账目核验失败。')
}
const hash = (s: string) => typeof s === 'string' && /^[0-9a-f]{64}$/.test(s)
const count = (n: number) => Number.isSafeInteger(n) && n >= 0
const near = (a: number, b: number) => Number.isFinite(a) && Number.isFinite(b) && Math.abs(a - b) < 1e-6
const same = (a: Num, b: Num) => a === null || b === null ? a === b : near(a, b)
const equal = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)
const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0)
const unit = (n: number) => Number.isFinite(n) && n >= 0 && n <= 1
const pins = (x: Record<string, string>, keys: string[]) => Object.keys(x).length === keys.length && keys.every(k => hash(x[k]))
const sectorIds = Object.values(mapping).sort()
function verifyOffers(p: Period, days: string[]) {
  const batches: number[][] = []
  for (const [i, e] of p.events.entries()) {
    validateEvent(e, days)
    const t = !e.eligible ? 'other' : e.recover === null ? (e.complete ? 'never' : 'unknown')
      : e.recover < 16 ? 'pre' : e.recover === 16 ? 'open' : 'late'
    const [a, b] = [e.curve[11], e.curve[16]]
    check(e.clock === t && e.red === (e.later.curve.every(x => x !== null) ? e.curve[15]! < 0 : null) &&
      same(e.waiting, a === null || b === null ? null : (1 + b) / (1 + a) - 1) &&
      hash(e.field_root) && hash(e.evidence) && e.entry_protocol === protocol && e.field.length === 9)
    e.field.forEach((s, j) => {
      check(s.group === sectorIds[j] && mapping[s.etf] === s.group && hash(s.source) && typeof s.common === 'boolean' &&
        (s.leader === null || typeof s.leader === 'boolean'))
      if (s.share === null || s.prior_share === null) {
        check(s.share === null && s.prior_share === null && s.active === null && s.strength === null)
      } else {
        check(unit(s.share) && s.share > 0 && unit(s.prior_share) && s.prior_share > 0 &&
          s.active === (s.share > s.prior_share) &&
          s.strength !== null && Number.isFinite(s.strength) && Math.abs(s.strength - s.share / s.prior_share) <= 5.001e-11)
      }
    })
    const own = e.field.find(s => s.group === e.group)!
    check(own.leader === true && own.common === true && typeof e.active === 'boolean' &&
      e.active === own.active && e.share === own.share && e.prior_share === own.prior_share && e.strength === own.strength &&
      e.qualifies === (e.field.filter(s => s.common).length >= 5))
    const prev = p.events[i - 1]
    if (!prev || e.entry > prev.entry) batches.push([])
    else check(e.entry === prev.entry && e.signal === prev.signal && e.field_root === prev.field_root && equal(e.field, prev.field))
    batches[batches.length - 1].push(i)
  }
  for (const batch of batches) {
    const ranked = [...batch].sort((i, j) => p.events[j].strength - p.events[i].strength)
    check(batch.every((i, j) => p.events[i].order === j + 1 && p.events[ranked[j]].priority === j + 1))
  }
  return batches
}

// Rebuild each calendar from the full pre-open batch. Gate on the signal before
// consulting occupancy. A failed buy keeps its reservation until expiry.
function gate(e: Offer, b: Book, a: Allocation) {
  if (!e.qualifies) return 'thin_market'
  if (b === 'P' || b === 'C' || b === 'F') {
    if (!e.active) return 'inactive'
    if (b === 'P' && !a.choices.R.admitted) return 'shadow'
  }
  if (b === 'N' && e.active) return 'growth'
  return ''
}
function verifyCalendar(p: Period, tier: Tier, b: Book, days: string[], batches: number[][]) {
  const rows = p.cases[tier].attribution
  const slots = new Map<string, { event: string; end: number }>()
  const lag = Number(tier === 'lag_all')
  for (const batch of batches) {
    const start = days.indexOf(p.events[batch[0]].entry)
    for (const [g, x] of slots) if (x.end <= start) slots.delete(g)
    const held = Array.from(slots.values(), x => x.event), free = 3 - slots.size, earlier: string[] = []
    const ranked = b === 'C' || b === 'D' ? [...batch].sort((i, j) => p.events[i].priority - p.events[j].priority) : batch
    const contenders = ranked.filter(i => !gate(p.events[i], b, rows[i]) && !slots.has(rows[i].group)).length
    for (const [j, i] of ranked.entries()) {
      const e = p.events[i], a = rows[i], d = a.choices[b], filter = gate(e, b, a)
      const sameGroup = slots.has(e.group)
      const why = filter || (sameGroup ? 'overlap' : earlier.length >= free ? 'capacity' : 'admitted')
      check(d.rank === j + 1 && d.eligible === !filter && d.admitted === (why === 'admitted') && d.reason === why &&
        d.free === free && d.same === sameGroup && d.contenders === contenders && d.contest === (free > 0 && free < contenders) &&
        equal(d.held, held) && equal(d.earlier, earlier) && (b !== 'K' || why === e.admission) &&
        count(d.buys) && d.buys <= 3 && (d.buys > 0 ? d.admitted &&
          start + lag + Number(tier === 'delay' && b === 'C') < days.length : a[b] === 0))
      let end = start + 20
      if (d.released === null) check(d.slot_days === 0)
      else {
        const released = days.indexOf(d.released)
        check(d.buys > 0 && b !== 'K' && (b === 'V' || e.eligible) && released > start + 16 + lag &&
          released < end && d.slot_days === Math.min(end, days.length) - released)
        end = released
      }
      if (d.admitted) {
        slots.set(e.group, { event: e.event, end })
        earlier.push(e.event)
      }
    }
  }
}
function verifyAllocation(p: Period, z: Ledger) {
  const rows = z.attribution, c = z.capacity
  check(rows.length === p.events.length)
  for (const [i, a] of rows.entries()) {
    check(a.event === p.events[i].event && a.group === p.events[i].group && Object.keys(a.choices).length === books.length &&
      near(a.total, a.C - a.R) && near(a.skip, a.P - a.R) && near(a.refill, a.F - a.P) && near(a.order, a.C - a.F))
  }
  const added = rows.filter(a => a.choices.C.admitted && !a.choices.R.admitted)
  const lost = rows.filter(a => !a.choices.C.admitted && a.choices.R.admitted)
  const common = rows.filter(a => a.choices.C.admitted && a.choices.R.admitted)
  const sessions = (has: (a: Allocation) => boolean) => new Set(rows.flatMap((a, i) => has(a) ? [p.events[i].entry] : []))
  const sparse = (dates: Set<string>) => dates.size < 10 || new Set(Array.from(dates, d => d.slice(0, 7))).size < 4
  const contests = sessions(a => a.choices.R.contest), changed = sessions(a => changes(a, 'C', 'R'))
  const reordered = sessions(a => changes(a, 'C', 'F'))
  check(c.added === added.length && c.filled === added.filter(a => a.choices.C.buys > 0).length && c.lost === lost.length &&
    near(c.new_net, sum(added.map(a => a.C))) && near(c.displaced, -sum(lost.map(a => a.R))) &&
    near(c.common, sum(common.map(a => a.total))) && near(c.total, c.new_net + c.displaced + c.common) &&
    near(c.total, z.economics.spread) && near(c.total, c.skip + c.refill + c.order) &&
    near(c.skip, z.stats.P.profit - z.stats.R.profit) && near(c.refill, z.stats.F.profit - z.stats.P.profit) &&
    near(c.order, z.equal.F.actual) && near(c.priority, z.stats.D.profit - z.stats.R.profit) &&
    near(c.filter, z.equal.D.actual) && near(c.inverse, z.stats.N.profit - z.stats.R.profit) &&
    near(c.hold, z.equal.K.actual) && near(c.universal, z.equal.V.actual) &&
    c.contests === contests.size && c.competing === sessions(a => a.choices.C.contest).size &&
    c.changed === changed.size && c.reordered === reordered.size &&
    c.priority_changed === sessions(a => changes(a, 'D', 'R')).size &&
    c.sparse === sparse(contests) && c.change_sparse === sparse(changed) && c.order_sparse === sparse(reordered))
}
function verifyCosts(p: Period, z: Ledger, ref: Control, tier: Tier, days: string[]) {
  const b = z.benchmarks[ref]
  const ends = days.flatMap((d, i) => days[i + 1]?.slice(0, 7) !== d.slice(0, 7) ? [i] : [])
  check(b.windows.length === z.windows.length && b.months.length === ends.length && b.months.every((m, i) =>
    m.through === days[ends[i]] && m.month === m.through.slice(0, 7) && m.complete === (i < ends.length - 1 || p.through === '2022-10-31') &&
    near(m.active_end, z.months[i].active_end) && m.reference_end > 0 && m.active_end > 0 &&
    (tier !== 'standard' || (near(m.active_end, z.daily.C[ends[i]].nav) && near(m.reference_end, z.daily[ref][ends[i]].nav)))))
  const last = b.months[b.months.length - 1]
  check(near(last.active_end, z.stats.C.nav) && near(last.reference_end, z.stats[ref].nav))
  if (ref === 'R') check(equal(z.months, b.months) && equal(z.economics, b.economics) && equal(z.costs, b.costs))
  const windows = b.windows.map((w, i) => {
    const row = z.windows[i]
    check(w.months === 12 && near(w.active, row.C_profit) && near(w.reference, row[`${ref}_profit`]) &&
      near(w.break_even, w.spread / w.factor) && w.standalone === (i % 12 === 0) && w.standalone === row.standalone && w.start === row.start && w.through === row.through &&
      (ref !== 'R' || (near(w.spread, row.spread) && near(w.factor, row.factor) && near(w.initial_factor, row.initial_factor))))
    return { ...row, factor: w.factor, spread: w.spread, initial_factor: w.initial_factor }
  })
  validateLedger<Book, 'C', Control>(p, { ...z, ...b, windows }, tier, books, 'C', ref)
  for (const [i, c] of b.costs.entries()) {
    const rolls = rolling(z, ref, i), solo = rolls.filter(w => w.standalone)
    check(c.both === (c.profit > 0 && c.edge > 0) && near(c.cash_profit, z.stats.C.profit - c.monthly * b.economics.months / 2 - c.upfront) &&
      near(c.matched_edge, z.equal[ref].matched - c.future) && c.solo_total === solo.length &&
      c.solo_wins === solo.filter(w => w.edge > 0).length &&
      c.both_wins === rolls.filter(w => w.edge > 0 && w.profit > 0).length)
  }
}
function verifyCase(p: Period, tier: Tier, days: string[], batches: number[][]) {
  const z = p.cases[tier], rows = z.attribution
  check(Object.keys(z.benchmarks).length === controls.length && Object.keys(z.stats).length === books.length &&
    Object.keys(z.equal).length === books.length - 1)
  for (const ref of controls) verifyCosts(p, z, ref, tier, days)
  verifyAllocation(p, z)
  for (const b of books) {
    verifyCalendar(p, tier, b, days, batches)
    const stats = z.stats[b], cap = z.efficiency[b]
    const x = b === 'C' ? z.equal.R : z.equal[b]
    const prior = b === 'C' ? x.prior : x.A_prior, post = b === 'C' ? x.post : x.A_post
    const delayed = tier === 'lag_all' || (tier === 'delay' && b === 'C')
    const beyond = delayed ? rows.filter((a, i) => a.choices[b].admitted && p.events[i].dates[1] === null).length : 0
    check(Object.values(stats.issues).every(count) && (stats.issues.late_beyond_window ?? 0) === 3 * beyond &&
      near(stats.profit, sum(rows.map(a => a[b]))) && stats.buys === sum(rows.map(a => a.choices[b].buys)) &&
      [stats.tax, stats.commission, stats.slippage, stats.stamp, stats.transfer].every(v => Number.isFinite(v) && v >= 0) &&
      near(x.prior, z.equal.R.prior) && near(x.post, z.equal.R.post) &&
      near(cap.capital_days, (prior + post) / 2) && same(cap.efficiency, cap.capital_days ? stats.profit * 10000 / cap.capital_days : null))
    if (b !== 'C' && oneSided(tier)) {
      const base = p.cases.standard
      check(equal(stats, base.stats[b]) && rows.every((a, i) => equal(a.choices[b], base.attribution[i].choices[b]) &&
        near(a[b], base.attribution[i][b])))
    }
    if (tier !== 'standard') continue
    const daily = z.daily[b], held = daily.slice(0, -1)
    check(near(prior, sum(held.map(d => d.invested))) &&
      near(stats.mean_exposure, sum(daily.map(d => d.exposure)) / daily.length) &&
      Object.keys(daily[daily.length - 1].positions).length === stats.open_lots)
    if (b !== 'C') check(near(x.common_prior, sum(held.map((d, i) => Math.min(d.invested, z.daily.C[i].invested)))))
  }
}

function verifyControls(p: Period) {
  const z = p.cases.standard, c = z.capacity, q = p.random, v = p.verdict
  const pool = p.events.filter(e => e.qualifies)
  check(q.pool === pool.length && q.planned === pool.filter(e => e.active).length && q.paths === 999 && q.seed === 20261210 &&
    count(q.unique) && q.unique >= 1 && q.unique <= q.paths && count(q.at_least) && q.at_least <= q.paths &&
    count(q.equal) && q.equal <= q.at_least && near(q.target, z.stats.C.profit) &&
    [q.low, q.median, q.high].every(Number.isFinite) && q.low <= q.median && q.median <= q.high && unit(q.median_exposure))
  let countRows = 0
  for (const b of ['C', 'R'] as const) {
    for (const [i, a] of z.attribution.entries()) {
      const e = p.events[i], d = a.choices[b]
      if (!e.qualifies || (b === 'R' && !d.admitted)) continue
      const x = p.influence[countRows++]
      const after = b === 'C' && !e.active && !d.same && d.earlier.length < d.free
      check(x.book === b && x.event === e.event && x.before === d.admitted && x.after === after &&
        near(x.difference, x.profit - z.stats[b].profit) && near(x.difference, x.direct + x.downstream) &&
        near(x.versus, c.total + (b === 'C' ? x.difference : -x.difference)) &&
        (x.after || near(x.direct, -a[b])) && (x.before || x.after || near(x.difference, 0)))
    }
  }
  check(countRows === p.influence.length)
  let masks = 0
  for (const by of ['exclude_year', 'exclude_group'] as const) {
    const keys = new Set(p.events.map(e => by === 'exclude_year' ? e.entry.slice(0, 4) : e.group))
    for (const value of keys) {
      const x = p.omissions.find(t => t.by === by && t.value === value)!
      check(near(x.spread, x.C - x.R) && near(x.hold, x.C - x.K) && near(x.universal, x.C - x.V))
      masks++
    }
  }
  const stop = Math.min(v.profit, v.direction, v.matched) <= 0
  check(masks === p.omissions.length && near(v.profit, z.stats.C.profit) && near(v.direction, c.total) &&
    near(v.matched, z.equal.R.matched) && near(v.skip, c.skip) && near(v.refill, c.refill) && near(v.order, c.order) &&
    v.sparse === (c.sparse || c.change_sparse || c.order_sparse) && v.above_random === (v.profit > q.median) &&
    v.above_simple === (v.profit > z.stats.K.profit && v.profit > z.stats.V.profit) &&
    v.drawdown_flag === (z.stats.C.drawdown > Math.min(z.stats.R.drawdown, .15)) &&
    v.stop === stop && v.status === (stop ? 'stop' : 'insufficient') && v.promotion_allowed === false)
}
export function validate(r: Report) {
  const s = r.source
  check(r.format === 'qp.competition.v1' && r.protocol === protocol && r.historical === true && r.forward_samples === 0 &&
    r.promotion_allowed === false && r.actual_expenses === false && r.initial === 300000 && r.withdrawal === 30000 &&
    r.draws === 10000 && r.block === 4 && r.seed === 20261210 && equal(r.books, books) &&
    pins(r.table_roots, tables) && s.patience_protocol === prior && s.point_in_time === false &&
    [s.patience_digest, s.trades_digest, s.execution_digest, s.industry_root, s.stock_digest, s.etf_digest].every(hash) &&
    Object.keys(r.groups).length === 9 && Object.entries(mapping).every(([code, key]) =>
      r.groups[key][0] === code && typeof r.groups[key][1] === 'string' && !!r.groups[key][1].trim()) &&
    Object.keys(r.bands).length === 2 && r.bands.recent.from === '2024-03-01' && r.bands.recent.through === '2026-11-13' &&
    r.bands.early.from === '2020-01-02' && r.bands.early.through === '2022-10-31')
  for (const p of [r.bands.recent, r.bands.early]) {
    check(count(p.sessions) && p.sessions > 0 && count(p.onsets) && p.events.length <= p.onsets &&
      new Set(p.events.map(e => e.event)).size === p.events.length &&
      p.admitted === p.events.filter(e => e.admission === 'admitted').length &&
      pins(p.parent, anchors) && p.forecast_root === p.parent.confirmation && p.confirmation_root === p.parent.second &&
      Object.keys(p.cases).length === tiers.length)
    const days = p.cases.standard.daily.C.map(d => d.day)
    const batches = verifyOffers(p, days)
    for (const tier of tiers) verifyCase(p, tier, days, batches)
    verifyControls(p)
  }
  const main = r.bands.recent.verdict
  check(near(r.verdict.early_direction, r.bands.early.verdict.direction) &&
    (Object.keys(main) as (keyof Verdict)[]).every(key => main[key] === r.verdict[key]))
}

// The offer and sector rows are flat, with only three floating-point columns.
// Match the producer's sorted, compact JSON, including integral floats and
// small exponents, before binding the close-time evidence to the reservations.
function encoded(row: object) {
  return '{' + Object.entries(row).sort(([a], [b]) => a < b ? -1 : 1).map(([k, v]) => {
    let value = JSON.stringify(v)
    if (typeof v === 'number' && ['share', 'prior_share', 'strength'].includes(k)) {
      if (v !== 0 && v < .0001) value = v.toExponential().replace(/e-(\d)$/, 'e-0$1')
      else if (Number.isInteger(v)) value = v.toFixed(1)
    }
    return JSON.stringify(k) + ':' + value
  }).join(',') + '}'
}
async function verifyDigest(expected: string, content: string) {
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(content))
  check(Array.from(new Uint8Array(bytes), x => x.toString(16).padStart(2, '0')).join('') === expected)
}
async function verifyEvidence(r: Report) {
  const field: string[] = [], offers: string[] = [], decisions: string[] = []
  for (const band of ['recent', 'early'] as const) {
    const p = r.bands[band]
    for (const e of p.events) {
      if (e.order === 1) {
        await verifyDigest(e.field_root, '[' + e.field.map(encoded).join(',') + ']')
        field.push(...e.field.map(row => encoded({ band, signal: e.signal, ...row })))
      }
      const { event, group, signal, entry, origin, share, prior_share, active, strength, order, priority, qualifies, field_root, entry_protocol } = e
      const data = { event, group, signal, entry, origin, share, prior_share, active, strength, order, priority, qualifies, field_root, entry_protocol }
      await verifyDigest(e.evidence, encoded(data))
      offers.push(encoded({ band, ...data, evidence: e.evidence }))
    }
    for (const tier of tiers) for (const { event, group, choices } of p.cases[tier].attribution) {
      for (const book of books) decisions.push(encoded({ band, case: tier, book, event, group, ...choices[book] }))
    }
  }
  for (const [k, rows] of Object.entries({ field, offers, decisions })) {
    await verifyDigest(r.table_roots[k], '[' + rows.join(',') + ']')
  }
}
export async function openCompetition(file: File): Promise<Report> {
  const report = await archive(file, 'competition')
  validate(report)
  await verifyEvidence(report)
  return report
}
