import { mapping, type Band } from './industry'
import { reasons } from './leaders'
import { validateLedger, type EntryCase } from './entryLedger'
import { archive } from './researchArchive'
import { protocol as rotationProtocol, regimes, type State } from './rotation'

export const protocol = '93a66426e3492cdcebfcd2209916a339d3d5a87d49e1d2997d502d539cd18a9f'
export const books = ['S', 'W', 'I', 'A', 'H', 'V'] as const
export const labels = {
  S: '等修复',
  W: '同日等待',
  I: '立即参与',
  A: '原三席',
  H: '相对走强',
  V: '活跃修复',
}
export const plans = {
  S: '第 10 日修复才买，第 11 日开盘入场',
  W: '初筛通过就买，同样等到第 11 日',
  I: '初筛通过就买，第 6 日开盘入场',
  A: '第 1 日开盘买入原三席',
  H: '在 S 上加行业跑赢市场且个股上涨',
  V: '在 S 上加行业 ETF 后五日成交额高于前五日',
}
export const tiers = ['standard', 'double', 'adverse', 'delay', 'lag_all'] as const
export const titles = {
  standard: '标准费用',
  double: '各账佣金、最低额与滑点翻倍',
  adverse: 'S 买卖各多 10 基点',
  delay: '仅 S 晚一天买',
  lag_all: '全部晚一天买',
}
type Book = typeof books[number]
export type Reference = Exclude<Book, 'S'>
export type Tier = typeof tiers[number]
type Num = number | null
interface Seat {
  code: string
  name: string
  pullback: boolean | null
  first: Num
  second: Num
  prices: number[]
  recovered: boolean | null
  orders: Book[]
  change: Num
  relative: Num
  net: Num
  by_book: Record<Book, Num>
}
interface Opportunity {
  event: string
  origin: string
  protocol: string
  signal: string
  entry: string
  review: string | null
  check: string | null
  start: string | null
  end: string | null
  admission: keyof typeof reasons
  group: string
  etf: string
  name: string
  regime: State
  second: State
  sector: Num
  market: Num
  sector_prices: number[]
  market_prices: number[]
  up: number
  down: number
  flat: number
  valid: number
  eligible: number
  needed: number
  volume_ratio: Num
  pulls: number
  kind: 'all' | 'partial' | 'none' | 'incomplete'
  confirmed: boolean | null
  candidate: boolean
  seats: Seat[]
  peer_return: Num
  peer_n: number
  sector_return: Num
  market_return: Num
  relative: Num
  seal: string
}
interface Group {
  confirmed: number
  unconfirmed: number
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
interface Case extends EntryCase<Book, 'S', 'W'> {
  attribution: ({ event: string; group: string; selection: number; waiting: number; total: number } & Record<Book, number>)[]
}
interface Verdict {
  status: 'stop' | 'insufficient'
  stop: boolean
  direction: number
  matched: number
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
  source: { rotation_digest: string; rotation_protocol: string; trades_digest: string }
  bands: Record<Band, Period>
  verdict: Verdict & { early_direction: number }
}

function check(ok: boolean) {
  if (!ok) throw new Error('二次启动协议或账目核验失败。')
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

function change(prices: number[]) {
  check(Array.isArray(prices) && [0, 6].includes(prices.length) && prices.every(v => Number.isFinite(v) && v > 0))
  return prices.length ? prices[5] / prices[0] - 1 : null
}

function validateEvent(e: Opportunity, days: string[]) {
  const i = days.indexOf(e.entry)
  check(
    i >= 0 && /^\d{4}-\d\d-\d\d$/.test(e.signal) &&
    new Date(e.signal).toISOString().slice(0, 10) === e.signal &&
    (i ? e.signal === days[i - 1] : e.signal < days[0]) &&
    e.event === e.signal + '/' + e.etf && Object.hasOwnProperty.call(mapping, e.etf) && mapping[e.etf] === e.group &&
    name(e.name) && hash(e.seal) && hash(e.origin) && e.protocol === protocol &&
    Object.keys(reasons).includes(e.admission) && regimes.includes(e.regime) &&
    e.review === (days[i + 4] ?? null) && e.check === (days[i + 9] ?? null) &&
    e.start === (days[i + 10] ?? null) && e.end === (days[i + 20] ?? null)
  )
  check(
    [e.sector, e.market, e.peer_return, e.sector_return, e.market_return].every(validReturn) &&
    same(change(e.sector_prices), e.sector) && same(change(e.market_prices), e.market) &&
    (e.volume_ratio === null || (Number.isFinite(e.volume_ratio) && e.volume_ratio > 0)) &&
    [e.up, e.down, e.flat, e.valid, e.eligible].every(count) && e.up + e.down + e.flat === e.valid && e.valid <= e.eligible &&
    e.needed === Math.max(5, Math.ceil(4 * e.eligible / 5)) &&
    (e.review !== null || e.regime === 'unknown') &&
    (e.check !== null || (e.sector === null && e.market === null && e.volume_ratio === null && e.valid === 0)) &&
    count(e.peer_n) && e.peer_n <= e.eligible && (e.peer_return !== null) === (e.peer_n >= e.needed) &&
    (e.end !== null || (e.peer_n === 0 && e.sector_return === null && e.market_return === null))
  )
  let state: State = 'unknown'
  if (e.sector !== null && e.valid >= e.needed) {
    if (e.sector > 0 && 2 * e.up > e.valid) state = 'continue'
    else if (e.sector < 0 && 2 * e.down > e.valid) state = 'fade'
    else state = 'split'
  }
  check(
    e.second === state && e.confirmed === (state === 'unknown' ? null : state === 'continue') &&
    e.seats.length === 3 && new Set(e.seats.map(s => s.code)).size === 3 &&
    e.pulls === e.seats.filter(s => s.pullback).length &&
    e.kind === (e.seats.some(s => s.pullback === null) ? 'incomplete' : e.pulls === 3 ? 'all' : e.pulls ? 'partial' : 'none') &&
    e.candidate === (e.pulls > 0 && (e.regime === 'fade' || e.regime === 'split'))
  )
  const relative: number[] = []
  for (const s of e.seats) {
    const initial = e.candidate && s.pullback === true
    const repair = initial && e.confirmed === true
    const stronger = repair && e.market !== null && e.sector! > e.market && s.second !== null && s.second > 0
    const active = repair && e.volume_ratio !== null && e.volume_ratio > 1
    const flags = { S: repair, W: initial, I: initial, A: true, H: stronger, V: active }
    check(
      /^(00|60)\d{4}$/.test(s.code) && name(s.name) && [s.first, s.second, s.change].every(validReturn) &&
      (e.review !== null || s.first === null) && (e.check !== null || s.second === null) && same(change(s.prices), s.second) &&
      s.pullback === (s.first === null ? null : s.first < 0) &&
      JSON.stringify(s.orders) === JSON.stringify(books.filter(k => flags[k])) &&
      [true, false, null].includes(s.recovered) &&
      (s.recovered === null || (e.end !== null && s.first !== null)) &&
      (e.end !== null || s.change === null) &&
      same(s.relative, s.change === null || e.peer_return === null ? null : s.change - e.peer_return) &&
      same(s.net, s.by_book.S) && books.every(b => s.by_book[b] === null ||
        (Number.isFinite(s.by_book[b]) && e.admission === 'admitted' && flags[b] &&
        (b === 'A' || (b === 'I' ? e.review !== null : e.start !== null))))
    )
    if (s.pullback && s.relative !== null) relative.push(s.relative)
  }
  check(same(e.relative, mean(relative)))
}

function validateGroup(test: Group, events: Opportunity[]) {
  function group(flag: boolean) {
    const rows = events.filter(e => e.candidate && e.confirmed === flag && e.relative !== null)
    const months = new Set(rows.map(e => e.entry.slice(0, 7)))
    return {
      n: rows.length, value: mean(rows.map(e => e.relative!)), days: new Set(rows.map(e => e.entry)),
      sparse: rows.length < 10 || months.size < 4,
    }
  }
  const yes = group(true), no = group(false)
  const paired = [...yes.days].filter(day => no.days.has(day)).sort()
  check(
    test.candidates === events.filter(e => e.candidate).length &&
    test.unknown === events.filter(e => e.candidate && e.confirmed === null).length &&
    JSON.stringify(test.paired_days) === JSON.stringify(paired) &&
    test.confirmed === yes.n && test.unconfirmed === no.n &&
    same(test.yes, yes.value) && same(test.no, no.value) && test.sparse === (yes.sparse || no.sparse) &&
    same(test.gap, yes.value === null || no.value === null ? null : yes.value - no.value)
  )
}

function validateTest(test: Test, events: Opportunity[]) {
  validateGroup(test, events)
  check(
    count(test.defined) && test.defined <= 10000 &&
    (test.defined < 9500 ? test.low === null && test.high === null :
      test.gap !== null && test.low !== null && test.high !== null && interval(test.low, test.high))
  )
}

function validateCase(p: Period, tier: Tier) {
  const z = p.cases[tier]
  validateLedger(p, z, tier, books, 'S', 'W')
  check(books.every(b => near(z.stats[b].profit, sum(z.attribution.map(a => a[b])))))
  const contributions = new Map(z.attribution.map(r => [r.event, r]))
  check(z.attribution.length === p.admitted && contributions.size === p.admitted)
  for (const event of p.events.filter(r => r.admission === 'admitted')) {
    const a = contributions.get(event.event)!
    check(a.group === event.group && near(a.selection, a.S - a.W) && near(a.waiting, a.W - a.I) && near(a.total, a.S - a.I))
    if (tier === 'standard') {
      check(books.every(b => near(a[b], sum(event.seats.map(s => s.by_book[b] ?? 0)))))
    }
  }
}

export function validate(r: Report) {
  check(
    r.format === 'qp.restart.v1' && r.protocol === protocol && r.historical === true && r.forward_samples === 0 &&
    r.promotion_allowed === false && r.actual_expenses === false && r.initial === 300000 && r.withdrawal === 30000 &&
    r.draws === 10000 && r.block === 4 && r.seed === 20261210 &&
    JSON.stringify(r.books) === JSON.stringify(books) && hash(r.source.rotation_digest) &&
    hash(r.source.trades_digest) && r.source.rotation_protocol === rotationProtocol &&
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
    const base = p.cases.standard, days = base.daily.S.map(d => d.day), q = p.random
    for (const event of p.events) validateEvent(event, days)
    const admitted = p.events.filter(e => e.admission === 'admitted')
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
    const stop = base.stats.S.profit <= 0 || base.economics.spread <= 0 || base.equal.W.matched <= 0
    const actionable = admitted.filter(e => e.start).flatMap(e => e.seats)
    check(
      q.paths === 999 && count(q.at_least) && q.at_least <= q.paths && Number.isFinite(q.median) &&
      count(q.unique) && q.unique >= 1 && q.unique <= q.paths && q.seed === r.seed && near(q.target, base.stats.S.profit) &&
      q.planned === actionable.filter(s => s.orders.includes('S')).length &&
      q.pool === actionable.filter(s => s.orders.includes('W')).length &&
      near(p.verdict.direction, base.economics.spread) && near(p.verdict.matched, base.equal.W.matched) &&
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

export async function openRestart(file: File): Promise<Report> {
  const result = await archive(file, 'restart')
  validate(result)
  return result
}
