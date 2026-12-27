import { mapping, type Band } from './industry'
import { reasons, validateAccount, type Case as BaseCase, type Day } from './leaders'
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
interface Matched {
  net: number
  A_net: number
  fees: number
  A_fees: number
  actual: number
  matched: number
  matched_net: number
  matched_A_net: number
  unmatched: number
  overlap: Num
  prior: number
  post: number
  A_prior: number
  A_post: number
  common_prior: number
  common_post: number
  scaled_overnight: number
  scaled_intraday: number
  scaled_A_overnight: number
  scaled_A_intraday: number
}
interface Case extends Pick<BaseCase, 'costs' | 'economics' | 'months'> {
  stats: Record<Book, BaseCase['stats']['A']>
  daily: Record<Book, Day[]>
  equal: Record<Reference, Matched> & {
    W: Matched & { intervals: { block: number; low: number; high: number; defined: number }[] }
  }
  payouts: Record<Book, BaseCase['payouts']['A']>
  attribution: ({ event: string; group: string; selection: number; waiting: number; total: number } & Record<Book, number>)[]
  windows: ({
    start: string
    through: string
    spread: number
    factor: number
    initial_factor: number
  } & Record<`${Book}_${'profit' | 'paid' | 'nav' | 'gap'}`, number>)[]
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
  const z = p.cases[tier], { S, W } = z.stats, e = z.economics
  const complete = z.months.filter(m => m.complete)
  const contributions = new Map(z.attribution.map(r => [r.event, r]))
  check(z.attribution.length === p.admitted && contributions.size === p.admitted)
  for (const event of p.events.filter(r => r.admission === 'admitted')) {
    const a = contributions.get(event.event)!
    check(a.group === event.group && near(a.selection, a.S - a.W) && near(a.waiting, a.W - a.I) && near(a.total, a.S - a.I))
    if (tier === 'standard') {
      check(books.every(b => near(a[b], sum(event.seats.map(s => s.by_book[b] ?? 0)))))
    }
  }
  check(
    count(e.months) && e.months >= 12 && z.windows.length === e.months - 11 &&
    e.months === complete.length && near(e.factor, sum(complete.map(m => W.nav / m.reference_end))) &&
    near(e.active, S.profit) && near(e.reference, W.profit) && near(e.spread, S.nav - W.nav) &&
    near(e.initial_factor, W.nav / 300000) && Number.isFinite(e.factor) && e.factor > 0 &&
    near(e.break_even, e.spread / e.factor) && z.windows.every((w, i) =>
      w.start === complete[i].month && w.through === complete[i + 11].through &&
      near(w.spread, w.S_profit - w.W_profit) && Number.isFinite(w.factor) && w.factor > 0 &&
      near(w.initial_factor, 1 + w.W_profit / 300000))
  )
  for (const b of books) {
    const stats = z.stats[b], daily = tier === 'standard' ? z.daily[b] : undefined
    if (tier === 'standard') {
      check(Array.isArray(daily) && daily!.every((d, i) => d.day === z.daily.S[i].day))
    }
    validateAccount(p, stats, daily)
    check(
      near(stats.profit, sum(z.attribution.map(a => a[b]))) &&
      Number.isFinite(stats.drop) && stats.drop >= 0 && Number.isFinite(stats.mean_exposure) &&
      stats.mean_exposure >= 0 && stats.costs >= 0 && (stats.drop > 0) === (stats.drawdown > 0)
    )
    if (daily && stats.drop > 0) {
      const high = stats.peak === 'initial' ? 300000 : daily.find(d => d.day === stats.peak)!.nav
      const low = daily.find(d => d.day === stats.trough)!.nav
      check(near(high - low, stats.drop) && near(1 - low / high, stats.drawdown))
    }
    const payout = z.payouts[b], gaps = z.windows.map(w => w[`${b}_gap`]).sort((a, b) => a - b)
    check(
      z.windows.every(w => w[`${b}_gap`] >= 0 && w[`${b}_paid`] >= 0 && Number.isFinite(w[`${b}_nav`]) &&
        near(w[`${b}_gap`] + w[`${b}_paid`], 360000)) &&
      payout.full === gaps.filter(v => v === 0).length &&
      payout.preserve === z.windows.filter(w => w[`${b}_gap`] === 0 && w[`${b}_nav`] >= 300000).length &&
      near(payout.median_gap, (gaps[Math.floor(gaps.length / 2)] + gaps[Math.floor((gaps.length - 1) / 2)]) / 2)
    )
    if (b === 'S') continue
    const x = z.equal[b], size = Math.max(x.prior + x.post, x.A_prior + x.A_post)
    check(
      [x.prior, x.post, x.A_prior, x.A_post, x.common_prior, x.common_post].every(v => Number.isFinite(v) && v >= 0) &&
      x.common_prior <= Math.min(x.prior, x.A_prior) + 1e-6 &&
      x.common_post <= Math.min(x.post, x.A_post) + 1e-6 &&
      same(x.overlap, size ? (x.common_prior + x.common_post) / size : null) &&
      near(x.net, S.profit) && near(x.A_net, stats.profit) &&
      near(x.fees, S.costs) && near(x.A_fees, stats.costs) &&
      near(x.actual, x.net - x.A_net) && near(x.actual, x.matched + x.unmatched) &&
      near(x.matched, x.matched_net - x.matched_A_net) &&
      near(x.matched_net, x.scaled_overnight + x.scaled_intraday - x.fees) &&
      near(x.matched_A_net, x.scaled_A_overnight + x.scaled_A_intraday - x.A_fees)
    )
  }
  const blocks = [4, 2, 6]
  check(z.equal.W.intervals.length === 3 && z.equal.W.intervals.every((x, i) =>
    x.block === blocks[i] && x.defined === 10000 && interval(x.low, x.high)))
  check(z.costs.length === 24)
  for (const [i, c] of z.costs.entries()) {
    check(
      c.block === blocks[Math.floor(i / 8)] && c.upfront === (i % 8 === 7 ? 600 : 0) &&
      c.monthly === [0, 100, 200, 300, 500, 1000, 2000, 100][i % 8] &&
      near(c.future, c.monthly * e.factor + c.upfront * e.initial_factor) &&
      near(c.edge, e.spread - c.future) && near(c.nominal, c.monthly * e.months + c.upfront) &&
      near(c.profit, S.profit - c.nominal) && interval(c.low, c.high) &&
      c.wins === z.windows.filter(w => w.spread > w.factor * c.monthly + w.initial_factor * c.upfront).length
    )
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
