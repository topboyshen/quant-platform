import { mapping, type Band } from './industry'
import { reasons } from './leaders'
import { validateLedger, type EntryCase } from './entryLedger'
import { archive } from './researchArchive'
import { type State } from './rotation'
import { tiers, type Tier } from './horizon'
import { protocol as captureProtocol } from './capture'

export const protocol = '654400b3b3dce0e2aa24e267c0287e9dbd13f9dcc883daf4029cd2310883b89e'
export { tiers, type Tier }
export const books = ['B', 'K', 'L', 'I', 'F', 'A', 'C', 'T', 'Q'] as const
export const labels = {
  B: '留蓄势、退走弱', K: '持有 20 日', L: '可判落后全退', I: '留走弱、退蓄势',
  F: 'B 加二次确认', A: '落后等二次确认', C: '连续退潮留最强', T: '持有 10 日', Q: '持有 15 日',
}
export const states = { coil: '蓄势', weak: '走弱', clear: '十日不亏', unknown: '证据不足' }
type Signal = keyof typeof states
export const titles = {
  standard: '标准费用',
  double: '各账佣金、最低额与滑点翻倍',
  adverse: '仅 B 买卖各多 10 基点',
  delay: '仅 B 提前卖出推迟一天',
  lag_all: '全部买入和提前卖出推迟一天',
}
export type Book = typeof books[number]
export type Reference = Exclude<Book, 'B'>
type Num = number | null
interface Scan {
  curve: Num[]
  peak: Num
  pace: Num
  observed: number
  recover: Num
  burst: Num
  reach: Num
}
interface Span { high: number; low: number; width: number }
interface Review {
  sector: Num
  regime: State
  eligible: number
  needed: number
  valid: number
  up: number
  down: number
  flat: number
  universe: string
  sector_prices: number[]
}
export interface Opportunity extends Scan {
  protocol: string
  event: string
  signal: string
  entry: string
  group: string
  etf: string
  name: string
  origin: string
  admission: keyof typeof reasons
  codes: string[]
  names: string[]
  seal: string
  asof: string | null
  peer_asof: string | null
  review: Review
  state: Signal
  prefix: Num[]
  ten: Num
  losing: boolean | null
  eligible: boolean
  left: Span | null
  right: Span | null
  tight: boolean | null
  floor: boolean | null
  breadth: boolean | null
  votes: Num
  dates: (string | null)[]
  whole: Num
  big: boolean | null
  complete: boolean
  bridge: Num
  tail: Num
  after: Num
  later: Scan & { event: string; prior: string; seal: string; asof: string | null; active: boolean | null }
}
interface Group {
  events: number; n: number; big: number; rate: Num; complete: number
  tails: number; tail: Num; median: Num; positive: number; bridge: Num; after: Num
  burst: number; burst_n: number; reached: number; reached_n: number; recovered: number; recovered_n: number
  before: number; before_entry: number
}
interface Score {
  events: number; eligible: number; n: number; months: number; big: number; kept: number
  hit: number; miss: number; false_keep: number; correct_exit: number
  base: Num; precision: Num; recall: Num; exit_rate: Num; lift: Num; edge: Num; sparse: boolean
}
interface Interval { coil: number; weak: number; low: Num; high: Num; defined: number; draws: number }
interface Test extends Score {
  prior_big: number; prior_complete: number; losing: number; unrated: number; ten_unknown: number
  probability: Num
  rate_interval: Interval
  tail_interval: Interval
  groups: Record<Signal, Group>
  scores: Group[]
  stages: Record<'fast' | 'slow' | 'incomplete', Group>
  profile: { day: number; n: number; state: Signal; mean: Num; reach: number; burst: number; recover: number }[]
}
type Split = Record<Book, number> & {
  state: Signal; big: boolean | null; wait: number; exit: number; total: number
}
export interface Ledger extends EntryCase<Book, 'B', 'K'> {
  attribution: (Split & { event: string; group: string; buys: number; exits: number })[]
  breakdown: (Split & { n: number })[]
}
interface Verdict {
  status: 'stop' | 'insufficient'
  stop: boolean
  profit: number
  direction: number
  matched: number
  wait: number
  positive_screen: boolean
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
  confirmation_root: string
  parent: Record<string, string>
  events: Opportunity[]
  test: Test
  all_test: Test
  robustness: (Score & { by: 'exclude_group' | 'exclude_year'; scope: 'all' | 'admitted'; value: string })[]
  cases: Record<Tier, Ledger>
  random: {
    pool: number; planned: number; paths: number; at_least: number; median: number; unique: number; target: number
    seed: number; equal: number; low: number; high: number; median_exposure: number
  }
  influence: { event: string; state: Signal; profit: number; difference: number; direct: number; downstream: number; versus: number }[]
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
  source: { capture_digest: string; capture_protocol: string; trades_digest: string }
  bands: Record<Band, Period>
  verdict: Verdict & { early_direction: number }
}

function check(ok: boolean) {
  if (!ok) throw new Error('蓄势与加速协议或账目核验失败。')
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

const ratio = (n: number, d: number) => d ? n / d : null
const gap = (a: Num, b: Num) => a === null || b === null ? null : a - b
const large = (x: number) => Number(x.toFixed(14)) >= .10

function checkRange(span: Span | null, points: Num[]) {
  if (!points.every(known)) return check(span === null)
  const low = Math.min(...points), high = Math.max(...points)
  check(!!span && span.low === low && span.high === high && span.width === high - low)
}
function validateScan(s: Scan) {
  const j = s.curve.indexOf(null)
  const v = s.curve.slice(0, j < 0 ? undefined : j) as number[]
  const peak = v.length < 11 ? null : Math.max(...v.slice(0, 11))
  const pace = peak === null ? null : Math.max(0, ...v.slice(2, 11).map((x, i) => x - v[i]))
  const first = (pass: (x: number, i: number) => boolean) => {
    const day = v.findIndex((x, i) => i > 10 && pass(x, i))
    return day < 0 ? null : day
  }
  check(s.observed === Math.max(0, v.length - 11) && same(s.peak, peak) && same(s.pace, pace) &&
    s.recover === first(x => x >= 0) && s.reach === first(large) &&
    s.burst === first((x, i) => x > peak! && x - v[i - 2] > pace!))
}
export function validateEvent(e: Opportunity, days: string[]) {
  const i = days.indexOf(e.entry)
  check(i >= 0 && /^\d{4}-\d\d-\d\d$/.test(e.signal) && new Date(e.signal).toISOString().slice(0, 10) === e.signal &&
    (i ? e.signal === days[i - 1] : e.signal < days[0]) &&
    e.event === e.signal + '/' + e.etf && Object.keys(mapping).includes(e.etf) && mapping[e.etf] === e.group &&
    e.protocol === protocol && name(e.name) && hash(e.seal) && hash(e.origin) && Object.keys(reasons).includes(e.admission) &&
    e.codes.length === 3 && new Set(e.codes).size === 3 &&
    e.codes.every(c => typeof c === 'string' && /^(00|60)\d{4}$/.test(c)) && e.names.length === 3 && e.names.every(name) &&
    e.dates.length === 21 &&
    e.dates.every((day, j) => day === (days[i + j] ?? null)))
  const r = e.review
  const regime = r.sector === null || r.valid < r.needed ? 'unknown' :
    r.sector < 0 && r.down * 2 > r.valid ? 'fade' : r.sector > 0 && r.up * 2 > r.valid ? 'continue' : 'split'
  check(e.asof === e.dates[10] && e.peer_asof === e.dates[9] && validReturn(r.sector) &&
    count(r.eligible) && r.eligible >= 5 && r.needed === Math.max(5, Math.ceil(4 * r.eligible / 5)) &&
    [r.up, r.down, r.flat].every(count) && r.valid === r.up + r.down + r.flat && r.valid <= r.eligible &&
    hash(r.universe) && r.regime === regime && (r.sector_prices.length === 0 || r.sector_prices.length === 6) &&
    r.sector_prices.every(x => Number.isFinite(x) && x > 0) &&
    same(r.sector, r.sector_prices.length ? r.sector_prices[5] / r.sector_prices[0] - 1 : null))
  const c = e.curve, t = e.later
  check(c.length === 21 && c.every((x, j) => validReturn(x) && (x === null || (e.dates[j] !== null && c[0] === 0))) &&
    e.prefix.length === 11 && e.prefix.every((x, j) => x === c[j]) && e.ten === c[10] &&
    t.event === e.event && hash(t.seal) && t.prior === e.seal && t.asof === e.dates[15] &&
    t.curve.length === 16 && t.curve.every((x, j) => x === c[j]))
  checkRange(e.left, c.slice(0, 6))
  checkRange(e.right, c.slice(5, 11))
  const votes = [e.tight, e.floor, e.breadth]
  const state = e.losing === false ? 'clear' : e.losing === null || e.votes === null ? 'unknown' :
    e.votes >= 2 ? 'coil' : 'weak'
  check(e.losing === (e.ten === null ? null : e.ten < 0) &&
    e.tight === (e.left && e.right ? e.right.width < e.left.width : null) &&
    e.floor === (e.left && e.right ? e.right.low >= e.left.low : null) &&
    e.breadth === (regime === 'unknown' ? null : regime === 'continue') &&
    e.votes === (votes.includes(null) ? null : votes.filter(Boolean).length) &&
    e.state === state && e.eligible === (state === 'weak' || state === 'coil'))
  validateScan(t)
  validateScan(e)
  const tail = (start: Num) => start === null || c[20] === null ? null : (1 + c[20]) / (1 + start) - 1
  check(t.active === (t.observed === 5 && t.asof ? t.burst !== null : null) &&
    e.complete === c.every(known) && e.whole === c[20] && e.big === (e.whole === null ? null : large(e.whole)) &&
    same(e.bridge, gap(c[11], c[10])) && same(e.tail, tail(c[11])) && same(e.after, tail(c[16])))
}

function checkScore(g: Score, rows: Opportunity[]) {
  const eligible = rows.filter(e => e.eligible), dated = eligible.filter(e => e.big !== null)
  const keep = dated.filter(e => e.state === 'coil'), exit = dated.filter(e => e.state === 'weak')
  const hit = keep.filter(e => e.big).length, miss = exit.filter(e => e.big).length
  const months = new Set(dated.map(e => e.entry.slice(0, 7))).size
  const tail = (a: Opportunity[]) => mean(a.map(e => e.tail).filter(known))
  check(g.events === rows.length && g.eligible === eligible.length && g.n === dated.length &&
    g.months === months && g.kept === keep.length && g.big === hit + miss && g.hit === hit && g.miss === miss &&
    g.false_keep === keep.length - hit && g.correct_exit === exit.length - miss &&
    same(g.base, ratio(g.big, g.n)) && same(g.precision, ratio(hit, g.kept)) &&
    same(g.exit_rate, ratio(miss, exit.length)) && same(g.recall, ratio(hit, g.big)) &&
    same(g.lift, gap(g.precision, g.exit_rate)) && same(g.edge, gap(tail(keep), tail(exit))) &&
    g.sparse === (Math.min(g.kept, exit.length) < 10 || g.big < 5 || months < 4))
}
function checkGroup(g: Group, rows: Opportunity[]) {
  const big = rows.filter(e => e.big), complete = rows.filter(e => e.complete)
  const tails = rows.map(e => e.tail).filter(known).sort((a, b) => a - b)
  const middle = Math.floor(tails.length / 2)
  const median = tails.length ? (tails[middle] + tails[Math.floor((tails.length - 1) / 2)]) / 2 : null
  check(g.events === rows.length && g.n === rows.filter(e => e.big !== null).length &&
    g.complete === complete.length && g.big === big.length && same(g.rate, ratio(g.big, g.n)) &&
    g.tails === tails.length && same(g.tail, mean(tails)) && same(g.median, median) &&
    g.positive === tails.filter(t => t > 0).length && same(g.after, mean(rows.map(e => e.after).filter(known))) &&
    same(g.bridge, mean(rows.map(e => e.bridge).filter(known))) &&
    g.before === big.filter(e => e.burst !== null && e.reach !== null && e.burst < e.reach).length &&
    g.before_entry === big.filter(e => e.later.active && e.reach !== null && e.reach > 16).length)
  for (const [key, col] of [['burst', 'burst'], ['reach', 'reached'], ['recover', 'recovered']] as const) {
    check(g[col] === rows.filter(e => e[key] !== null).length &&
      g[`${col}_n` as const] === rows.filter(e => e[key] !== null || e.complete).length)
  }
}
function checkTest(t: Test, rows: Opportunity[]) {
  checkScore(t, rows)
  const selected = rows.filter(e => e.eligible), losing = rows.filter(e => e.losing)
  const past = losing.filter(e => e.complete)
  const comb = (n: number, k: number) => {
    if (n < k || k < 0) return 0
    let product = 1
    for (let i = 0; i < Math.min(k, n - k); i++) product *= (n - i) / (i + 1)
    return product
  }
  let hits = 0
  for (let j = t.hit; j <= Math.min(t.kept, t.big); j++) hits += comb(t.big, j) * comb(t.n - t.big, t.kept - j)
  check(t.losing === losing.length && t.unrated === t.losing - t.eligible &&
    t.ten_unknown === rows.filter(e => e.losing === null).length && t.prior_complete === past.length &&
    t.prior_big === past.filter(e => e.big).length && t.scores.length === 4 && t.profile.length === 20 &&
    same(t.probability, !t.big || !t.kept || t.n === t.kept || t.big === t.n ? null : hits / comb(t.n, t.kept)))
  for (const state of Object.keys(states) as Signal[]) checkGroup(t.groups[state], rows.filter(e => e.state === state))
  t.scores.forEach((g, i) => checkGroup(g, selected.filter(e => e.votes === i)))
  checkGroup(t.stages.fast, selected.filter(e => e.later.active))
  checkGroup(t.stages.slow, selected.filter(e => e.later.active === false))
  checkGroup(t.stages.incomplete, selected.filter(e => e.later.active === null))
  t.profile.forEach((row, i) => {
    const day = 11 + Math.floor(i / 2)
    const seen = selected.filter(e => e.state === row.state && e.observed >= day - 10)
    check(row.day === day && row.state === (i % 2 ? 'weak' : 'coil') && row.n === seen.length &&
      same(row.mean, mean(seen.map(e => e.curve[day]!))))
    for (const k of ['burst', 'recover', 'reach'] as const) {
      check(row[k] === seen.filter(e => e[k] !== null && e[k] <= day).length)
    }
  })
  for (const z of [t.rate_interval, t.tail_interval]) {
    check(z.draws === 10000 && count(z.coil) && count(z.weak) && z.coil <= t.kept && z.weak <= t.n - t.kept &&
      count(z.defined) && z.defined <= z.draws && (z.defined < 9500 ? z.low === null && z.high === null :
        z.low !== null && z.high !== null && Number.isFinite(z.low) && Number.isFinite(z.high) && z.low <= z.high))
  }
}

function validateCase(p: Period, tier: Tier, admitted: Opportunity[]) {
  const z = p.cases[tier], rows = z.attribution
  validateLedger(p, z, tier, books, 'B', 'K')
  const byEvent = new Map(rows.map(row => [row.event, row]))
  check(rows.length === admitted.length && sum(rows.map(a => a.buys)) === z.stats.B.buys &&
    sum(rows.map(a => a.exits)) <= z.stats.B.sells && z.breakdown.length === 12)
  for (const e of admitted) {
    const a = byEvent.get(e.event)!
    const delay = Number(tier === 'lag_all' || tier === 'delay')
    check(a.group === e.group && a.state === e.state && a.big === e.big && near(a.total, a.B - a.K) &&
      near(a.wait, a.B - a.L) && near(a.exit, a.L - a.K) && count(a.buys) && a.buys <= 3 &&
      count(a.exits) && a.exits <= a.buys && (a.buys > 0 || a.B === 0) &&
      (!a.exits || (e.state === 'weak' && e.dates[11 + delay] !== null)))
  }
  for (const b of books) {
    check(near(z.stats[b].profit, sum(rows.map(a => a[b]))))
    if ((tier === 'delay' || tier === 'adverse') && b !== 'B') check(z.stats[b].seal === p.cases.standard.stats[b].seal)
  }
  for (const state of Object.keys(states)) {
    for (const big of [true, false, null]) {
      const subtotal = z.breakdown.find(a => a.state === state && a.big === big)!
      const part = rows.filter(a => a.state === state && a.big === big)
      const keys = [...books, 'total', 'wait', 'exit'] as const
      check(subtotal.n === part.length && keys.every(k => near(subtotal[k], sum(part.map(a => a[k])))))
    }
  }
}
export function validate(r: Report) {
  check(
    r.format === 'qp.rebound.v1' && r.protocol === protocol && r.historical === true && r.forward_samples === 0 &&
    r.promotion_allowed === false && r.actual_expenses === false && r.initial === 300000 && r.withdrawal === 30000 &&
    r.draws === 10000 && r.block === 4 && r.seed === 20261210 &&
    JSON.stringify(r.books) === JSON.stringify(books) && hash(r.source.capture_digest) &&
    hash(r.source.trades_digest) && r.source.capture_protocol === captureProtocol &&
    r.bands.recent.from === '2024-03-01' && r.bands.recent.through === '2026-11-13' &&
    r.bands.early.from === '2020-01-02' && r.bands.early.through === '2022-10-31'
  )
  for (const p of [r.bands.recent, r.bands.early]) {
    const admitted = p.events.filter(e => e.admission === 'admitted')
    check(count(p.sessions) && p.sessions > 0 && count(p.onsets) && p.events.length <= p.onsets &&
      new Set(p.events.map(e => e.event)).size === p.events.length && admitted.length === p.admitted)
    const base = p.cases.standard, days = base.daily.B.map(d => d.day), q = p.random
    check(hash(p.forecast_root) && hash(p.confirmation_root) && Object.keys(p.parent).length === 6 &&
      Object.values(p.parent).every(hash) && Object.keys(r.table_roots).length === 24 && Object.values(r.table_roots).every(hash))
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
    for (const tier of tiers) validateCase(p, tier, admitted)
    checkTest(p.test, admitted)
    checkTest(p.all_test, p.events)
    let checks = 0
    for (const scope of ['admitted', 'all'] as const) {
      const rows = scope === 'all' ? p.events : admitted
      for (const by of ['exclude_year', 'exclude_group'] as const) {
        const key = (e: Opportunity) => by === 'exclude_year' ? e.entry.slice(0, 4) : e.group
        for (const value of new Set(rows.map(key))) {
          checkScore(p.robustness.find(t => t.by === by && t.value === value && t.scope === scope)!,
            rows.filter(e => key(e) !== value))
          checks++
        }
      }
    }
    const v = p.verdict, stop = Math.min(v.profit, v.matched, v.direction) <= 0
    const pool = admitted.filter(e => e.eligible && e.dates[11] !== null)
    check(checks === p.robustness.length && p.influence.length === pool.length && q.pool === pool.length &&
      q.planned === pool.filter(e => e.state === 'coil').length &&
      v.positive_screen === ([p.test.lift, p.test.edge].every(x => x !== null && x > 0)) &&
      q.paths === 999 && count(q.at_least) && q.at_least <= q.paths && Number.isFinite(q.median) &&
      count(q.unique) && q.unique >= 1 && q.unique <= q.paths && q.seed === r.seed && near(q.target, base.stats.B.profit) &&
      near(v.direction, base.economics.spread) && near(v.profit, base.stats.B.profit) &&
      near(v.matched, base.equal.K.matched) && near(v.wait, base.equal.L.actual) &&
      count(q.equal) && q.equal <= q.at_least && Number.isFinite(q.low) && Number.isFinite(q.high) &&
      q.low <= q.median && q.median <= q.high && Number.isFinite(q.median_exposure) && q.median_exposure >= 0 &&
      near(v.exit, base.stats.L.profit - base.stats.K.profit) && v.above_random === (v.profit > q.median) &&
      v.above_simple === (['K', 'L', 'I'] as const).every(b => v.profit > base.stats[b].profit) &&
      v.drawdown_flag === (base.stats.B.drawdown > Math.min(base.stats.K.drawdown, .15)) &&
      v.sparse === p.test.sparse && v.stop === stop && v.status === (stop ? 'stop' : 'insufficient') && v.promotion_allowed === false)
    for (const e of pool) {
      const x = p.influence.find(z => z.event === e.event)!
      check(x.state === e.state && near(x.difference, x.profit - v.profit) &&
        near(x.difference, x.direct + x.downstream) && near(x.versus, x.profit - base.stats.K.profit))
    }
  }
  const main = r.bands.recent.verdict
  check(near(r.verdict.early_direction, r.bands.early.verdict.direction) &&
    (Object.keys(main) as (keyof Verdict)[]).every(key => main[key] === r.verdict[key]))
}

export async function openRebound(file: File): Promise<Report> {
  const result = await archive(file, 'rebound')
  validate(result)
  return result
}
