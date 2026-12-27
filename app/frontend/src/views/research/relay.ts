import { mapping, type Band } from './industry'
import { reasons } from './leaders'
import { validateLedger, type EntryCase } from './entryLedger'
import { archive } from './researchArchive'
import { regimes, type State } from './rotation'
import { protocol as precursorProtocol, tiers } from './precursor'

export const protocol = 'ca631002e6464b9b1e1c862518ef6279971659603fe443f4d091d13289efc479'
export { tiers }
export const books = ['H', 'O', 'M', 'N', 'L', 'I', 'D', 'K'] as const
export const labels = {
  H: '领涨接力', O: '原三席', M: '涨幅前三', N: '原三席外前三',
  L: '后半区前三', I: '回调初筛', D: '持仓换股', K: '原仓持有',
}
export const plans = {
  H: '第 6 日开盘按接力名单买入，未换的席仍选原股',
  O: '第 6 日开盘按行业确认时的原三席买入',
  M: '第 6 日开盘买入前五日涨幅前三',
  N: '第 6 日开盘买入原三席之外的前五日涨幅前三',
  L: '第 6 日开盘买入初始排名后半区的前五日涨幅前三',
  I: '沿用第七阶段初筛，第 6 日开盘买入行业分歧或退潮时的原三席回调股',
  D: '第 1 日买原三席。第 6 日尝试卖出被替换的持仓，卖成后第 7 日用该席净款尝试买入候补股',
  K: '第 1 日买原三席，持有至原定退出日',
}
export const titles = {
  standard: '标准费用',
  double: '各账佣金、最低额与滑点翻倍',
  adverse: '仅 H 买卖各多 10 基点',
  delay: '仅 H 晚一天买',
  lag_all: '全部买入及 D 换仓晚一天',
}
export const roles = ['old', 'new', 'lag'] as const
export const names = { old: '原三席', new: '新锐组', lag: '补涨组' }
export type Book = typeof books[number]
export type Reference = Exclude<Book, 'H'>
export type Tier = typeof tiers[number]
type Role = typeof roles[number]
type Num = number | null
export interface Seat {
  code: string
  name: string
  rank: number
  role: Role
  valid: boolean
  rise: Num
  before: Num
  after: Num
  pre: Num
  post: Num
  place: Num
  change: Num
  whole: Num
  by_book: Record<Book, Num>
}
interface Opportunity {
  protocol: string
  event: string
  signal: string
  entry: string
  review: string | null
  start: string | null
  late: string | null
  end: string | null
  admission: keyof typeof reasons
  group: string
  etf: string
  name: string
  regime: State
  candidate: boolean
  ready: boolean
  trigger: boolean
  valid: number
  eligible: number
  needed: number
  orders: Record<Book, string[]>
  pairs: { out: string; into: string }[]
  seats: Seat[]
  gap: Num
  short: Num
  sector: Num
  market: Num
  winner: string | null
  runner: Num
  exits: number
  swaps: number
  origin: string
  seal: string
}
interface Group {
  events: number
  triggered: number
  pairs: number
  n: number
  wins: number
  gap: Num
  short: Num
  sparse: boolean
}
interface Test extends Group {
  ready: number
  short_n: number
  months: number
  median: Num
  win_rate: Num
  low: Num
  high: Num
  draws: number
  block: number
  defined: number
  winners: number
  old_share: Num
  new_share: Num
  lag_share: Num
  roles: {
    role: Role; n: number; mean: Num; relative: Num; short: Num; positive: number
    count: number; base: Num; winners: number; short_n: number; short_relative: Num
  }[]
}
interface Check extends Group {
  scope: 'admitted' | 'all'
  by: 'regime' | 'candidate' | 'exclude_group' | 'exclude_year'
  value: string
}
export const switchStates = {
  no_position: '原席未买入',
  censored_exit: '未到卖出日',
  censored_bid: '已卖，未到换入日',
  sell_ex_date: '卖出受阻 · 除权日',
  sell_no_reference: '卖出受阻 · 无参考价',
  sell_no_open: '卖出受阻 · 无开盘价',
  sell_outside_limit: '卖出受阻 · 超出限价',
  buy_ex_date: '换入受阻 · 除权日',
  buy_no_reference: '换入受阻 · 无参考价',
  buy_no_open: '换入受阻 · 无开盘价',
  buy_outside_limit: '换入受阻 · 超出限价',
  buy_unclosed: '换入受阻 · 已有持仓',
  buy_below_lot: '换入受阻 · 不足一手',
  filled: '已完成',
}
interface Rebalance {
  event: string
  out: string
  into: string
  sale: string | null
  bid: string | null
  status: keyof typeof switchStates
  funding: Num
  paid: Num
}
type Ledger = EntryCase<Book, 'H', 'O'>
interface Case extends Ledger {
  switch_equal: Ledger['equal']['O']
  switches: Rebalance[]
  attribution: ({ event: string; group: string; selection: number; price: number; share: number; switch: number } & Record<Book, number>)[]
}
interface Verdict {
  status: 'stop' | 'insufficient'
  stop: boolean
  direction: number
  matched: number
  switch: number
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
  source: { precursor_digest: string; precursor_protocol: string; trades_digest: string }
  bands: Record<Band, Period>
  verdict: Verdict & { early_direction: number }
}


function check(ok: boolean) {
  if (!ok) throw new Error('领涨接力协议或账目核验失败。')
}
const hash = (s: string) => typeof s === 'string' && /^[a-f0-9]{64}$/.test(s)
const name = (s: string) => typeof s === 'string' && !!s.trim() && s.length < 100
const count = (x: number) => Number.isSafeInteger(x) && x >= 0
const near = (a: number, b: number) => Number.isFinite(a) && Number.isFinite(b) && Math.abs(a - b) < 1e-8
const same = (a: Num, b: Num) => a === null || b === null ? a === b : near(a, b)
const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0)
const mean = (xs: number[]) => xs.length ? sum(xs) / xs.length : null
const validReturn = (x: Num) => x === null || (Number.isFinite(x) && x > -1)
const byCode = (a: Seat, b: Seat) => a.code < b.code ? -1 : a.code > b.code ? 1 : 0
const sameCodes = (a: string[], b: string[]) => a.length === b.length && a.every((v, i) => v === b[i])
const known = (n: Num): n is number => n !== null

// Group and winner denominators depend on the review roster and the specific end point.
function covered(e: Opportunity, key: 'whole' | 'change') {
  const pool = e.seats.filter(s => s.valid && s[key] !== null)
  return e.ready && pool.length >= e.needed && roles.every(role => pool.some(s => s.role === role)) ? pool : []
}

function validateEvent(e: Opportunity, days: string[]) {
  const i = days.indexOf(e.entry)
  check(
    i >= 0 && /^\d{4}-\d\d-\d\d$/.test(e.signal) && new Date(e.signal).toISOString().slice(0, 10) === e.signal &&
    (i ? e.signal === days[i - 1] : e.signal < days[0]) &&
    e.event === e.signal + '/' + e.etf && Object.keys(mapping).includes(e.etf) && mapping[e.etf] === e.group &&
    e.protocol === protocol && name(e.name) && hash(e.seal) && hash(e.origin) && Object.keys(reasons).includes(e.admission) &&
    e.review === (days[i + 4] ?? null) && e.start === (days[i + 5] ?? null) &&
    e.late === (days[i + 10] ?? null) && e.end === (days[i + 20] ?? null) && regimes.includes(e.regime) &&
    e.seats.length === e.eligible && e.eligible >= 8 && new Set(e.seats.map(s => s.code)).size === e.eligible &&
    e.needed === Math.max(8, Math.ceil(4 * e.eligible / 5))
  )
  const initial = [...e.seats].sort((a, b) => a.rank - b.rank)
  const old = initial.slice(0, 3)
  const ranked = initial.filter(s => s.valid).sort((a, b) => b.rise! - a.rise! || byCode(a, b))
  const outside = ranked.filter(s => s.role !== 'old')
  const lag = ranked.filter(s => s.role === 'lag')
  check(e.valid === ranked.length && (e.review !== null || !e.valid) &&
    e.ready === (e.valid >= e.needed && old.every(s => s.valid) && lag.length >= 3))
  const before = sum(ranked.map(s => s.before!)), after = sum(ranked.map(s => s.after!))
  for (const [j, s] of initial.entries()) {
    check(typeof s.code === 'string' && /^(00|60)\d{4}$/.test(s.code) && name(s.name) && s.rank === j + 1 &&
      s.role === (j < 3 ? 'old' : j < Math.floor(e.eligible / 2) ? 'new' : 'lag') &&
      typeof s.valid === 'boolean' && [s.rise, s.change, s.whole].every(validReturn) &&
      (e.late !== null || s.change === null) && (e.end !== null || s.whole === null))
    if (s.valid) {
      check(s.place === ranked.indexOf(s) + 1 && s.rise !== null && s.before! > 0 && s.after! > 0 &&
        near(s.pre!, s.before! / before) && near(s.post!, s.after! / after))
    } else {
      check([s.pre, s.post, s.before, s.after, s.place, s.rise].every(x => x === null))
    }
    for (const b of books) {
      if (s.by_book[b] === null) continue
      check(Number.isFinite(s.by_book[b]) && e.admission === 'admitted' &&
        (e.orders[b].includes(s.code) || (b === 'D' && e.pairs.some(p => p.into === s.code))))
    }
  }

  // Reconstruct the pairing from fifth-close fields only. Never refill a rejected pair.
  const incoming = outside.filter(s => s.place! <= 3 && s.rise! > 0 && s.post! > s.pre!)
  const outgoing = old.filter(s => s.place! > 3 && s.post! < s.pre!).sort((a, b) => a.rise! - b.rise! || byCode(a, b))
  const pairs = e.ready ? incoming.flatMap((s, j) => {
    const prev = outgoing[j]
    return prev && s.rise! > prev.rise! ? [{ out: prev.code, into: s.code }] : []
  }) : []
  check(e.trigger === (pairs.length > 0) && e.pairs.length === pairs.length &&
    e.pairs.every((p, j) => p.out === pairs[j].out && p.into === pairs[j].into))
  const baseline = old.map(s => s.code)
  const top = (xs: Seat[]) => e.ready ? xs.slice(0, 3).map(s => s.code) : baseline
  const o = e.orders
  const switched = baseline.map(c => pairs.find(p => p.out === c)?.into ?? c)
  const screen = e.regime === 'fade' || e.regime === 'split'
  check([o.O, o.D, o.K].every(x => sameCodes(x, baseline)) && sameCodes(o.H, switched) &&
    sameCodes(o.M, top(ranked)) && sameCodes(o.N, top(outside)) && sameCodes(o.L, top(lag)) &&
    e.candidate === (o.I.length > 0) && sameCodes(o.I, baseline.filter(c => o.I.includes(c))) &&
    (screen || !e.candidate) && old.every(s => !s.valid || o.I.includes(s.code) === (screen && s.rise! < 0)))

  const byCodeMap = new Map(e.seats.map(s => [s.code, s]))
  function gap(key: 'whole' | 'change') {
    const diffs = pairs.map(p => {
      const a = byCodeMap.get(p.into)![key], b = byCodeMap.get(p.out)![key]
      return a === null || b === null ? null : a - b
    })
    return diffs.every(known) ? mean(diffs) : null
  }
  const pool = covered(e, 'whole').sort((a, b) => b.whole! - a.whole! || byCode(a, b))
  check(same(e.gap, gap('whole')) && same(e.short, gap('change')) &&
    e.winner === (pool[0]?.code ?? null) && same(e.runner, mean(pool.map(s => s.whole!))) &&
    validReturn(e.market) && validReturn(e.sector) && (e.end !== null || (e.market === null && e.sector === null)) &&
    count(e.exits) && count(e.swaps) && e.exits <= pairs.length && e.swaps <= e.exits &&
    (e.admission === 'admitted' || e.exits === 0) &&
    e.swaps === pairs.filter(p => byCodeMap.get(p.into)!.by_book.D !== null).length)
}

function validateGroup(g: Group, events: Opportunity[]) {
  const valid = events.filter(e => e.gap !== null)
  const months = new Set(valid.map(e => e.entry.slice(0, 7))).size
  check(g.events === events.length && g.triggered === events.filter(e => e.trigger).length &&
    g.pairs === sum(events.map(e => e.pairs.length)) && g.n === valid.length &&
    g.wins === valid.filter(e => e.gap! > 0).length && same(g.gap, mean(valid.map(e => e.gap!))) &&
    same(g.short, mean(events.map(e => e.short).filter(known))) && g.sparse === (g.n < 10 || months < 4))
  return months
}

function validateTest(t: Test, events: Opportunity[]) {
  const months = validateGroup(t, events)
  const values = events.map(e => e.gap).filter(known).sort((a, b) => a - b)
  const median = t.n ? (values[Math.floor(t.n / 2)] + values[Math.floor((t.n - 1) / 2)]) / 2 : null
  check(t.ready === events.filter(e => e.ready).length && t.months === months && same(t.median, median) &&
    t.short_n === events.filter(e => e.short !== null).length &&
    same(t.win_rate, t.n ? t.wins / t.n : null) && t.draws === 10000 && t.block === 4 &&
    count(t.defined) && t.defined <= t.draws &&
    (t.defined < 9500 ? t.low === null && t.high === null :
      Number.isFinite(t.low) && Number.isFinite(t.high) && t.low! <= t.high!))
  const pools = events.map(e => covered(e, 'whole')).filter(seats => seats.length)
  const short = events.map(e => covered(e, 'change')).filter(seats => seats.length)
  const wins = events.flatMap(e => e.seats.filter(s => s.code === e.winner).map(s => s.role))
  check(t.winners === wins.length && t.winners === pools.length && t.roles.length === roles.length)
  for (const role of roles) {
    const g = t.roles.find(row => row.role === role)!
    const avg = (pool: Seat[], key: 'whole' | 'change') => mean(pool.filter(s => s.role === role).map(s => s[key]!))!
    const returns = pools.map(pool => avg(pool, 'whole'))
    const relative = returns.map((v, i) => v - mean(pools[i].map(s => s.whole!))!)
    const counts = pools.map(pool => pool.filter(s => s.role === role).length)
    const recent = short.map(pool => avg(pool, 'change'))
    check(g.winners === wins.filter(r => role === r).length &&
      same(t[`${role}_share`], t.winners ? g.winners / t.winners : null) &&
      g.count === sum(counts) && same(g.base, mean(counts.map((n, i) => n / pools[i].length))) &&
      g.n === returns.length && same(g.mean, mean(returns)) && same(g.relative, mean(relative)) &&
      g.short_n === recent.length && same(g.short, mean(recent)) &&
      same(g.short_relative, mean(recent.map((v, i) => v - mean(short[i].map(s => s.change!))!))) &&
      g.positive === returns.filter(v => v > 0).length)
  }
}

function validateSwitches(p: Period, tier: Tier, admitted: Opportunity[]) {
  const days = p.cases.standard.daily.D.map(d => d.day)
  const items = p.cases[tier].switches
  let n = 0
  for (const e of admitted) {
    const at = days.indexOf(e.entry) + 5 + Number(tier === 'lag_all')
    let sold = 0, bought = 0
    for (const pair of e.pairs) {
      const line = items[n++]
      const { status, sale, bid, funding, paid } = line
      check(line.event === e.event && pair.out === line.out && pair.into === line.into &&
        sale === (days[at] ?? null) && bid === (days[at + 1] ?? null) && Object.keys(switchStates).includes(status))
      const received = funding !== null
      check((!sale) === (status === 'censored_exit') && (!bid && received) === (status === 'censored_bid') &&
        received === (status === 'filled' || status === 'censored_bid' || status.startsWith('buy_')) &&
        (paid !== null) === (status === 'filled') && (!received || (Number.isFinite(funding) && funding > 0)) &&
        (paid === null || (Number.isFinite(paid) && paid > 0 && received && paid <= funding)))
      if (tier === 'standard') {
        check((!sale || (e.seats.find(s => s.code === pair.out)!.by_book.D === null) === (status === 'no_position')) &&
          (e.seats.find(s => s.code === pair.into)!.by_book.D !== null) === (paid !== null))
      }
      if (received) sold++
      if (paid !== null) bought++
    }
    if (tier === 'standard') check(sold === e.exits && bought === e.swaps)
  }
  check(n === items.length)
}

function validateCase(p: Period, tier: Tier, admitted: Opportunity[]) {
  const z = p.cases[tier]
  validateLedger(p, z, tier, books, 'H', 'O')
  validateSwitches(p, tier, admitted)
  const eq = z.switch_equal
  const { D, K } = z.stats
  const invested = Math.max(eq.prior + eq.post, eq.A_prior + eq.A_post)
  check(eq.intervals.length === 3 && eq.intervals.every((r, i) => r.block === [4, 2, 6][i] && r.defined === 10000 &&
    Number.isFinite(r.low) && Number.isFinite(r.high) && r.low <= r.high))
  check(near(eq.net, D.profit) && near(eq.A_net, K.profit) && near(eq.actual, D.profit - K.profit) &&
    near(eq.matched + eq.unmatched, eq.actual) && near(eq.matched, eq.matched_net - eq.matched_A_net) &&
    near(eq.fees, D.costs) && near(eq.A_fees, K.costs) &&
    near(eq.matched_net, eq.scaled_intraday + eq.scaled_overnight - eq.fees) &&
    near(eq.matched_A_net, eq.scaled_A_intraday + eq.scaled_A_overnight - eq.A_fees) &&
    same(eq.overlap, invested ? (eq.common_prior + eq.common_post) / invested : null))
  check(books.every(b => near(z.stats[b].profit, sum(z.attribution.map(a => a[b])))))
  const byEvent = new Map(z.attribution.map(r => [r.event, r]))
  check(z.attribution.length === p.admitted && byEvent.size === p.admitted)
  for (const e of admitted) {
    const a = byEvent.get(e.event)!
    check(a.group === e.group && near(a.selection, a.H - a.O) && near(a.price, a.M - a.O) &&
      near(a.share, a.H - a.M) && near(a.switch, a.D - a.K))
    if (tier === 'standard') {
      check(books.every(b => near(a[b], sum(e.seats.map(s => s.by_book[b] ?? 0)))))
    }
  }
}

export function validate(r: Report) {
  check(
    r.format === 'qp.relay.v1' && r.protocol === protocol && r.historical === true && r.forward_samples === 0 &&
    r.promotion_allowed === false && r.actual_expenses === false && r.initial === 300000 && r.withdrawal === 30000 &&
    r.draws === 10000 && r.block === 4 && r.seed === 20261210 &&
    JSON.stringify(r.books) === JSON.stringify(books) && hash(r.source.precursor_digest) &&
    hash(r.source.trades_digest) && r.source.precursor_protocol === precursorProtocol &&
    r.bands.recent.from === '2024-03-01' && r.bands.recent.through === '2026-11-13' &&
    r.bands.early.from === '2020-01-02' && r.bands.early.through === '2022-10-31'
  )
  for (const p of [r.bands.recent, r.bands.early]) {
    const admitted = p.events.filter(e => e.admission === 'admitted')
    check(count(p.sessions) && p.sessions > 0 && count(p.onsets) && p.events.length <= p.onsets &&
      new Set(p.events.map(e => e.event)).size === p.events.length && admitted.length === p.admitted)
    for (const tier of tiers) validateCase(p, tier, admitted)
    const base = p.cases.standard, days = base.daily.H.map(d => d.day), q = p.random
    for (const event of p.events) validateEvent(event, days)
    validateTest(p.test, admitted)
    validateTest(p.all_test, p.events)
    const expected = new Set<string>()
    for (const scope of ['admitted', 'all']) {
      for (const key of ['regime/split', 'regime/fade', 'regime/continue', 'regime/unknown', 'candidate/yes', 'candidate/no']) {
        expected.add(scope + '/' + key)
      }
      for (const e of scope === 'all' ? p.events : admitted) {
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
        if (row.by === 'candidate') return e.candidate === (row.value === 'yes')
        return e.regime === row.value
      }))
    }
    check(expected.size === 0)
    const stop = base.stats.H.profit <= 0 || base.economics.spread <= 0 || base.equal.O.matched <= 0
    const actionable = admitted.filter(e => e.start && e.ready)
    check(q.paths === 999 && count(q.at_least) && q.at_least <= q.paths && Number.isFinite(q.median) &&
      count(q.unique) && q.unique >= 1 && q.unique <= q.paths && q.seed === r.seed && near(q.target, base.stats.H.profit) &&
      q.planned === sum(actionable.map(e => e.pairs.length)) && q.pool === sum(actionable.map(e => e.valid - 3)) &&
      near(p.verdict.direction, base.economics.spread) && near(p.verdict.matched, base.equal.O.matched) &&
      near(p.verdict.switch, base.switch_equal.actual) && p.verdict.stop === stop &&
      p.verdict.status === (stop ? 'stop' : 'insufficient') && p.verdict.promotion_allowed === false)
  }
  const main = r.bands.recent.verdict
  check(near(r.verdict.early_direction, r.bands.early.verdict.direction) &&
    r.verdict.promotion_allowed === false && r.verdict.stop === main.stop && r.verdict.status === main.status &&
    near(r.verdict.direction, main.direction) && near(r.verdict.matched, main.matched) && near(r.verdict.switch, main.switch))
}

export async function openRelay(file: File): Promise<Report> {
  const result = await archive(file, 'relay')
  validate(result)
  return result
}
