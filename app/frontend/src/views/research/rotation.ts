import { mapping, type Band } from './industry'
import {
  protocol as priorProtocol,
  reasons,
  validateAccount,
  type Case as PriorCase,
  type Day,
  type Event as Onset,
} from './leaders'
import { archive } from './researchArchive'

import { protocol as parentProtocol } from './persistence'
export const protocol = 'fdaeae9fa50944be200d51ac98ca443b03f68026a5e31681e6552be4082765aa'
export const books = ['R', 'A', 'G', 'B', 'H', 'D', 'E', 'F'] as const
export const labels = {
  R: '退潮且回调',
  A: '原三席',
  G: '退潮整组退出',
  B: '见回调就退',
  H: '再要求弱于市场',
  D: '原衰竭预警',
  E: '全部短持',
  F: '行业 ETF',
}
export const tiers = ['standard', 'double', 'adverse', 'delay', 'review_all', 'lag_all'] as const
export const titles = {
  standard: '标准费用',
  double: '各账佣金、最低额与滑点翻倍',
  adverse: 'R 每边多 10 基点',
  delay: 'R 晚一天退出',
  review_all: '全部提前退出晚一天',
  lag_all: '全部晚一天买',
}
export const regimes = ['continue', 'fade', 'split', 'unknown'] as const
export const states = { continue: '行业延续', fade: '主线退潮', split: '行业分歧', unknown: '资料不足' }
export const controls = { within: '同次换席位', pullbacks: '回调中随机退出' }
export type Book = (typeof books)[number]
export type Tier = (typeof tiers)[number]
export type State = (typeof regimes)[number]
export type Scope = 'admitted' | 'all'
type Exit = Exclude<Book, 'A' | 'F'>
type Num = number | null
type Flag = boolean | null
interface Evidence {
  event: string
  code: string
  group: string
  slot: number
  asof: string
  lag: Flag
  pullback: Flag
  regime: State
  warn: Flag
  ret5: Num
}
export interface Forecast extends Evidence {
  name: string
  signal: string
  origin: string
  parent: string
  peer: string
  etf: string
  protocol: string
  previous: string | null
  seal: string
  offset: 5
  valid: number
  eligible: number
  needed: number
  up: number
  down: number
  flat: number
  universe: string
  sector: Num
  market: Num
  sector_prices: number[]
  market_prices: number[]
  prices: number[]
  orders: Exit[]
}
export interface Outcome extends Evidence {
  admission: Onset['admission']
  forecast: string
  entry: string
  start: string | null
  end: string | null
  planned: boolean
  change: Num
  peer_return: Num
  sector_return: Num
  market_return: Num
  relative: Num
  sector_excess: Num
  peer_excess: Num
  peers: number
  required: number
  rank: Num
  top: Flag
  bottom: Flag
  severe: Flag
  worst: Num
  loss: Flag
  ahead: Flag
  recovered: Flag
  reached: Flag
}
interface Cell {
  seats: number
  observed: number
  valid: number
  events: number
  sectors: number
  dates: number
  months: number
  sparse: boolean
  relative: Num
  change: Num
  peer_return: Num
  sector_return: Num
  market_return: Num
  sector_excess: Num
  peer_excess: Num
  ahead: Num
  recovered: Num
  severe: Num
  loss: Num
  top: Num
  bottom: Num
  reached: Num
}
interface Test {
  gap: Num
  low: Num
  high: Num
  defined: number
  draws: number
  block: number
  continuing: number
  fading: number
  sparse: boolean
  cells: Record<State, Cell>
}
interface Exposure {
  prior: number
  post: number
  A_prior: number
  A_post: number
  common_prior: number
  common_post: number
  overlap: Num
  net: number
  A_net: number
  matched_net: number
  matched_A_net: number
  fees: number
  A_fees: number
  scaled_overnight: number
  scaled_intraday: number
  scaled_A_overnight: number
  scaled_A_intraday: number
  matched: number
  unmatched: number
  actual: number
  normalized: Num
  intervals: { block: number; low: number; high: number; defined: number }[]
  months: number[]
}
interface Net {
  active: number
  reference: number
  edge: number
  avoided: number
  forgone: number
  other: number
}
interface Seat extends Net {
  event: string
  code: string
  book: Exit
  slot: number
  name: string
  regime: State | 'censored'
  decision: boolean
  due: string | null
  maturity: string | null
  early: boolean
  active_exit: string | null
  reference_exit: string | null
  active_reason: string
  reference_reason: string
  same_size: boolean
}
interface Split extends Net {
  seats: number
  planned: number
  due: number
  sold: number
  saved: number
  missed: number
  no_entry: number
  resized: number
}
type Window = {
  start: string
  through: string
  spread: number
  factor: number
  initial_factor: number
  admitted: string[]
} & Record<`${Book}_${'gap' | 'nav' | 'paid' | 'profit'}`, number>
interface Case extends Pick<PriorCase, 'costs' | 'economics' | 'months'> {
  stats: Record<Book, PriorCase['stats']['A']>
  daily: Record<Book, Day[]>
  payouts: Record<Book, PriorCase['payouts']['A']>
  windows: Window[]

  seats: Seat[]
  split: Record<Exit, Split>
  equal: Record<Exclude<Book, 'A'>, Exposure>
  attribution: (Split & { dimension: string; book: Exit; key: string })[]
}
interface Control {
  control: keyof typeof controls
  seed: number
  planned: number
  paths: number
  target: number
  low: number
  high: number
  median: number
  median_exposure: number
  at_least: number
  equal: number
  unique: number
  pool: number
}
interface Verdict {
  stop: boolean
  status: 'stop' | 'insufficient'
  forward_samples: number
  promotion_allowed: boolean
  direction: 'positive' | 'unsupported' | 'unknown'
  identification: 'supported' | 'insufficient'
  pause: Tier[]
  not_ahead: Book[]
  above_random: Record<keyof typeof controls, boolean>
}
interface Period {
  from: string
  through: string
  sessions: number
  admitted: number
  onsets: number
  parent: Record<string, string>
  forecast_root: string | null
  events: Onset[]
  forecasts: Forecast[]
  outcomes: Outcome[]
  tests: Record<Scope, Test>
  diagnostics: (Cell & {
    scope: Scope
    condition: 'all' | 'lag' | 'warn'
    flag: Flag
    regime: State
    pullback: Flag | 'all'
  })[]
  cases: Record<Tier, Case>
  controls: Record<keyof typeof controls, Control>
  verdict: Verdict
}
export interface Report {
  format: string
  protocol: string
  historical: true
  promotion_allowed: false
  actual_expenses: false
  forward_samples: 0
  initial: number
  withdrawal: number
  block: number
  draws: number
  seed: number
  books: Book[]
  bands: Record<Band, Period>
  groups: Record<string, [string, string]>
  verdict: Verdict & { same_direction: boolean; same_matched_direction: boolean; early_direction: string }
  table_roots: Record<string, string>
  source: {
    persistence_protocol: string
    persistence_digest: string
    trades_digest: string
    point_in_time: false
    weight_proxy: string
    stock_digest: string
    etf_digest: string
    execution_digest: string
    industry_root: string
    companies: number
    leaders_protocol: string
    leaders_digest: string
  }
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)
const hash = (s: string) => /^[0-9a-f]{64}$/.test(s)
const date = (s: string) => /^\d{4}-\d\d-\d\d$/.test(s) && new Date(s).toISOString().slice(0, 10) === s
const count = (n: number) => Number.isSafeInteger(n) && n >= 0
const near = (a: number, b: number) => Number.isFinite(a) && Number.isFinite(b) && Math.abs(a - b) < 1e-6
const sum = (xs: number[]) => xs.reduce((n, x) => n + x, 0)
function check(ok: boolean) {
  if (!ok) throw new Error('研究协议或文件中的账目不一致。')
}

const median = (a: number[]) => {
  const v = a.slice().sort((x, y) => x - y)
  return a.length ? (v[Math.floor(a.length / 2)] + v[Math.floor((a.length - 1) / 2)]) / 2 : null
}
const equal = (a: Num, b: Num) => (a === null || b === null ? a === b : near(a, b))

function change(x: number[]): Num {
  check(Array.isArray(x) && (x.length === 0 || x.length === 6) && x.every((v) => Number.isFinite(v) && v > 0))
  return x.length ? x[5] / x[0] - 1 : null
}
function validateSignal(f: Forecast) {
  const etf = change(f.sector_prices),
    market = change(f.market_prices),
    self = change(f.prices)
  const quorum = Math.max(5, Math.ceil((4 * f.eligible) / 5))
  check(
    [f.up, f.down, f.flat, f.eligible, f.valid].every(count) &&
      f.valid === f.up + f.down + f.flat &&
      f.valid <= f.eligible &&
      f.needed === quorum
  )
  const state: State =
    etf === null || f.valid < quorum
      ? 'unknown'
      : etf > 0 && 2 * f.up > f.valid
        ? 'continue'
        : etf < 0 && 2 * f.down > f.valid
          ? 'fade'
          : 'split'
  check(
    equal(etf, f.sector) &&
      equal(market, f.market) &&
      equal(self, f.ret5) &&
      state === f.regime &&
      f.lag === (etf == null || market == null ? null : etf < market) &&
      f.pullback === (self == null ? null : self < 0) &&
      [true, false, null].includes(f.warn)
  )
  const fade = state === 'fade',
    both = fade && f.pullback
  const flags = { R: both, G: fade, B: f.pullback, H: both && f.lag, D: f.warn, E: true }
  check(
    same(
      f.orders,
      Object.entries(flags)
        .filter(([, v]) => v === true)
        .map(([k]) => k)
    )
  )
}
function validateEvidence(p: Period) {
  const days = p.cases.standard.daily.A.map((v) => v.day)
  const entries = new Map(p.events.map((e) => [e.event, e]))
  check(
    entries.size === p.onsets &&
      p.events.length === p.onsets &&
      p.events.filter((e) => e.admission === 'admitted').length === p.admitted
  )
  const markers = new Set<string>()
  for (const e of p.events) {
    const i = days.indexOf(e.entry)
    check(
      hash(e.seal) &&
        mapping[e.etf] === e.group &&
        e.event === e.signal + '/' + e.etf &&
        date(e.signal) &&
        i >= 0 &&
        (i ? e.signal === days[i - 1] : e.signal < p.from) &&
        Object.keys(reasons).includes(e.admission) &&
        count(e.eligible) &&
        e.eligible <= e.members &&
        (e.admission !== 'admitted' || (e.common >= 5 && e.eligible >= 8))
    )
    if (e.eligible < 8) {
      check(!Object.keys(e.picks).length)
      continue
    }
    check(e.picks.A!.length === 3 && e.picks.M!.length === 3 && same(e.picks.F, [e.etf]))
    const codes = [...e.picks.A!, ...e.picks.M!]
    check(
      new Set(codes).size === 6 &&
        codes.every((c) => /^(00|60)\d{4}$/.test(c) && typeof e.names[c] === 'string' && !!e.names[c])
    )
    for (const c of e.picks.A!) {
      if (i + 4 < days.length) markers.add(e.event + c + '/5')
    }
  }

  const linked = new Map<string, Forecast>(),
    broad = new Map<string, string>(),
    refs = new Set<string>()
  let last: string | null = null,
    previous = ''
  for (const f of p.forecasts) {
    const e = entries.get(f.event)!,
      i = days.indexOf(e.entry)
    check(
      markers.delete(f.event + f.code + '/5') &&
        f.offset === 5 &&
        f.asof === days[i + 4] &&
        f.asof >= previous &&
        f.origin === e.seal &&
        f.protocol === protocol &&
        f.previous === last &&
        hash(f.seal) &&
        hash(f.parent) &&
        hash(f.universe) &&
        !linked.has(f.seal) &&
        !refs.has(f.parent) &&
        f.eligible + 3 === e.eligible &&
        f.signal === e.signal &&
        f.group === e.group &&
        f.etf === e.etf &&
        [1, 2, 3].includes(f.slot) &&
        f.code === e.picks.A![f.slot - 1] &&
        f.name === e.names[f.code] &&
        f.peer === e.picks.M![f.slot - 1]
    )
    validateSignal(f)
    const key = JSON.stringify([f.universe, f.up, f.down, f.flat, f.sector_prices, f.market_prices])
    check(!broad.has(f.event) || broad.get(f.event) === key)
    broad.set(f.event, key)
    refs.add(f.parent)
    linked.set(f.seal, f)
    previous = f.asof
    last = f.seal
  }
  check(markers.size === 0 && last === p.forecast_root)
  for (const x of p.outcomes) {
    const f = linked.get(x.forecast)!,
      e = entries.get(x.event)!,
      i = days.indexOf(e.entry)
    check(
      linked.delete(x.forecast) &&
        x.admission === e.admission &&
        x.entry === e.entry &&
        x.start === (days[i + 5] ?? null) &&
        x.end === (days[i + 20] ?? null) &&
        x.code === f.code &&
        x.event === f.event &&
        x.group === f.group &&
        x.slot === f.slot &&
        x.regime === f.regime &&
        x.asof === f.asof &&
        x.pullback === f.pullback &&
        x.lag === f.lag &&
        x.warn === f.warn &&
        x.planned === f.orders.includes('R') &&
        x.ret5 === f.ret5 &&
        x.required === f.needed &&
        count(x.peers) &&
        x.peers <= f.eligible &&
        (x.peer_return === null) === x.peers < x.required
    )
    const sub = (a: Num, b: Num) => (a === null || b === null ? null : a - b)
    check(
      equal(x.relative, sub(x.change, x.peer_return)) &&
        equal(x.sector_excess, sub(x.sector_return, x.market_return)) &&
        equal(x.peer_excess, sub(x.peer_return, x.market_return)) &&
        x.ahead === (x.relative == null ? null : x.relative > 0) &&
        x.loss === (x.change == null ? null : x.change < 0) &&
        x.top === (x.rank == null ? null : x.rank <= 3) &&
        (x.rank === null || (count(x.rank) && x.rank > 0 && x.rank <= e.eligible)) &&
        [x.severe, x.bottom, x.recovered, x.reached].every((f) => [true, false, null].includes(f)) &&
        (x.end !== null ||
          [x.change, x.rank, x.relative, x.severe, x.worst, x.sector_return, x.market_return].every(
            (v) => v === null
          ))
    )
  }
  check(!linked.size)
}
const metrics = [
  'change',
  'relative',
  'sector_return',
  'peer_return',
  'market_return',
  'sector_excess',
  'peer_excess',
  'ahead',
  'recovered',
  'severe',
  'loss',
  'top',
  'bottom',
  'reached',
] as const
const mean = (v: number[]) => (v.length ? sum(v) / v.length : null)
function validateCell(cell: Cell, rows: Outcome[]) {
  const events = new Map<string, Outcome[]>()
  for (const x of rows) {
    if (!events.has(x.event)) events.set(x.event, [])
    events.get(x.event)!.push(x)
  }
  const valid = rows.filter((x) => x.relative !== null)
  const n = new Set(valid.map((x) => x.event)).size
  const months = new Set(valid.map((x) => x.entry.slice(0, 7))).size
  check(
    cell.seats === rows.length &&
      cell.valid === valid.length &&
      cell.events === events.size &&
      cell.observed === n &&
      cell.months === months &&
      cell.sparse === (n < 10 || months < 4) &&
      cell.dates === new Set(valid.map((x) => x.entry)).size &&
      cell.sectors === new Set(valid.map((x) => x.group)).size
  )
  for (const k of metrics) {
    const points: number[] = []
    for (const batch of events.values()) {
      const m = mean(batch.flatMap((r) => (r[k] === null ? [] : [Number(r[k])])))
      if (m !== null) points.push(m)
    }
    check(equal(cell[k], mean(points)))
  }
}
function validateGroups(p: Period) {
  const seen = new Set<string>()
  for (const row of p.diagnostics) {
    const key = [row.scope, row.regime, row.pullback, row.condition, row.flag].join('/')
    check(
      !seen.has(key) &&
        ['all', 'admitted'].includes(row.scope) &&
        regimes.includes(row.regime) &&
        ['all', true, false, null].includes(row.pullback) &&
        ['warn', 'lag', 'all'].includes(row.condition) &&
        [true, false, null].includes(row.flag) &&
        (row.condition !== 'all' || row.flag === null)
    )
    seen.add(key)
    const seats = p.outcomes.filter(
      (x) =>
        (row.scope === 'all' || x.admission === 'admitted') &&
        x.regime === row.regime &&
        (row.pullback === 'all' || row.pullback === x.pullback) &&
        (row.condition === 'all' || x[row.condition] === row.flag)
    )
    validateCell(row, seats)
  }
  for (const scope of ['admitted', 'all'] as const) {
    const t = p.tests[scope]
    for (const regime of regimes) {
      const xs = p.outcomes.filter(
        (x) => (scope === 'all' || x.admission === 'admitted') && x.regime === regime && x.pullback
      )
      validateCell(t.cells[regime], xs)
      for (const flag of ['all', true, false, null]) check(seen.has([scope, regime, flag, 'all', null].join('/')))
    }
    const a = t.cells.continue,
      b = t.cells.fade
    check(
      t.block === 4 &&
        t.draws === 10000 &&
        count(t.defined) &&
        t.defined <= t.draws &&
        a.observed === t.continuing &&
        b.observed === t.fading &&
        t.sparse === (a.sparse || b.sparse) &&
        equal(t.gap, a.relative == null || b.relative == null ? null : a.relative - b.relative) &&
        (t.defined < 9500
          ? t.low === null && t.high === null
          : t.low !== null &&
            t.high !== null &&
            Number.isFinite(t.low) &&
            Number.isFinite(t.high) &&
            t.low <= t.high)
    )
  }
}
const exits = ['R', 'G', 'B', 'H', 'D', 'E'] as const
function validateScenario(p: Period, tier: Tier) {
  const z = p.cases[tier],
    { R, A } = z.stats,
    e = z.economics
  for (const b of books) {
    const daily = tier === 'standard' ? z.daily[b] : undefined
    if (tier === 'standard') check(Array.isArray(daily) && daily!.every((x, i) => x.day === z.daily.A[i].day))
    const account = z.stats[b]
    validateAccount(p, account, daily)
    check(
      Number.isFinite(account.drop) &&
        account.drop >= 0 &&
        Number.isFinite(account.mean_exposure) &&
        account.mean_exposure >= 0
    )
    if (account.drawdown > 0) {
      check((account.peak === 'initial' || date(account.peak)) && date(account.trough) && account.drop > 0)
      if (daily) {
        const high = account.peak === 'initial' ? 300000 : daily.find((x) => x.day === account.peak)!.nav
        const low = daily.find((x) => x.day === account.trough)!.nav
        check(near(high - low, account.drop) && near(1 - low / high, account.drawdown))
      }
    } else check(account.drop === 0)
    if (['delay', 'adverse'].includes(tier) && b !== 'R') check(same(z.stats[b], p.cases.standard.stats[b]))
    const m = z.payouts[b],
      gaps = z.windows.map((w) => w[`${b}_gap`])
    check(
      m.full === gaps.filter((x) => x === 0).length &&
        equal(m.median_gap, median(gaps)) &&
        m.preserve === z.windows.filter((w) => w[`${b}_gap`] === 0 && w[`${b}_nav`] >= 300000).length &&
        z.windows.every(
          (w) => w[`${b}_gap`] >= 0 && w[`${b}_paid`] >= 0 && near(w[`${b}_paid`] + w[`${b}_gap`], 360000)
        )
    )
  }
  const complete = z.months.filter((m) => m.complete)
  check(
    e.months === complete.length &&
      e.months >= 12 &&
      z.windows.length === e.months - 11 &&
      near(e.active, R.profit) &&
      near(e.reference, A.profit) &&
      near(e.spread, R.nav - A.nav) &&
      near(e.initial_factor, A.nav / 300000) &&
      near(e.factor, sum(complete.map((m) => A.nav / m.reference_end))) &&
      near(e.break_even, e.spread / e.factor)
  )
  for (const [i, w] of z.windows.entries()) {
    check(
      w.start === complete[i].month &&
        w.through === complete[i + 11].through &&
        near(w.spread, w.R_profit - w.A_profit)
    )
  }
  check(z.costs.length === 24)
  for (const [i, c] of z.costs.entries()) {
    check(
      c.block === [4, 2, 6][Math.floor(i / 8)] &&
        c.upfront === (i % 8 === 7 ? 600 : 0) &&
        c.monthly === [0, 100, 200, 300, 500, 1000, 2000, 100][i % 8] &&
        near(c.future, c.monthly * e.factor + c.upfront * e.initial_factor) &&
        near(c.edge, e.spread - c.future) &&
        near(c.nominal, c.monthly * e.months + c.upfront) &&
        near(c.profit, R.profit - c.nominal) &&
        Number.isFinite(c.low) &&
        Number.isFinite(c.high) &&
        c.low <= c.high &&
        c.wins === z.windows.filter((w) => w.spread > w.factor * c.monthly + w.initial_factor * c.upfront).length
    )
  }

  for (const b of books) {
    if (b === 'A') continue
    const x = z.equal[b],
      stats = z.stats[b],
      small = x.prior + x.post,
      large = x.A_prior + x.A_post
    check(
      [x.prior, x.post, x.A_prior, x.A_post, x.common_prior, x.common_post].every(
        (v) => Number.isFinite(v) && v >= 0
      ) &&
        x.common_prior <= Math.min(x.prior, x.A_prior) + 1e-6 &&
        x.common_post <= Math.min(x.post, x.A_post) + 1e-6 &&
        near(x.net, stats.profit) &&
        near(x.A_net, A.profit) &&
        near(x.fees, stats.costs) &&
        near(x.A_fees, A.costs) &&
        near(x.actual, x.net - x.A_net) &&
        near(x.actual, x.matched + x.unmatched) &&
        near(x.matched, x.matched_net - x.matched_A_net) &&
        near(x.matched_net, x.scaled_overnight + x.scaled_intraday - x.fees) &&
        near(x.matched_A_net, x.scaled_A_overnight + x.scaled_A_intraday - x.A_fees) &&
        equal(
          x.overlap,
          Math.max(small, large) > 0 ? (x.common_prior + x.common_post) / Math.max(small, large) : null
        ) &&
        equal(
          x.normalized,
          Math.min(small, large) > 0 ? (x.net / small - x.A_net / large) * Math.min(small, large) : null
        )
    )
  }
  const m = z.equal.R
  check(
    m.months.length === e.months &&
      m.months.every(Number.isFinite) &&
      m.intervals.length === 3 &&
      m.intervals.every(
        (c, i) =>
          c.block === [4, 2, 6][i] &&
          c.defined === 10000 &&
          Number.isFinite(c.low) &&
          Number.isFinite(c.high) &&
          c.low <= c.high
      )
  )
  const admitted = new Set(p.events.filter((x) => x.admission === 'admitted').map((x) => x.event))
  for (const b of exits) {
    const s = z.split[b]
    check(
      s.seats === p.admitted * 3 &&
        s.planned === p.forecasts.filter((f) => admitted.has(f.event) && f.orders.includes(b)).length &&
        [s.planned, s.due, s.sold, s.saved, s.missed, s.no_entry, s.resized].every(count) &&
        s.due <= s.planned &&
        s.sold <= s.due &&
        s.saved + s.missed <= s.sold &&
        near(s.active, z.stats[b].profit) &&
        near(s.reference, A.profit) &&
        near(s.edge, s.active - s.reference) &&
        near(s.edge, s.avoided - s.forgone + s.other)
    )
  }
  if (tier !== 'standard') {
    check(!z.seats.length && !z.attribution.length)
    return
  }
  const forecasts = new Map(p.forecasts.map((f) => [f.event + f.code, f]))
  const dates = z.daily.A.map((x) => x.day)
  const ledger = new Map(p.events.map((e) => [e.event, e]))
  const used = new Set<string>()
  for (const t of z.seats) {
    const k = t.event + t.code,
      f = forecasts.get(k),
      event = ledger.get(t.event)!,
      i = dates.indexOf(event.entry)
    check(
      admitted.has(t.event) &&
        exits.includes(t.book) &&
        !used.has(k + t.book) &&
        event.picks.A![t.slot - 1] === t.code &&
        t.name === event.names[t.code] &&
        t.regime === (f?.regime ?? 'censored') &&
        t.decision === (f?.orders.includes(t.book) ?? false) &&
        t.due === (t.decision ? (dates[i + 5] ?? null) : null) &&
        t.maturity === (dates[i + 20] ?? null) &&
        t.early === !!(t.active_exit && (!t.maturity || t.active_exit < t.maturity)) &&
        (!t.early || (!!t.due && t.active_exit! >= t.due)) &&
        near(t.edge, t.active - t.reference) &&
        near(t.avoided, t.early ? Math.max(0, t.edge) : 0) &&
        near(t.forgone, t.early ? Math.max(0, -t.edge) : 0) &&
        near(t.other, t.early ? 0 : t.edge)
    )
    used.add(k + t.book)
  }
  const fields = ['active', 'reference', 'edge', 'avoided', 'forgone', 'other'] as const
  for (const b of exits) {
    const rows = z.seats.filter((x) => x.book === b),
      s = z.split[b]
    check(
      rows.length === s.seats &&
        rows.filter((x) => x.early).length === s.sold &&
        fields.every((k) => near(s[k], sum(rows.map((x) => x[k]))))
    )
    const effects = z.attribution.filter((x) => x.dimension === 'event' && x.book === b)
    check(effects.length === p.admitted && new Set(effects.map((x) => x.key)).size === p.admitted)
    for (const r of effects) {
      const seats = rows.filter((x) => x.event === r.key)
      check(seats.length === 3 && fields.every((k) => near(r[k], sum(seats.map((x) => x[k])))))
    }
  }
}
export function validate(r: Report) {
  check(
    r.format === 'qp.rotation.v1' &&
      r.protocol === protocol &&
      r.historical === true &&
      r.forward_samples === 0 &&
      r.promotion_allowed === false &&
      r.actual_expenses === false &&
      r.initial === 300000 &&
      r.withdrawal === 30000 &&
      r.block === 4 &&
      r.draws === 10000 &&
      r.seed === 20261210 &&
      same(r.books, books)
  )
  const src = r.source
  check(
    src.persistence_protocol === parentProtocol &&
      hash(src.persistence_digest) &&
      hash(src.trades_digest) &&
      Object.keys(r.table_roots).length === 23 &&
      Object.values(r.table_roots).every(hash) &&
      src.point_in_time === false &&
      src.weight_proxy === '000985.SH' &&
      count(src.companies) &&
      src.leaders_protocol === priorProtocol &&
      [src.stock_digest, src.etf_digest, src.execution_digest, src.industry_root, src.leaders_digest].every(
        hash
      ) &&
      Object.keys(r.groups).length === 9 &&
      Object.entries(mapping).every(([c, g]) => r.groups[g][0] === c && !!r.groups[g][1])
  )
  check(
    r.bands.recent.from === '2024-03-01' &&
      r.bands.recent.through === '2026-11-13' &&
      r.bands.early.from === '2020-01-02' &&
      r.bands.early.through === '2022-10-31'
  )
  for (const p of [r.bands.recent, r.bands.early]) {
    const base = p.cases.standard,
      v = p.verdict
    check(Object.values(p.parent).every(hash) && count(p.sessions) && p.sessions > 0)
    validateEvidence(p)
    validateGroups(p)
    for (const k of tiers) validateScenario(p, k)

    for (const k of ['within', 'pullbacks'] as const) {
      const c = p.controls[k]
      check(
        c.control === k &&
          c.seed === (k === 'within' ? 20261210 : 20261211) &&
          c.planned === base.split.R.due &&
          c.target === base.stats.R.profit &&
          c.paths === 999 &&
          count(c.at_least) &&
          count(c.equal) &&
          count(c.unique) &&
          c.unique >= 1 &&
          c.unique <= 999 &&
          c.at_least <= 999 &&
          c.equal <= c.at_least &&
          Number.isFinite(c.low) &&
          Number.isFinite(c.high) &&
          Number.isFinite(c.median) &&
          Number.isFinite(c.median_exposure) &&
          c.low <= c.median &&
          c.median <= c.high &&
          v.above_random[k] === c.target > c.median
      )
    }
    const t = p.tests.admitted,
      stop = base.economics.spread <= 0 || base.stats.R.profit < 0 || base.equal.R.matched <= 0
    check(
      v.stop === stop &&
        v.status === (stop ? 'stop' : 'insufficient') &&
        v.promotion_allowed === false &&
        v.forward_samples === 0 &&
        v.direction === (t.gap == null ? 'unknown' : t.gap > 0 ? 'positive' : 'unsupported') &&
        v.identification ===
          (t.gap != null && t.gap > 0 && !t.sparse && t.low != null && t.low > 0 ? 'supported' : 'insufficient') &&
        same(
          v.not_ahead,
          books.filter((k) => k !== 'R' && base.stats.R.profit <= base.stats[k].profit)
        )
    )
  }
  const { recent, early } = r.bands
  const { same_direction, same_matched_direction, early_direction, ...primary } = r.verdict
  check(
    same(primary, recent.verdict) &&
      early_direction === early.verdict.direction &&
      same_direction ===
        (recent.cases.standard.economics.spread > 0 === early.cases.standard.economics.spread > 0) &&
      same_matched_direction ===
        (recent.cases.standard.equal.R.matched > 0 === early.cases.standard.equal.R.matched > 0)
  )
}
export async function openRotation(file: File): Promise<Report> {
  const data: Report = await archive(file, 'rotation')
  validate(data)
  return data
}
