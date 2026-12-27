import { mapping, type Band } from './industry'
import { reasons } from './leaders'
import { validateLedger, type EntryCase } from './entryLedger'
import { archive } from './researchArchive'
import { regimes, type State } from './rotation'
import { protocol as restartProtocol } from './restart'

export const protocol = 'fac72fd5431a41a15a85fbe09ef57620578b32c6ee9dc77545bca7dddd815967'
export const books = ['P', 'I', 'S', 'R', 'B', 'V'] as const
export const labels = {
  P: '启动前兆',
  I: '初筛即买',
  S: '等修复',
  R: '个股转强',
  B: '广度改善',
  V: '放量前兆',
}
export const plans = {
  P: '初筛回调股同时满足个股转强、同行广度改善，第 6 日买入',
  I: '第 6 日买入全部初筛回调股',
  S: '初筛回调股所在行业第 10 日确认修复，才在第 11 日买入',
  R: '初筛回调股第 5 日上涨且跑赢同行，第 6 日买入',
  B: '同行第 5 日上涨家数多于第 4 日，第 6 日买入该行业初筛回调股',
  V: '在 P 上加第 5 日行业 ETF 成交额高于前四日平均，第 6 日买入',
}
export const tiers = ['standard', 'double', 'adverse', 'delay', 'lag_all'] as const
export const titles = {
  standard: '标准费用',
  double: '各账佣金、最低额与滑点翻倍',
  adverse: 'P 买卖各多 10 基点',
  delay: '仅 P 晚一天买',
  lag_all: '全部晚一天买',
}
type Book = typeof books[number]
export type Reference = Exclude<Book, 'P'>
export type Tier = typeof tiers[number]
type Num = number | null
interface Seat {
  code: string
  name: string
  pullback: boolean | null
  prices: number[]
  first: Num
  day: Num
  leader: boolean | null
  whole: Num
  whole_relative: Num
  orders: Book[]
  change: Num
  relative: Num
  net: Num
  by_book: Record<Book, Num>
}
interface Opportunity {
  event: string
  signal: string
  entry: string
  review: string | null
  check: string | null
  start: string | null
  late: string | null
  end: string | null
  admission: keyof typeof reasons
  group: string
  etf: string
  name: string
  regime: State
  second: State
  sector: Num
  market: Num
  up4: number
  up5: number
  peer_day: Num
  improving: boolean | null
  valid: number
  eligible: number
  needed: number
  amounts: number[]
  volume_ratio: Num
  pulls: number
  kind: 'all' | 'partial' | 'none' | 'incomplete'
  confirmed: boolean | null
  candidate: boolean
  trigger: boolean
  seats: Seat[]
  peer_return: Num
  whole_peer: Num
  whole_sector: Num
  whole_market: Num
  whole_relative: Num
  sector_return: Num
  market_return: Num
  relative: Num
  protocol: string
  origin: string
  universe: string
  bucket: Bucket | 'outside'
  confirmation_seal: string
  seal: string
}
interface Group {
  tp: number
  fp: number
  fn: number
  tn: number
  positive: number
  negative: number
  precision: Num
  recall: Num
  base_rate: Num
  yes: Num
  no: Num
  gap: Num
  sparse: boolean
  paired_days: string[]
  candidates: number
  unknown: number
}
interface Test extends Group {
  low: Num
  high: Num
  defined: number
}
interface Check extends Group {
  scope: 'admitted' | 'all'
  by: 'regime' | 'kind' | 'exclude_group' | 'exclude_year'
  value: string
}
interface Case extends EntryCase<Book, 'P', 'I'> {
  attribution: ({ event: string; group: string; selection: number; timing: number; total: number } & Record<Book, number>)[]
}
interface Verdict {
  status: 'stop' | 'insufficient'
  stop: boolean
  direction: number
  matched: number
  promotion_allowed: false
}
export const outcomes = { tp: '命中', fp: '误报', fn: '漏报', tn: '正确排除', unknown: '状态未知' }
type Bucket = keyof typeof outcomes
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
  breakdown: ({ bucket: Bucket; events: number } & Pick<Case['attribution'][number], 'P' | 'I' | 'S' | 'selection' | 'timing' | 'total'>)[]
  cases: Record<Tier, Case>
  random: { paths: number; at_least: number; median: number; unique: number; pool: number; planned: number; target: number; seed: number }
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
  source: { restart_digest: string; restart_protocol: string; trades_digest: string }
  bands: Record<Band, Period>
  verdict: Verdict & { early_direction: number }
}

function check(ok: boolean) {
  if (!ok) throw new Error('启动前兆协议或账目核验失败。')
}
const hash = (s: string) => typeof s === 'string' && /^[a-f0-9]{64}$/.test(s)
const name = (s: string) => typeof s === 'string' && !!s.trim() && s.length < 100
const count = (x: number) => Number.isSafeInteger(x) && x >= 0
const near = (a: number, b: number) => Number.isFinite(a) && Number.isFinite(b) && Math.abs(a - b) < 1e-6
const same = (a: Num, b: Num) => a === null || b === null ? a === b : near(a, b)
const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0)
const mean = (xs: number[]) => xs.length ? sum(xs) / xs.length : null
const validReturn = (x: Num) => x === null || (Number.isFinite(x) && x > -1)
const interval = (low: number, high: number) => Number.isFinite(low) && Number.isFinite(high) && low <= high

const diff = (x: Num, y: Num) => x === null || y === null ? null : x - y

function validateEvent(e: Opportunity, days: string[]) {
  const i = days.indexOf(e.entry)
  check(
    i >= 0 && /^\d{4}-\d\d-\d\d$/.test(e.signal) &&
    new Date(e.signal).toISOString().slice(0, 10) === e.signal &&
    (i ? e.signal === days[i - 1] : e.signal < days[0]) &&
    e.event === e.signal + '/' + e.etf && Object.hasOwnProperty.call(mapping, e.etf) && mapping[e.etf] === e.group &&
    name(e.name) && hash(e.seal) && hash(e.confirmation_seal) && hash(e.origin) && hash(e.universe) &&
    e.protocol === protocol && Object.keys(reasons).includes(e.admission) &&
    e.review === (days[i + 4] ?? null) && e.start === (days[i + 5] ?? null) &&
    e.check === (days[i + 9] ?? null) && e.late === (days[i + 10] ?? null) && e.end === (days[i + 20] ?? null)
  )
  const covered = e.valid >= e.needed
  const amounts = e.amounts
  check(Array.isArray(amounts) && [0, 5].includes(amounts.length) && amounts.every(Number.isFinite))
  const ratio = amounts.length && amounts.every(x => x > 0) ? amounts[4] * 4 / sum(amounts.slice(0, 4)) : null
  check(
    [e.sector, e.market, e.peer_day, e.peer_return, e.sector_return, e.market_return,
      e.whole_peer, e.whole_market, e.whole_sector].every(validReturn) &&
    same(e.volume_ratio, ratio) && (e.volume_ratio === null || (Number.isFinite(e.volume_ratio) && e.volume_ratio > 0)) &&
    [e.up4, e.up5, e.valid, e.eligible].every(count) && Math.max(e.up4, e.up5) <= e.valid && e.valid <= e.eligible &&
    e.needed === Math.max(5, Math.ceil(4 * e.eligible / 5)) &&
    (e.peer_day !== null) === covered && e.improving === (covered ? e.up5 > e.up4 : null) &&
    regimes.includes(e.regime) && regimes.includes(e.second) &&
    (e.regime === 'unknown') === (!covered || e.sector === null) &&
    (e.regime !== 'fade' || e.sector! < 0) && (e.regime !== 'continue' || e.sector! > 0) &&
    (e.review !== null || (e.sector === null && e.market === null && e.volume_ratio === null && e.valid === 0)) &&
    (e.check !== null || e.second === 'unknown') &&
    (e.late !== null || (e.peer_return === null && e.sector_return === null && e.market_return === null)) &&
    (e.end !== null || (e.whole_peer === null && e.whole_sector === null && e.whole_market === null))
  )
  check(
    e.bucket === (e.candidate ? category(e) : 'outside') &&
    e.confirmed === (e.second === 'unknown' ? null : e.second === 'continue') &&
    e.seats.length === 3 && new Set(e.seats.map(s => s.code)).size === 3 &&
    e.pulls === e.seats.filter(s => s.pullback).length &&
    e.kind === (e.seats.some(s => s.pullback === null) ? 'incomplete' : e.pulls === 3 ? 'all' : e.pulls ? 'partial' : 'none') &&
    e.candidate === (e.pulls > 0 && (e.regime === 'fade' || e.regime === 'split')) &&
    e.trigger === e.seats.some(s => s.orders.includes('P'))
  )
  for (const s of e.seats) {
    const prices = s.prices
    check(Array.isArray(prices) && [0, 6].includes(prices.length) && prices.every(x => Number.isFinite(x) && x > 0))
    check(same(s.first, prices.length ? prices[5] / prices[0] - 1 : null) &&
      same(s.day, prices.length ? prices[5] / prices[4] - 1 : null))
    const leader = s.day === null || e.peer_day === null ? null : s.day > 0 && s.day > e.peer_day
    const initial = e.candidate && s.pullback === true
    const stock = initial && leader === true, breadth = initial && e.improving === true
    const early = stock && breadth
    const flags = {
      P: early, I: initial, S: initial && e.confirmed === true,
      R: stock, B: breadth, V: early && e.volume_ratio !== null && e.volume_ratio > 1,
    }
    check(
      /^(00|60)\d{4}$/.test(s.code) && name(s.name) && [s.first, s.day, s.change, s.whole].every(validReturn) &&
      (e.review !== null || s.first === null) && (s.day === null) === (s.first === null) &&
      s.pullback === (s.first === null ? null : s.first < 0) && s.leader === leader &&
      JSON.stringify(s.orders) === JSON.stringify(books.filter(k => flags[k])) &&
      (e.late !== null || s.change === null) && (e.end !== null || s.whole === null) &&
      same(s.relative, diff(s.change, e.peer_return)) && same(s.whole_relative, diff(s.whole, e.whole_peer)) &&
      same(s.net, s.by_book.P) && books.every(b => s.by_book[b] === null ||
        (Number.isFinite(s.by_book[b]) && e.admission === 'admitted' && flags[b] &&
          (b === 'S' ? e.late : e.start) !== null))
    )
  }
  for (const k of ['relative', 'whole_relative'] as const) {
    check(same(e[k], mean(e.seats.flatMap(s => s.pullback && s[k] !== null ? [s[k]] : []))))
  }
}

function validateGroup(test: Group, events: Opportunity[]) {
  const candidates = events.filter(e => e.candidate)
  function group(flag: boolean) {
    const rows = candidates.filter(e => e.trigger === flag && e.confirmed !== null)
    const months = new Set(rows.map(e => e.entry.slice(0, 7)))
    const hits = rows.filter(e => e.confirmed).length
    return {
      n: rows.length, hits, rate: rows.length ? hits / rows.length : null, days: new Set(rows.map(e => e.entry)),
      sparse: rows.length < 10 || months.size < 4,
    }
  }
  const yes = group(true), no = group(false)
  const paired = [...yes.days].filter(day => no.days.has(day)).sort()
  const confirmed = yes.hits + no.hits, valid = yes.n + no.n
  check(
    test.candidates === candidates.length && test.unknown === candidates.length - valid &&
    test.positive === yes.n && test.negative === no.n &&
    test.tp === yes.hits && test.fp === yes.n - yes.hits &&
    test.fn === no.hits && test.tn === no.n - no.hits &&
    JSON.stringify(test.paired_days) === JSON.stringify(paired) &&
    same(test.precision, yes.rate) && same(test.recall, confirmed ? yes.hits / confirmed : null) &&
    same(test.base_rate, valid ? confirmed / valid : null) &&
    same(test.yes, yes.rate) && same(test.no, no.rate) && test.sparse === (yes.sparse || no.sparse) &&
    same(test.gap, diff(yes.rate, no.rate))
  )
}

export function category(e: Opportunity): Bucket {
  if (e.confirmed === null) return 'unknown'
  return e.trigger ? (e.confirmed ? 'tp' : 'fp') : (e.confirmed ? 'fn' : 'tn')
}

function validateBreakdown(p: Period, admitted: Opportunity[]) {
  const contributions = new Map(p.cases.standard.attribution.map(x => [x.event, x]))
  const remaining = new Set(Object.keys(outcomes))
  for (const row of p.breakdown) {
    check(remaining.delete(row.bucket))
    const parts = admitted.filter(e => e.candidate && category(e) === row.bucket).map(e => contributions.get(e.event)!)
    check(row.events === parts.length)
    for (const k of ['P', 'I', 'S', 'selection', 'timing', 'total'] as const) {
      check(near(row[k], sum(parts.map(x => x[k]))))
    }
  }
  check(remaining.size === 0)
}

function validateTest(test: Test, events: Opportunity[]) {
  validateGroup(test, events)
  check(
    count(test.defined) && test.defined <= 10000 &&
    (test.defined < 9500 ? test.low === null && test.high === null :
      test.gap !== null && test.low !== null && test.high !== null && test.low >= -1 && test.high <= 1 && interval(test.low, test.high))
  )
}

function validateCase(p: Period, tier: Tier) {
  const z = p.cases[tier]
  validateLedger(p, z, tier, books, 'P', 'I')
  check(books.every(b => near(z.stats[b].profit, sum(z.attribution.map(a => a[b])))))
  const contributions = new Map(z.attribution.map(r => [r.event, r]))
  check(z.attribution.length === p.admitted && contributions.size === p.admitted)
  for (const event of p.events.filter(r => r.admission === 'admitted')) {
    const a = contributions.get(event.event)!
    check(a.group === event.group && near(a.selection, a.P - a.I) && near(a.timing, a.I - a.S) && near(a.total, a.P - a.S))
    if (tier === 'standard') {
      check(books.every(b => near(a[b], sum(event.seats.map(s => s.by_book[b] ?? 0)))))
    }
  }
}

export function validate(r: Report) {
  check(
    r.format === 'qp.precursor.v1' && r.protocol === protocol && r.historical === true && r.forward_samples === 0 &&
    r.promotion_allowed === false && r.actual_expenses === false && r.initial === 300000 && r.withdrawal === 30000 &&
    r.draws === 10000 && r.block === 4 && r.seed === 20261210 &&
    JSON.stringify(r.books) === JSON.stringify(books) && hash(r.source.restart_digest) &&
    hash(r.source.trades_digest) && r.source.restart_protocol === restartProtocol &&
    r.bands.recent.from === '2024-03-01' && r.bands.recent.through === '2026-11-13' &&
    r.bands.early.from === '2020-01-02' && r.bands.early.through === '2022-10-31'
  )
  for (const p of [r.bands.recent, r.bands.early]) {
    check(
      count(p.sessions) && p.sessions > 0 && count(p.onsets) && p.events.length <= p.onsets &&
      new Set(p.events.map(e => e.event)).size === p.events.length &&
      p.events.filter(e => e.admission === 'admitted').length === p.admitted
    )
    for (const tier of tiers) validateCase(p, tier)
    const base = p.cases.standard, days = base.daily.P.map(d => d.day), q = p.random
    for (const event of p.events) validateEvent(event, days)
    const admitted = p.events.filter(e => e.admission === 'admitted')
    validateBreakdown(p, admitted)
    validateTest(p.test, admitted)
    validateTest(p.all_test, p.events)
    const expected = new Set<string>()
    for (const scope of ['admitted', 'all']) {
      for (const key of ['regime/split', 'regime/fade', 'kind/partial', 'kind/all', 'kind/incomplete']) {
        expected.add(scope + '/' + key)
      }
      for (const e of scope === 'all' ? p.events : admitted) {
        if (!e.candidate) continue
        expected.add(scope + '/exclude_group/' + e.group)
        expected.add(scope + '/exclude_year/' + e.entry.slice(0, 4))
      }
    }
    for (const row of p.robustness) {
      check(name(row.value) && expected.delete([row.scope, row.by, row.value].join('/')))
      const pool = row.scope === 'all' ? p.events : admitted
      validateGroup(row, pool.filter(e => {
        if (row.by === 'exclude_group') return e.group !== row.value
        if (row.by === 'exclude_year') return e.entry.slice(0, 4) !== row.value
        return e[row.by] === row.value
      }))
    }
    check(expected.size === 0)
    const stop = base.stats.P.profit <= 0 || base.economics.spread <= 0 || base.equal.I.matched <= 0
    const actionable = admitted.filter(e => e.start).flatMap(e => e.seats)
    check(
      q.paths === 999 && count(q.at_least) && q.at_least <= q.paths && Number.isFinite(q.median) &&
      count(q.unique) && q.unique >= 1 && q.unique <= q.paths && q.seed === r.seed && near(q.target, base.stats.P.profit) &&
      q.planned === actionable.filter(s => s.orders.includes('P')).length &&
      q.pool === actionable.filter(s => s.orders.includes('I')).length &&
      near(p.verdict.direction, base.economics.spread) && near(p.verdict.matched, base.equal.I.matched) &&
      p.verdict.stop === stop && p.verdict.status === (stop ? 'stop' : 'insufficient') &&
      p.verdict.promotion_allowed === false
    )
  }
  check(
    near(r.verdict.early_direction, r.bands.early.verdict.direction) &&
    r.verdict.promotion_allowed === false && r.verdict.stop === r.bands.recent.verdict.stop &&
    r.verdict.status === r.bands.recent.verdict.status &&
    near(r.verdict.direction, r.bands.recent.verdict.direction) && near(r.verdict.matched, r.bands.recent.verdict.matched)
  )
}

export async function openPrecursor(file: File): Promise<Report> {
  const result = await archive(file, 'precursor')
  validate(result)
  return result
}
