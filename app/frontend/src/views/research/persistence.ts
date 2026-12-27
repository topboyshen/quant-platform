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

export const protocol = 'd86e6badb7ae37dc29f1b6840259fae3a9f7624eec4d38b3eb7f40ba0d9103ae'
export const books = ['P', 'A', 'S', 'X', 'D', 'E', 'M', 'F'] as const
export const labels = {
  P: '入场过滤',
  A: '全留三席',
  S: '只看同行落后',
  X: '换配对同行',
  D: '第五日复查',
  E: '统一短持',
  M: '配对同行',
  F: '行业 ETF',
}
export const tiers = ['standard', 'double', 'adverse', 'late', 'partial', 'lag_all'] as const
export const titles = {
  standard: '标准费用',
  double: '各账佣金与滑点翻倍',
  adverse: 'P 每边多 10 基点',
  late: 'P 晚一天买',
  partial: 'P 约半量买',
  lag_all: '全部晚一天买',
}
export const states = { sustained: '持续迹象', mixed: '分歧', warning: '衰竭预警', unknown: '未知' }
export const horizons = [20, 5, 10, 15] as const
export const times = { 5: '入场后 5 日', 10: '入场后 10 日', 20: '入场后 20 日', 15: '复查后 15 日' }
export type Book = (typeof books)[number]
export type Tier = (typeof tiers)[number]
export type Horizon = (typeof horizons)[number]
type State = keyof typeof states
type Num = number | null
type Flag = boolean | null
export type Scope = 'admitted' | 'all'
interface Evidence {
  event: string
  code: string
  slot: number
  group: string
  asof: string
  offset: 0 | 5
  score: Num
  warn: Flag
  state: State
}
export interface Forecast extends Evidence {
  name: string
  peer: string
  signal: string
  origin: string
  peers: number
  eligible: number
  universe: string
  protocol: string
  prices: number[]
  amounts: number[]
  median: Num
  ret5: Num
  mean5: Num
  up: Num
  down: Num
  relative: Flag
  below: Flag
  heavy: Flag
  seal: string
  previous: string | null
}
export interface Outcome extends Evidence {
  horizon: Horizon
  admission: Onset['admission']
  matched: number
  rank: Num
  first: State
  forecast: string
  reason: string
  entry: string
  start: string | null
  end: string | null
  relative: Num
  ew: Num
  change: Num
  worst: Num
  best: Num
  top: Flag
  bottom: Flag
  lower: Flag
  upper: Flag
  severe: Flag
  closes: Num
}
interface Bucket {
  planned: number
  observed: number
  missing: number
  bottom: number
  top: number
  lower: number
  upper: number
  mean: Num
  median: Num
  relative: Num
  loss_rate: Num
  paths: number
  severe: number
  severe_rate: Num
}
interface Group {
  scope: Scope
  offset: 0 | 5
  horizon: Horizon
}
export interface Diagnostic extends Group {
  planned: number
  known: number
  unknown: number
  observed: number
  missing: number
  warnings: number
  coverage: Num
  alerted: number
  retained: number
  caught: number
  missed: number
  false_alarms: number
  lost_top: number
  kept_top: number
  precision: Num
  rest_rate: Num
  recall: Num
  retention: Num
  delta: Num
  auc: Num
  mixed_events: number
  within: Num
  interval: null | {
    low: Num
    high: Num
    defined: number
    omitted: number
    months: number
    counts: number[]
    estimate: Num
  }
  keep: Bucket
  warning: Bucket
  unknowns: Bucket
}
interface Net {
  P: number
  A: number
  D: number
  edge: number
  avoided: number
  forgone: number
  resize: number
  review_edge: number
}
interface Seat extends Net {
  event: string
  group: string
  code: string
  name: string
  slot: number
  skipped: boolean
  score: Num
  review_score: Num
  P_reason: string
  A_reason: string
  tail: string
  A_entry: string | null
  A_through: string | null
  D_through: string | null
}
interface Impact {
  keys: string[]
  total: number
  remaining: number
  removed: number
  positive_share: Num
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
  split: Net & { planned: number; skipped: number; winners: number; losers: number; unfilled: number }
  attribution: (Net & {
    dimension: 'event' | 'group' | 'tail' | 'code'
    key: string
    seats: number
    skipped: number
  })[]
  impact: Record<'event' | 'group' | 'code', Impact>
}
interface Verdict {
  status: 'stop' | 'insufficient'
  stop: boolean
  identification: 'unsupported' | 'uncertain' | 'historical_only'
  promotion_allowed: false
  forward_samples: 0
  pause: Tier[]
  not_ahead: Book[]
  above_random: boolean
  positive_lower: boolean
}
interface Control {
  paths: number
  median: number
  target: number
  at_least: number
  equal: number
  planned: number
  low: number
  high: number
  median_exposure: number
  seed: number
  book: 'P' | 'D'
}
interface Period {
  from: string
  through: string
  sessions: number
  onsets: number
  admitted: number
  forecast_root: string | null
  parent: { events: string; accounts: string; signal_root: string }
  cases: Record<Tier, Case>
  controls: Record<'P' | 'D', Control>
  verdict: Verdict
  events: Onset[]
  forecasts: Forecast[]
  outcomes: Outcome[]
  diagnostics: Diagnostic[]
  grades: (Bucket & Group & { score: Num })[]
  transitions: (Bucket & { scope: Scope; first: State; state: State })[]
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
  verdict: Verdict & { same_direction: boolean }
  source: {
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
const unit = (x: Num) => x === null || (Number.isFinite(x) && x >= 0 && x <= 1 + 1e-10)
const sum = (xs: number[]) => xs.reduce((n, x) => n + x, 0)
function check(ok: boolean) {
  if (!ok) throw new Error('研究协议或文件中的账目不一致。')
}

const ratio = (n: number, d: number) => (d ? n / d : null)
const median = (a: number[]) => {
  const v = a.slice().sort((x, y) => x - y)
  return a.length ? (v[Math.floor(a.length / 2)] + v[Math.floor((a.length - 1) / 2)]) / 2 : null
}
const equal = (a: Num, b: Num) => (a === null || b === null ? a === b : near(a, b))

function testSignal(f: Forecast) {
  const q = f.prices,
    values = f.amounts
  check(
    count(f.peers) &&
      f.peers <= f.eligible &&
      ((q.length === 6 && values.length === 5) || (!q.length && !values.length)) &&
      [...q, ...values].every(x => Number.isFinite(x) && x > 0) &&
      (f.peers ? Number.isFinite(f.median) : f.median === null)
  )
  if (f.peers < 8 || !q.length) {
    check(
      f.state === 'unknown' &&
        [f.score, f.warn, f.up, f.down, f.relative, f.below, f.heavy, f.mean5, f.ret5].every(x => x === null)
    )
    return
  }
  const ret = q[5] / q[0] - 1,
    mean = sum(q.slice(1)) / 5
  const up = sum(values.filter((_, i) => q[i + 1] > q[i])),
    down = sum(values.filter((_, i) => q[i + 1] < q[i]))
  const flags = [ret < f.median!, q[5] < mean, down > up],
    score = flags.filter(Boolean).length
  check(
    near(f.ret5!, ret) &&
      near(f.mean5!, mean) &&
      near(f.up!, up) &&
      near(f.down!, down) &&
      same(flags, [f.relative, f.below, f.heavy]) &&
      score === f.score &&
      f.warn === score >= 2 &&
      f.state === ['sustained', 'mixed', 'warning', 'warning'][score]
  )
}

function validateEvidence(p: Period) {
  const days = p.cases.standard.daily.A.map(v => v.day)
  const entries = new Map(p.events.map(e => [e.event, e]))
  check(
    entries.size === p.onsets &&
      p.events.length === p.onsets &&
      p.events.filter(e => e.admission === 'admitted').length === p.admitted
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
        codes.every(c => /^(00|60)\d{4}$/.test(c) && typeof e.names[c] === 'string' && !!e.names[c])
    )
    for (const c of e.picks.A!) {
      markers.add(e.event + c + '/0')
      if (i + 4 < days.length) markers.add(e.event + c + '/5')
    }
  }
  const needed = new Map<string, Forecast>(),
    first = new Map<string, State>()
  const usedSeals = new Set<string>(),
    ranks = new Set<string>()
  let last: string | null = null,
    previous = ''
  for (const f of p.forecasts) {
    const e = entries.get(f.event)!,
      i = days.indexOf(e.entry)
    check(
      markers.delete(f.event + f.code + '/' + f.offset) &&
        e.seal === f.origin &&
        f.protocol === protocol &&
        hash(f.universe) &&
        f.slot >= 1 &&
        f.slot <= 3 &&
        f.code === e.picks.A![f.slot - 1] &&
        f.peer === e.picks.M![f.slot - 1] &&
        e.names[f.code] === f.name &&
        f.group === e.group &&
        f.eligible === e.eligible &&
        f.signal === e.signal &&
        f.asof === (f.offset ? days[i + 4] : e.signal) &&
        f.asof >= previous &&
        f.previous === last &&
        hash(f.seal)
    )
    check(!usedSeals.has(f.seal))
    usedSeals.add(f.seal)
    testSignal(f)
    last = f.seal
    previous = f.asof
    if (!f.offset) first.set(f.event + f.code, f.state)
    for (const h of f.offset ? [15] : [5, 10, 20]) needed.set(f.event + f.code + '/' + h, f)
  }
  check(!markers.size && last === p.forecast_root)
  for (const o of p.outcomes) {
    const e = entries.get(o.event)!,
      key = o.event + o.code + '/' + o.horizon,
      f = needed.get(key)!
    const i = days.indexOf(e.entry) + f.offset,
      n = o.matched,
      r = o.rank
    check(
      needed.delete(key) &&
        o.forecast === f.seal &&
        o.slot === f.slot &&
        o.group === e.group &&
        o.admission === e.admission &&
        o.entry === e.entry &&
        o.offset === f.offset &&
        o.score === f.score &&
        o.warn === f.warn &&
        o.asof === f.asof &&
        o.state === f.state &&
        o.first === first.get(o.event + o.code) &&
        o.start === (days[i] ?? null) &&
        o.end === (days[i + o.horizon] ?? null) &&
        count(n) &&
        n <= e.eligible
    )
    if (r !== null) {
      const place = o.event + '/' + o.horizon + '/' + r
      check(!ranks.has(place))
      ranks.add(place)
    }
    if (r === null) check(!!o.reason && [o.top, o.bottom, o.lower, o.upper].every(v => v === null))
    else
      check(
        !o.reason &&
          !!o.end &&
          count(r) &&
          r > 0 &&
          r <= n &&
          n >= 8 &&
          o.top === r <= 3 &&
          o.bottom === r > n - 3 &&
          o.upper === r <= Math.ceil(n / 10) &&
          o.lower === r > n - Math.ceil(n / 10) &&
          Number.isFinite(o.change) &&
          Number.isFinite(o.ew) &&
          near(o.relative!, o.change! - o.ew!)
      )
    if (o.severe !== null)
      check(
        o.closes === o.horizon &&
          Number.isFinite(o.worst) &&
          Number.isFinite(o.best) &&
          o.worst! <= o.best! &&
          (Math.abs(o.worst! + 0.1) < 1e-10 || o.severe === o.worst! < -0.1)
      )
  }
  check(!needed.size)
}

function bucket(v: Bucket, rows: Outcome[]) {
  const seen = rows.filter(o => o.rank !== null),
    n = seen.length
  const path = rows.filter(o => o.severe !== null)
  const moves = seen.map(o => o.change!)
  check(
    v.planned === rows.length &&
      v.observed === n &&
      v.missing === rows.length - n &&
      v.paths === path.length &&
      v.severe === path.filter(o => o.severe).length &&
      equal(v.severe_rate, ratio(v.severe, path.length)) &&
      equal(v.loss_rate, ratio(moves.filter(x => x < 0).length, n)) &&
      equal(v.mean, ratio(sum(moves), n)) &&
      equal(v.median, median(moves)) &&
      equal(v.relative, ratio(sum(seen.map(o => o.relative!)), n))
  )
  for (const k of ['bottom', 'top', 'lower', 'upper'] as const) check(v[k] === seen.filter(o => o[k]).length)
}

function validateGroups(p: Period) {
  check(p.diagnostics.length === 8 && p.grades.length === 40 && p.transitions.length === 32)
  for (const scope of ['admitted', 'all'] as const) {
    const sample = p.outcomes.filter(o => scope === 'all' || o.admission === 'admitted')
    for (const h of horizons) {
      const match = (x: Group) => x.scope === scope && x.horizon === h && x.offset === (h === 15 ? 5 : 0)
      const d = p.diagnostics.find(match)!
      const rows = sample.filter(o => o.horizon === h)
      const { warning: w, keep: k } = d
      bucket(
        w,
        rows.filter(o => o.warn)
      )
      bucket(
        k,
        rows.filter(o => o.warn === false)
      )
      bucket(
        d.unknowns,
        rows.filter(o => o.warn === null)
      )
      const measured = rows.filter(o => o.warn !== null && o.rank !== null)
      const bad = measured.filter(r => r.bottom)
      const good = measured.filter(r => !r.bottom)
      const score = sum(bad.map(a => sum(good.map(b => (a.score === b.score ? 0.5 : a.score! > b.score! ? 1 : 0)))))
      const paired: number[] = []
      for (const event of new Set(measured.map(o => o.event))) {
        const seats = measured.filter(o => o.event === event)
        const rates = [true, false].map(flag => {
          const subset = seats.filter(o => o.warn === flag)
          return ratio(subset.filter(o => o.bottom).length, subset.length)
        })
        if (rates[0] !== null && rates[1] !== null) paired.push(rates[0] - rates[1])
      }
      check(
        d.planned === rows.length &&
          d.known === w.planned + k.planned &&
          d.unknown === d.planned - d.known &&
          d.observed === measured.length &&
          d.missing === d.known - d.observed &&
          d.alerted === w.observed &&
          d.retained === k.observed &&
          d.caught === w.bottom &&
          d.missed === k.bottom &&
          d.lost_top === w.top &&
          d.kept_top === k.top &&
          d.false_alarms === d.alerted - d.caught &&
          d.warnings === w.planned &&
          equal(d.coverage, ratio(d.warnings, d.known)) &&
          equal(d.precision, ratio(w.bottom, w.observed)) &&
          equal(d.rest_rate, ratio(k.bottom, k.observed)) &&
          equal(d.recall, ratio(w.bottom, bad.length)) &&
          equal(d.retention, ratio(k.top, k.top + w.top)) &&
          equal(d.delta, d.precision === null || d.rest_rate === null ? null : d.precision - d.rest_rate) &&
          d.mixed_events === paired.length &&
          equal(d.within, ratio(sum(paired), paired.length)) &&
          equal(d.auc, ratio(score, bad.length * good.length)) &&
          unit(d.auc)
      )
      if (h === 20 && scope === 'admitted') {
        const u = d.interval!,
          complete = p.cases.standard.months.filter(x => x.complete).map(x => x.month)
        const a = measured.filter(o => complete.includes(o.entry.slice(0, 7)))
        const counts = [true, false].flatMap(flag => {
          const set = a.filter(o => o.warn === flag)
          return [set.filter(o => o.bottom).length, set.length]
        })
        check(
          u.months === complete.length &&
            same(counts, u.counts) &&
            count(u.defined) &&
            count(u.omitted) &&
            u.defined + u.omitted === 10000 &&
            equal(u.estimate, counts[1] && counts[3] ? counts[0] / counts[1] - counts[2] / counts[3] : null) &&
            (u.defined >= 9500
              ? u.low !== null && u.high !== null && u.low >= -1 && u.low <= u.high && u.high <= 1
              : u.low === null && u.high === null)
        )
      } else check(d.interval === null)
      for (const g of [0, 1, 2, 3, null]) {
        bucket(
          p.grades.find(x => match(x) && x.score === g)!,
          rows.filter(o => o.score === g)
        )
      }
    }
    for (const first of Object.keys(states))
      for (const state of Object.keys(states)) {
        bucket(
          p.transitions.find(t => t.scope === scope && t.first === first && t.state === state)!,
          sample.filter(o => o.offset === 5 && o.first === first && o.state === state)
        )
      }
  }
}

function validateScenario(p: Period, tier: Tier) {
  const z = p.cases[tier],
    { P, A, D } = z.stats,
    e = z.economics,
    s = z.split
  for (const b of books) {
    const daily = tier === 'standard' ? z.daily[b] : undefined
    if (tier === 'standard') check(Array.isArray(daily) && daily!.every((x, i) => x.day === z.daily.A[i].day))
    validateAccount(p, z.stats[b], daily)
    if (['partial', 'adverse', 'late'].includes(tier) && b !== 'P') check(same(z.stats[b], p.cases.standard.stats[b]))
    const m = z.payouts[b],
      gaps = z.windows.map(w => w[`${b}_gap`])
    check(
      m.full === gaps.filter(x => x === 0).length &&
        equal(m.median_gap, median(gaps)) &&
        m.preserve === z.windows.filter(w => w[`${b}_gap`] === 0 && w[`${b}_nav`] >= 300000).length &&
        z.windows.every(w => w[`${b}_gap`] >= 0 && w[`${b}_paid`] >= 0 && near(w[`${b}_paid`] + w[`${b}_gap`], 360000))
    )
  }
  const complete = z.months.filter(m => m.complete)
  check(
    e.months === complete.length &&
      e.months >= 12 &&
      z.windows.length === e.months - 11 &&
      near(e.active, P.profit) &&
      near(e.reference, A.profit) &&
      near(e.spread, P.nav - A.nav) &&
      near(e.initial_factor, A.nav / 300000) &&
      near(e.factor, sum(complete.map(m => A.nav / m.reference_end))) &&
      near(e.break_even, e.spread / e.factor)
  )
  for (const [i, w] of z.windows.entries()) {
    check(
      w.start === complete[i].month &&
        w.through === complete[i + 11].through &&
        near(w.spread, w.P_profit - w.A_profit)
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
        near(c.profit, P.profit - c.nominal) &&
        Number.isFinite(c.low) &&
        Number.isFinite(c.high) &&
        c.low <= c.high &&
        c.wins === z.windows.filter(w => w.spread > w.factor * c.monthly + w.initial_factor * c.upfront).length
    )
  }
  check(
    s.planned === p.admitted * 3 &&
      s.skipped ===
        p.outcomes.filter(o => o.horizon === 20 && o.admission === 'admitted' && o.warn !== false).length &&
      near(s.P, P.profit) &&
      near(s.A, A.profit) &&
      near(s.D, D.profit) &&
      near(s.edge, e.spread) &&
      near(s.edge, s.avoided - s.forgone + s.resize) &&
      near(s.review_edge, s.D - s.A)
  )
  if (tier !== 'standard') {
    check(!z.seats.length && !z.attribution.length)
    return
  }
  const outcomes = new Map(
    p.outcomes.filter(o => o.horizon === 20 && o.admission === 'admitted').map(o => [o.event + o.code, o])
  )
  const reviews = new Map(p.outcomes.filter(o => o.horizon === 15).map(o => [o.event + o.code, o.score]))
  for (const t of z.seats) {
    const k = t.event + t.code,
      o = outcomes.get(k)!
    check(
      outcomes.delete(k) &&
        t.score === o.score &&
        t.slot === o.slot &&
        t.group === o.group &&
        t.review_score === (reviews.get(k) ?? null) &&
        t.skipped === (o.warn !== false) &&
        near(t.edge, t.P - t.A) &&
        near(t.review_edge, t.D - t.A) &&
        t.tail === (o.rank === null ? 'missing' : o.top ? 'high' : o.bottom ? 'low' : 'middle') &&
        t.avoided === (t.skipped ? Math.max(0, -t.A) : 0) &&
        t.forgone === (t.skipped ? Math.max(0, t.A) : 0) &&
        (t.skipped ? t.P === 0 && t.resize === 0 && t.P_reason === 'held_cash' : near(t.resize, t.edge))
    )
  }
  check(
    !outcomes.size &&
      s.losers === z.seats.filter(t => t.avoided > 0).length &&
      s.winners === z.seats.filter(t => t.forgone > 0).length &&
      s.unfilled === z.seats.filter(t => t.skipped && t.A_reason !== 'filled').length
  )
  for (const k of ['edge', 'P', 'A', 'D', 'avoided', 'forgone', 'resize', 'review_edge'] as const)
    check(near(sum(z.seats.map(t => t[k])), s[k]))
  for (const dim of ['event', 'code', 'group', 'tail'] as const) {
    const rows = z.attribution.filter(x => x.dimension === dim)
    check(rows.length === new Set(z.seats.map(x => x[dim])).size && new Set(rows.map(r => r.key)).size === rows.length)
    for (const row of rows) {
      const seats = z.seats.filter(t => t[dim] === row.key)
      check(seats.length > 0 && seats.length === row.seats && row.skipped === seats.filter(t => t.skipped).length)
      for (const k of ['edge', 'avoided', 'forgone', 'resize', 'review_edge'] as const)
        check(near(row[k], sum(seats.map(t => t[k]))))
    }
    if (dim === 'tail') continue
    const v = z.impact[dim]
    const top = rows.sort((a, b) => b.edge - a.edge || (a.key < b.key ? -1 : 1)).slice(0, dim === 'event' ? 2 : 1)
    check(
      same(
        v.keys,
        top.map(x => x.key)
      ) &&
        near(v.total, s.edge) &&
        near(v.removed, sum(top.map(x => x.edge))) &&
        near(v.remaining, v.total - v.removed)
    )
  }
}

export function validate(r: Report) {
  check(
    r.format === 'qp.persistence.v1' &&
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
    src.point_in_time === false &&
      src.weight_proxy === '000985.SH' &&
      count(src.companies) &&
      src.leaders_protocol === priorProtocol &&
      [src.stock_digest, src.etf_digest, src.execution_digest, src.industry_root, src.leaders_digest].every(hash) &&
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
    for (const k of ['P', 'D'] as const) {
      const c = p.controls[k]
      check(
        c.book === k &&
          c.paths === 999 &&
          c.seed === (k === 'P' ? 20261210 : 20261211) &&
          c.target === base.stats[k].profit &&
          count(c.at_least) &&
          count(c.equal) &&
          c.equal <= c.at_least &&
          c.at_least <= 999 &&
          c.low <= c.median &&
          c.median <= c.high &&
          c.planned ===
            (k === 'P'
              ? base.split.skipped
              : p.outcomes.filter(o => o.horizon === 15 && o.admission === 'admitted' && o.warn).length)
      )
    }
    const d = p.diagnostics.find(x => x.horizon === 20 && x.scope === 'admitted')!
    const id =
      d.delta !== null && d.delta <= 0
        ? 'unsupported'
        : d.delta === null || (d.interval!.low ?? 0) <= 0
          ? 'uncertain'
          : 'historical_only'
    const stop = base.economics.spread <= 0 || base.stats.P.profit < 0
    const pause = tiers.filter(
      k => p.cases[k].stats.P.drawdown > 0.15 || p.cases[k].stats.P.drawdown > p.cases[k].stats.A.drawdown
    )
    const behind = books.slice(1).filter(k => base.stats.P.profit <= base.stats[k].profit)
    check(
      v.promotion_allowed === false &&
        v.forward_samples === 0 &&
        v.stop === stop &&
        same(v.pause, pause) &&
        same(v.not_ahead, behind) &&
        v.status === (stop ? 'stop' : 'insufficient') &&
        v.identification === id &&
        v.positive_lower === base.costs[0].low > 0 &&
        v.above_random === base.stats.P.profit > p.controls.P.median
    )
  }
  const { same_direction, ...primary } = r.verdict
  check(
    same(primary, r.bands.recent.verdict) &&
      same_direction === (r.bands.recent.cases.standard.split.edge > 0 === r.bands.early.cases.standard.split.edge > 0)
  )
}

export async function openPersistence(file: File): Promise<Report> {
  const r = await archive(file, 'persistence')
  validate(r)
  return r
}
