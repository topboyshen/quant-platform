import { mapping, type Band } from './industry'
import { reasons } from './leaders'
import { validateLedger, type EntryCase } from './entryLedger'
import { archive } from './researchArchive'
import { type State } from './rotation'
import { protocol as horizonProtocol, tiers, type Tier } from './horizon'

export const protocol = '3829f5ebb22a7a97d900d150ae7ea5ba04cff74d777fdef859580d764c580b9b'
export { tiers, type Tier }
export const books = ['C', 'K', 'D', 'W', 'E', 'S', 'T', 'Q'] as const
export const labels = {
  C: '连续退潮留最强', K: '持有 20 日', D: '连续退潮全退', W: '连续退潮留最弱',
  E: '连续退潮留上涨席', S: '首次退潮全退', T: '持有 10 日', Q: '持有 15 日',
}
export const titles = {
  standard: '标准费用',
  double: '各账佣金、最低额与滑点翻倍',
  adverse: '仅 C 买卖各多 10 基点',
  delay: '仅 C 提前卖出推迟一天',
  lag_all: '全部买入和提前卖出推迟一天',
}
export type Book = typeof books[number]
export type Reference = Exclude<Book, 'C'>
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
  prior: string
  strength: Num[]
  ready: boolean
  keep: Record<'C' | 'W' | 'E', string[]>
  dates: (string | null)[]
  curve: Num[]
  moves: Num[]
  whole: Num
  big: boolean | null
  complete: boolean
  best: Num
  top3: Num
  residual: Num
  tail: Num
  edge: Num
}
interface Group {
  events: number
  n: number
  big: number
  pairs: number
  wins: number
  edge: Num
  sparse: boolean
}
interface Check extends Group {
  scope: 'admitted' | 'all'
  by: 'exclude_year' | 'exclude_group'
  value: string
}
interface Test extends Group {
  months: number
  complete: number
  huge: number
  big_complete: number
  mean: Num
  residual: Num
  big_mean: Num
  big_residual: Num
  triggered: number
  ready: number
  low: Num
  high: Num
  defined: number
  draws: number
  profile: { day: number; n: number; mean: Num; median: Num; positive: number; big_mean: Num; peaks: number }[]
}
type Attribution = Record<Book, number> & {
  event: string
  group: string
  total: number
  retained: number
  exit: number
  big: boolean | null
  buys: number
  exits: number
}
interface Contribution { key: string; net: number }
interface Concentration {
  n: number
  winners: number
  positive: number
  negative: number
  net: number
  top1: number
  top3: number
  top5: number
  share: Num
  hhi: Num
  effective: Num
  without: number
  leaders: Contribution[]
}
interface Focus {
  events: Concentration
  days: Concentration
  big_net: number
  other_net: number
  unknown_net: number
  capture: Num
  kept: number
  missed: number
}
interface Case extends EntryCase<Book, 'C', 'K'> {
  attribution: Attribution[]
  focus: Record<Book, Focus>
}
interface Verdict {
  status: 'stop' | 'insufficient'
  stop: boolean
  profit: number
  direction: number
  matched: number
  retained: number
  exit: number
  sparse: boolean
  above_random: boolean
  above_simple: boolean
  drawdown_flag: boolean
  promotion_allowed: false
}
interface Period {
  from: string
  through: string
  sessions: number
  admitted: number
  onsets: number
  forecast_root: string
  events: Opportunity[]
  test: Test
  all_test: Test
  robustness: Check[]
  cases: Record<Tier, Case>
  random: {
    pool: number; planned: number; paths: number; at_least: number; median: number; unique: number; target: number
    seed: number; equal: number; low: number; high: number; median_exposure: number
  }
  impact: Record<'C' | 'K', { count: number; excluded: string[]; static: number; profit: number; downstream: number }[]>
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
  source: { horizon_digest: string; horizon_protocol: string; trades_digest: string }
  bands: Record<Band, Period>
  verdict: Verdict & { early_direction: number }
}

function check(ok: boolean) {
  if (!ok) throw new Error('大行情捕获协议或账目核验失败。')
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
    e.reviews.length === reviews.length && e.dates.length === 21 &&
    e.dates.every((day, j) => day === (days[i + j] ?? null)))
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
    hash(e.prior) && e.strength.length === 3 && e.strength.every(validReturn) &&
    (e.confirmed !== null || e.strength.every(v => v === null)) &&
    e.ready === (e.confirmed !== null && e.strength.every(known)))
  const ranked = [0, 1, 2].sort((a, b) => e.strength[b]! - e.strength[a]! || e.codes[a].localeCompare(e.codes[b]))
  const positive = e.codes.filter((_, j) => e.strength[j]! > 0)
  for (const b of ['C', 'W', 'E'] as const) {
    const expected = !e.ready ? e.codes : b === 'E' ? positive : [e.codes[ranked[b === 'C' ? 0 : 2]]]
    check(JSON.stringify(e.keep[b]) === JSON.stringify(expected))
  }

  check(e.curve.length === 20 && e.moves.length === 20 && e.curve.every((v, j) => {
    const prev = j ? e.curve[j - 1] : 0
    return validReturn(v) && (e.dates[j + 1] !== null || v === null) &&
      same(e.moves[j], v === null || prev === null ? null : v - prev)
  }) && same(e.whole, e.curve[19]) && e.big === (e.whole === null ? null : Number(e.whole.toFixed(14)) >= .1) &&
    e.complete === e.moves.every(known) && validReturn(e.tail) && (e.edge === null || Number.isFinite(e.edge)) &&
    (e.confirmed !== null && e.dates[20] !== null || e.tail === null) &&
    (e.edge !== null) === (e.ready && e.tail !== null))
  const sorted = e.moves.map((v, j) => ({ v: v ?? 0, day: j + 1 })).filter(r => r.v > 0).sort((a, b) => b.v - a.v)
  const top = sum(sorted.slice(0, 3).map(row => row.v))
  check(e.best === (e.complete ? sorted[0]?.day ?? null : null) && same(e.top3, e.complete ? top : null) &&
    same(e.residual, e.complete ? e.whole! - top : null))
}

function validateGroup(g: Group, events: Opportunity[]) {
  const values = events.map(e => e.edge).filter(known)
  const months = new Set(events.filter(e => e.edge !== null).map(e => e.entry.slice(0, 7))).size
  check(g.events === events.length && g.n === events.filter(e => e.whole !== null).length &&
    g.big === events.filter(e => e.big).length && g.pairs === values.length &&
    g.wins === values.filter(x => x > 0).length && same(g.edge, mean(values)) &&
    g.sparse === (g.pairs < 10 || months < 4))
  return months
}
function validateTest(t: Test, events: Opportunity[]) {
  const complete = events.filter(e => e.complete), big = complete.filter(e => e.big)
  const n = complete.length
  check(t.months === validateGroup(t, events) && t.complete === n && t.big_complete === big.length &&
    t.huge === events.filter(e => e.whole !== null && Number(e.whole.toFixed(14)) >= .2).length &&
    same(t.mean, mean(complete.map(e => e.whole!))) && same(t.residual, mean(complete.map(e => e.residual!))) &&
    same(t.big_mean, mean(big.map(e => e.whole!))) && same(t.big_residual, mean(big.map(e => e.residual!))) &&
    t.triggered === events.filter(e => e.confirmed !== null).length && t.ready === events.filter(e => e.ready).length &&
    count(t.defined) && t.draws === 10000 && t.defined <= t.draws && t.profile.length === 20 &&
    (t.defined < 9500 ? t.low === null && t.high === null : t.pairs > 0 && Number.isFinite(t.low) && Number.isFinite(t.high) && t.low! <= t.high!))
  for (const [j, row] of t.profile.entries()) {
    const xs = complete.map(e => e.moves[j]!).sort((a, b) => a - b)
    check(row.day === j + 1 && row.n === n && row.positive === xs.filter(x => x > 0).length &&
      same(row.mean, mean(xs)) && same(row.median, n ? (xs[Math.floor(n / 2)] + xs[Math.floor((n - 1) / 2)]) / 2 : null) &&
      same(row.big_mean, mean(big.map(e => e.moves[j]!))) && row.peaks === big.filter(e => e.best === j + 1).length)
  }
}

function concentration(x: Concentration, net: number, n: number, rows?: Contribution[]) {
  check(x.n === n && count(x.winners) && x.winners <= n && near(x.net, net) &&
    x.positive >= 0 && x.negative <= 0 && near(x.positive + x.negative, x.net) &&
    x.leaders.length === Math.min(5, x.winners) && x.leaders.every(r => name(r.key) && r.net > 0) &&
    near(x.top1, x.leaders[0]?.net ?? 0) && near(x.top3, sum(x.leaders.slice(0, 3).map(r => r.net))) &&
    near(x.top5, sum(x.leaders.map(r => r.net))) && x.top5 <= x.positive + 1e-8 &&
    same(x.share, x.positive ? x.top3 / x.positive : null) && near(x.without, net - x.top3) &&
    (x.positive ? x.hhi !== null && x.hhi > 0 && x.hhi <= 1 && same(x.effective, 1 / x.hhi) :
      x.hhi === null && x.effective === null && !x.winners))
  if (rows) {
    const wins = rows.filter(r => r.net > 0).sort((a, b) => b.net - a.net || a.key.localeCompare(b.key))
    check(x.winners === wins.length && near(x.positive, sum(wins.map(r => r.net))) &&
      same(x.hhi, x.positive ? sum(wins.map(r => (r.net / x.positive) ** 2)) : null) &&
      x.leaders.every((r, i) => wins[i].key === r.key && near(wins[i].net, r.net)))
  }
}

function validateCase(p: Period, tier: Tier, admitted: Opportunity[], days: string[]) {
  const z = p.cases[tier], rows = z.attribution
  validateLedger(p, z, tier, books, 'C', 'K')
  const byEvent = new Map(rows.map(row => [row.event, row]))
  check(rows.length === admitted.length && sum(rows.map(a => a.buys)) === z.stats.C.buys &&
    sum(rows.map(a => a.exits)) <= z.stats.C.sells)
  for (const e of admitted) {
    const a = byEvent.get(e.event)!
    const delay = Number(tier === 'lag_all' || tier === 'delay')
    check(a.group === e.group && a.big === e.big && near(a.total, a.C - a.K) &&
      near(a.retained, a.C - a.D) && near(a.exit, a.D - a.K) && count(a.buys) && a.buys <= 3 &&
      count(a.exits) && a.exits <= Math.min(2, a.buys) && (a.buys > 0 || a.C === 0) &&
      (!a.exits || (e.ready && e.dates[e.confirmed! + delay] !== null)))
  }
  const top = new Set(z.focus.K.days.leaders.slice(0, 3).map(r => r.key))
  for (const b of books) {
    const f = z.focus[b], ref = z.focus.K, net = z.stats[b].profit
    const total = (big: boolean | null) => sum(rows.filter(a => a.big === big).map(a => a[b]))
    check(near(net, sum(rows.map(a => a[b]))) && near(f.big_net, total(true)) &&
      near(f.other_net, total(false)) && near(f.unknown_net, total(null)) &&
      f.kept === rows.filter(a => a.big && a[b] > 0).length &&
      same(f.capture, ref.big_net > 0 ? f.big_net / ref.big_net : null) && Number.isFinite(f.missed))
    const daily = tier === 'standard' ? z.daily[b].map(d => ({
      key: d.day, net: Math.round((d.nav - d.opening) * 100) / 100,
    })) : undefined
    concentration(f.events, net, rows.length, rows.map(a => ({ key: a.event, net: a[b] })))
    concentration(f.days, net, days.length, daily)
    if (daily) check(near(f.missed, sum(daily.filter(d => top.has(d.key)).map(d => d.net))))
  }
}
export function validate(r: Report) {
  check(
    r.format === 'qp.capture.v1' && r.protocol === protocol && r.historical === true && r.forward_samples === 0 &&
    r.promotion_allowed === false && r.actual_expenses === false && r.initial === 300000 && r.withdrawal === 30000 &&
    r.draws === 10000 && r.block === 4 && r.seed === 20261210 &&
    JSON.stringify(r.books) === JSON.stringify(books) && hash(r.source.horizon_digest) &&
    hash(r.source.trades_digest) && r.source.horizon_protocol === horizonProtocol &&
    r.bands.recent.from === '2024-03-01' && r.bands.recent.through === '2026-11-13' &&
    r.bands.early.from === '2020-01-02' && r.bands.early.through === '2022-10-31'
  )
  for (const p of [r.bands.recent, r.bands.early]) {
    const admitted = p.events.filter(e => e.admission === 'admitted')
    check(count(p.sessions) && p.sessions > 0 && count(p.onsets) && p.events.length <= p.onsets &&
      new Set(p.events.map(e => e.event)).size === p.events.length && admitted.length === p.admitted)
    const base = p.cases.standard, days = base.daily.C.map(d => d.day), q = p.random
    check(hash(p.forecast_root))
    const slots = new Map<string, number>()
    let last = -1
    for (const e of p.events) {
      validateEvent(e, days)
      const i = days.indexOf(e.entry)
      for (const [key, end] of slots) if (end <= i) slots.delete(key)
      const why = e.admission === 'thin_market' ? 'thin_market' :
        slots.has(e.group) ? 'overlap' : slots.size >= 3 ? 'capacity' : 'admitted'
      check(i >= last && e.admission === why)
      if (why === 'admitted') slots.set(e.group, i + 20)
      last = i
    }
    for (const tier of tiers) validateCase(p, tier, admitted, days)
    for (const b of ['C', 'K'] as const) {
      const rows = p.impact[b], x = base.focus[b].events
      check(rows.length === 3 && rows.every((row, i) => row.count === [1, 3, 5][i] &&
        JSON.stringify(row.excluded) === JSON.stringify(x.leaders.slice(0, row.count).map(r => r.key)) &&
        near(row.static, x.net - [x.top1, x.top3, x.top5][i]) && near(row.downstream, row.profit - row.static)))
    }
    validateTest(p.test, admitted)
    validateTest(p.all_test, p.events)
    const expected = new Set<string>()
    for (const scope of ['admitted', 'all']) {
      for (const e of scope === 'all' ? p.events : admitted) {
        expected.add(scope + '/exclude_group/' + e.group)
        expected.add(scope + '/exclude_year/' + e.entry.slice(0, 4))
      }
    }
    for (const row of p.robustness) {
      check(name(row.value) && expected.delete([row.scope, row.by, row.value].join('/')))
      validateGroup(row, (row.scope === 'all' ? p.events : admitted).filter(e =>
        row.by === 'exclude_group' ? e.group !== row.value : e.entry.slice(0, 4) !== row.value))
    }
    check(expected.size === 0)
    const v = p.verdict
    const stop = base.stats.C.profit <= 0 || base.economics.spread <= 0 || base.equal.K.matched <= 0
    const pool = admitted.filter(e => e.ready && e.dates[e.confirmed!] !== null)
    check(q.pool === pool.length && q.planned === pool.length &&
      q.paths === 999 && count(q.at_least) && q.at_least <= q.paths && Number.isFinite(q.median) &&
      count(q.unique) && q.unique >= 1 && q.unique <= q.paths && q.seed === r.seed && near(q.target, base.stats.C.profit) &&
      near(v.direction, base.economics.spread) && near(v.profit, base.stats.C.profit) &&
      near(v.matched, base.equal.K.matched) && near(v.retained, base.equal.D.actual) &&
      count(q.equal) && q.equal <= q.at_least && Number.isFinite(q.low) && Number.isFinite(q.high) &&
      q.low <= q.median && q.median <= q.high && Number.isFinite(q.median_exposure) && q.median_exposure >= 0 &&
      near(v.exit, base.stats.D.profit - base.stats.K.profit) && v.above_random === (v.profit > q.median) &&
      v.above_simple === (['K', 'D', 'W', 'E'] as const).every(b => v.profit > base.stats[b].profit) &&
      v.drawdown_flag === (base.stats.C.drawdown > Math.min(base.stats.K.drawdown, .15)) &&
      v.sparse === p.test.sparse && v.stop === stop && v.status === (stop ? 'stop' : 'insufficient') && v.promotion_allowed === false)
  }
  const main = r.bands.recent.verdict
  check(near(r.verdict.early_direction, r.bands.early.verdict.direction) &&
    (Object.keys(main) as (keyof Verdict)[]).every(key => main[key] === r.verdict[key]))
}

export async function openCapture(file: File): Promise<Report> {
  const result = await archive(file, 'capture')
  validate(result)
  return result
}
