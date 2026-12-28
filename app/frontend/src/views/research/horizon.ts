import { mapping, type Band } from './industry'
import { reasons } from './leaders'
import { validateLedger, type EntryCase } from './entryLedger'
import { archive } from './researchArchive'
import { type State } from './rotation'
import { protocol as relayProtocol, tiers, type Tier } from './relay'

export const protocol = 'cf7f8450528f2ac1ef625fdede9141dfc985dde453c8d7534cc7189bbedb29e9'
export { tiers, type Tier }
export const books = ['R', 'D', 'K', 'F', 'T', 'Q', 'S', 'X'] as const
export const labels = {
  R: '连续退潮后复用', D: '连续退潮后留空', K: '持有 20 日', F: '持有 5 日',
  T: '持有 10 日', Q: '持有 15 日', S: '首遇退潮退出', X: '持有 10 日后复用',
}
export const titles = {
  standard: '标准费用',
  double: '各账佣金、最低额与滑点翻倍',
  adverse: '仅 R 买卖各多 10 基点',
  delay: '仅 R 提前卖出推迟一天',
  lag_all: '全部买入和提前卖出推迟一天',
}
type Book = typeof books[number]
export type Reference = Exclude<Book, 'R'>
type Num = number | null
interface Review {
  offset: number
  asof: string
  sector: Num
  regime: State
  eligible: number
  needed: number
  valid: number
  up: number
  down: number
  flat: number
  trigger: boolean
  universe: string
}
interface Opportunity {
  protocol: string
  event: string
  signal: string
  entry: string
  group: string
  etf: string
  name: string
  origin: string
  admission: keyof typeof reasons
  eligible: number
  codes: string[]
  names: string[]
  reviews: Review[]
  first: Num
  confirmed: Num
  seal: string
  dates: (string | null)[]
  segments: Num[]
  cumulative: Num[]
  tail: Num
  first_tail: Num
  sector_tail: Num
}
interface Group {
  events: number
  triggered: number
  n: number
  wins: number
  mean: Num
  sparse: boolean
}
interface Check extends Group {
  scope: 'admitted' | 'all'
  by: 'exclude_year' | 'exclude_group' | 'first'
  value: string
}
interface Interval { median: Num; low: Num; high: Num; defined: number; draws: number }
interface Test extends Group, Interval {
  months: number
  first_n: number
  first_mean: Num
  first_wins: number
  curve: (Interval & { offset: number; n: number; mean: Num; wins: number; cumulative: Num })[]
}
interface Delta { total: number; exit: number; reuse: number; ten: number }
type Attribution = Record<Book, number> & Delta & {
  event: string
  group: string
  original: boolean
  selected: boolean
  ten_selected: boolean
  buys: number
  exits: number
  released: string | null
}
interface Case extends EntryCase<Book, 'R', 'K'> {
  attribution: Attribution[]
  capacity: Delta & {
    added: number; filled: number; lost: number; freed: number; new_net: number; displaced: number; common: number
  }
}
interface Verdict {
  status: 'stop' | 'insufficient'
  stop: boolean
  profit: number
  direction: number
  matched: number
  exit: number
  reuse: number
  promotion_allowed: false
}
interface Period {
  from: string
  through: string
  sessions: number
  admitted: number
  onsets: number
  events: Opportunity[]
  test: Test
  all_test: Test
  robustness: Check[]
  cases: Record<Tier, Case>
  random: { pool: number; planned: number; paths: number; at_least: number; median: number; unique: number; target: number; seed: number }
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
  source: { relay_digest: string; relay_protocol: string; trades_digest: string }
  bands: Record<Band, Period>
  verdict: Verdict & { early_direction: number }
}

function check(ok: boolean) {
  if (!ok) throw new Error('持有与退出协议或账目核验失败。')
}
const hash = (s: string) => typeof s === 'string' && /^[a-f0-9]{64}$/.test(s)
const name = (s: string) => typeof s === 'string' && !!s.trim() && s.length < 100
const count = (x: number) => Number.isSafeInteger(x) && x >= 0
const near = (a: number, b: number) => Number.isFinite(a) && Number.isFinite(b) && Math.abs(a - b) < 1e-8
const same = (a: Num, b: Num) => a === null || b === null ? a === b : near(a, b)
const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0)
const mean = (xs: number[]) => xs.length ? sum(xs) / xs.length : null
const known = (x: Num): x is number => x !== null
const validReturn = (x: Num) => x === null || (Number.isFinite(x) && x > -1)

function validateEvent(e: Opportunity, days: string[]) {
  const i = days.indexOf(e.entry)
  const reviews = [5, 10, 15].filter(x => i + x <= days.length)
  check(i >= 0 && /^\d{4}-\d\d-\d\d$/.test(e.signal) && new Date(e.signal).toISOString().slice(0, 10) === e.signal &&
    (i ? e.signal === days[i - 1] : e.signal < days[0]) &&
    e.event === e.signal + '/' + e.etf && Object.keys(mapping).includes(e.etf) && mapping[e.etf] === e.group &&
    e.protocol === protocol && name(e.name) && hash(e.seal) && hash(e.origin) && Object.keys(reasons).includes(e.admission) &&
    count(e.eligible) && e.eligible >= 8 && e.codes.length === 3 && new Set(e.codes).size === 3 &&
    e.codes.every(c => typeof c === 'string' && /^(00|60)\d{4}$/.test(c)) && e.names.length === 3 && e.names.every(name) &&
    e.reviews.length === reviews.length && e.dates.length === 5 &&
    e.dates.every((day, j) => day === (days[i + j * 5] ?? null)))
  for (const [j, r] of e.reviews.entries()) {
    const regime = r.sector === null || r.valid < r.needed ? 'unknown' :
      r.sector < 0 && r.down * 2 > r.valid ? 'fade' : r.sector > 0 && r.up * 2 > r.valid ? 'continue' : 'split'
    check(r.offset === reviews[j] && r.asof === days[i + r.offset - 1] && validReturn(r.sector) &&
      r.eligible === e.eligible - 3 && r.needed === Math.max(5, Math.ceil(4 * r.eligible / 5)) &&
      [r.up, r.down, r.flat].every(count) && r.valid === r.up + r.down + r.flat && r.valid <= r.eligible &&
      hash(r.universe) && r.regime === regime && r.trigger === (regime === 'fade' && e.reviews[j - 1]?.regime === 'fade'))
  }
  check(e.first === (e.reviews.find(r => r.regime === 'fade')?.offset ?? null) &&
    e.confirmed === (e.reviews.find(r => r.trigger)?.offset ?? null) &&
    [e.segments, e.cumulative].every(xs => xs.length === 4 &&
      xs.every((v, j) => validReturn(v) && (e.dates[j + 1] !== null || v === null))) &&
    same(e.segments[0], e.cumulative[0]) && [e.tail, e.first_tail, e.sector_tail].every(validReturn) &&
    (e.confirmed !== null && e.dates[4] !== null || (e.tail === null && e.sector_tail === null)) &&
    (e.first !== null && e.dates[4] !== null || e.first_tail === null) &&
    (e.confirmed !== 15 || same(e.tail, e.segments[3])) && (e.first !== 15 || same(e.first_tail, e.segments[3])))
}

function validateInterval(r: Interval, values: number[]) {
  const n = values.length, v = [...values].sort((a, b) => a - b)
  check(same(r.median, n ? (v[Math.floor(n / 2)] + v[Math.floor((n - 1) / 2)]) / 2 : null) &&
    count(r.defined) && r.draws === 10000 && r.defined <= r.draws &&
    (r.defined < 9500 ? r.low === null && r.high === null : n > 0 && Number.isFinite(r.low) && Number.isFinite(r.high) && r.low! <= r.high!))
}
function validateGroup(g: Group, events: Opportunity[]) {
  const values = events.map(e => e.tail).filter(known)
  const months = new Set(events.filter(e => e.tail !== null).map(e => e.entry.slice(0, 7))).size
  check(g.events === events.length && g.triggered === events.filter(e => e.confirmed !== null).length &&
    g.n === values.length && g.wins === values.filter(x => x < 0).length && same(g.mean, mean(values)) &&
    g.sparse === (g.n < 10 || months < 4))
  return { months, values }
}
function validateTest(t: Test, events: Opportunity[]) {
  const { months, values } = validateGroup(t, events)
  validateInterval(t, values)
  const first = events.map(e => e.first_tail).filter(known)
  check(t.months === months && t.first_n === first.length && same(t.first_mean, mean(first)) &&
    t.first_wins === first.filter(x => x < 0).length && t.curve.length === 4)
  const complete = events.filter(e => e.segments.every(known))
  for (const [j, row] of t.curve.entries()) {
    const xs = complete.map(e => e.segments[j]!)
    validateInterval(row, xs)
    check(row.offset === 5 * (j + 1) && row.n === xs.length && row.wins === xs.filter(x => x > 0).length &&
      same(row.mean, mean(xs)) && complete.every(e => known(e.cumulative[j])) &&
      same(row.cumulative, mean(complete.map(e => e.cumulative[j]!))))
  }
}

// Rebuild the original and reusable calendars from the order of events and actual release dates.
// No day receives credit for a same-open liquidation.
function validateCase(p: Period, tier: Tier, days: string[]) {
  const z = p.cases[tier], c = z.capacity
  validateLedger(p, z, tier, books, 'R', 'K')
  const rows = z.attribution
  check(books.every(b => near(z.stats[b].profit, sum(rows.map(a => a[b])))) &&
    rows.length === p.events.length && sum(rows.map(a => a.buys)) === z.stats.R.buys &&
    sum(rows.map(a => a.exits)) <= z.stats.R.sells)
  const byEvent = new Map(rows.map(row => [row.event, row]))
  const original = new Map<string, number>(), reuse = new Map<string, number>()
  const delay = Number(tier === 'lag_all' || tier === 'delay')
  let last = -1
  for (const e of p.events) {
    const a = byEvent.get(e.event)!, i = days.indexOf(e.entry)
    check(last <= i && a.group === e.group && a.original === (e.admission === 'admitted') &&
      near(a.total, a.R - a.K) && near(a.exit, a.D - a.K) && near(a.reuse, a.R - a.D) &&
      near(a.ten, a.X - a.T) && typeof a.ten_selected === 'boolean' && (a.ten_selected || a.X === 0) &&
      (a.original || [a.D, a.K, a.F, a.T, a.Q, a.S].every(x => x === 0)) &&
      count(a.buys) && count(a.exits) && a.exits <= a.buys && a.buys <= 3 &&
      (a.selected || a.buys === 0) && (a.buys > 0 || a.R === 0) && (!a.exits || (e.confirmed !== null &&
        i + e.confirmed + delay < days.length)))
    last = i
    for (const slots of [original, reuse]) {
      for (const [key, end] of slots) if (end <= i) slots.delete(key)
      const why = e.admission === 'thin_market' ? 'thin_market' :
        slots.has(e.group) ? 'overlap' : slots.size >= 3 ? 'capacity' : 'admitted'
      check(slots === original ? e.admission === why : a.selected === (why === 'admitted'))
      if (why === 'admitted') slots.set(e.group, i + 20)
    }
    if (a.released !== null) {
      const released = days.indexOf(a.released)
      check(a.selected && a.exits > 0 && a.exits === a.buys && e.confirmed !== null &&
        released > i + e.confirmed! + delay && released < i + 20)
      reuse.set(e.group, released)
    }
  }
  const added = rows.filter(a => a.selected && !a.original)
  const lost = rows.filter(a => !a.selected && a.original)
  const common = rows.filter(a => a.selected && a.original)
  check(c.added === added.length && c.filled === added.filter(a => a.buys > 0).length &&
    c.lost === lost.length && c.freed === rows.filter(a => a.released !== null).length &&
    near(c.new_net, sum(added.map(a => a.R))) && near(c.displaced, -sum(lost.map(a => a.D))) &&
    near(c.common, sum(common.map(a => a.reuse))) && near(c.reuse, c.new_net + c.displaced + c.common) &&
    near(c.total, z.economics.spread) && near(c.exit, z.stats.D.profit - z.stats.K.profit) &&
    near(c.reuse, z.equal.D.actual) && near(c.ten, z.stats.X.profit - z.stats.T.profit))
}
export function validate(r: Report) {
  check(
    r.format === 'qp.horizon.v1' && r.protocol === protocol && r.historical === true && r.forward_samples === 0 &&
    r.promotion_allowed === false && r.actual_expenses === false && r.initial === 300000 && r.withdrawal === 30000 &&
    r.draws === 10000 && r.block === 4 && r.seed === 20261210 &&
    JSON.stringify(r.books) === JSON.stringify(books) && hash(r.source.relay_digest) &&
    hash(r.source.trades_digest) && r.source.relay_protocol === relayProtocol &&
    r.bands.recent.from === '2024-03-01' && r.bands.recent.through === '2026-11-13' &&
    r.bands.early.from === '2020-01-02' && r.bands.early.through === '2022-10-31'
  )
  for (const p of [r.bands.recent, r.bands.early]) {
    const admitted = p.events.filter(e => e.admission === 'admitted')
    check(count(p.sessions) && p.sessions > 0 && count(p.onsets) && p.events.length <= p.onsets &&
      new Set(p.events.map(e => e.event)).size === p.events.length && admitted.length === p.admitted)
    const base = p.cases.standard, days = base.daily.R.map(d => d.day), q = p.random
    for (const event of p.events) validateEvent(event, days)
    for (const tier of tiers) validateCase(p, tier, days)
    validateTest(p.test, admitted)
    validateTest(p.all_test, p.events)
    const expected = new Set<string>()
    for (const scope of ['admitted', 'all']) {
      for (const k of ['yes', 'no']) expected.add(scope + '/first/' + k)
      for (const e of scope === 'all' ? p.events : admitted) {
        expected.add(scope + '/exclude_group/' + e.group)
        expected.add(scope + '/exclude_year/' + e.entry.slice(0, 4))
      }
    }
    for (const row of p.robustness) {
      check(name(row.value) && expected.delete([row.scope, row.by, row.value].join('/')))
      validateGroup(row, (row.scope === 'all' ? p.events : admitted).filter(e => {
        if (row.by === 'exclude_group') return e.group !== row.value
        if (row.by === 'exclude_year') return e.entry.slice(0, 4) !== row.value
        return (e.first !== null) === (row.value === 'yes')
      }))
    }
    check(expected.size === 0)
    const v = p.verdict
    const stop = base.stats.R.profit <= 0 || base.economics.spread <= 0 || base.equal.K.matched <= 0
    const pool = p.events.filter(e => e.dates[4] !== null)
    check(q.pool === pool.length && q.planned === pool.filter(e => e.confirmed !== null).length &&
      q.paths === 999 && count(q.at_least) && q.at_least <= q.paths && Number.isFinite(q.median) &&
      count(q.unique) && q.unique >= 1 && q.unique <= q.paths && q.seed === r.seed && near(q.target, base.stats.R.profit) &&
      near(v.direction, base.economics.spread) && near(v.profit, base.stats.R.profit) &&
      near(v.matched, base.equal.K.matched) && near(v.exit, base.capacity.exit) && near(v.reuse, base.capacity.reuse) &&
      v.stop === stop && v.status === (stop ? 'stop' : 'insufficient') && v.promotion_allowed === false)
  }
  const main = r.bands.recent.verdict
  check(near(r.verdict.early_direction, r.bands.early.verdict.direction) &&
    r.verdict.promotion_allowed === false && r.verdict.stop === main.stop && r.verdict.status === main.status &&
    near(r.verdict.direction, main.direction) && near(r.verdict.matched, main.matched) &&
    near(r.verdict.exit, main.exit) && near(r.verdict.reuse, main.reuse) && near(r.verdict.profit, main.profit))
}

export async function openHorizon(file: File): Promise<Report> {
  const result = await archive(file, 'horizon')
  validate(result)
  return result
}
