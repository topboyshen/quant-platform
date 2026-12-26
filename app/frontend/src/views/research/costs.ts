import { archive } from './researchArchive'

export type Key = 'Mr' | 'L' | 'Er'
export type Tier = 'standard' | 'double' | 'adverse' | 'custom'
export const keys: Key[] = ['Mr', 'L', 'Er']
export const labels = { Mr: '主动动量', L: '60 日等权', Er: '20 日等权' }
export const tiers: Tier[] = ['standard', 'double', 'adverse', 'custom']
export const policies = { standard: '标准费用', double: '双倍费用', adverse: '仅主动加 5 基点', custom: '自填费率' }
export const protocol = '447140f2f5669770e77efdd9a30321c9f97b0470cddefdbe338ecdabb0b46af3'
export const initial = 300000
export interface Stats {
  net: number; end: number; cash: number; available: number; receivable: number; price_net: number
  commission: number; slippage: number; turnover: number; fills: number; minimum_hits: number
  forced_exit: number; risk_trim: number; unfilled: number; vol: number; cagr: number | null
  avg_exposure: number; drawdown: number; drop: number; peak: string; trough: string
  recovered: string | null; underwater_calendar_days: number; tail_5pct: number
}
export interface Period {
  active: number; reference: number; spread: number; months: number; factor: number; initial_factor: number
}
export interface Reset extends Period {
  start: string; through: string; blocked: boolean; Mr_gap: number; L_gap: number; matched_paid: number
  Mr_individual_end: number; L_individual_end: number; matched_spread: number
}
interface Budget {
  monthly: number; upfront: number; edge: number; profit: number; ahead: number; both_count: number
  low: number; high: number; median: number; rest: number | null
}
export interface Month {
  month: string; through: string; complete: boolean; active_end: number; reference_end: number
  spread: number; active: number; reference: number
}
interface Trade {
  day: string; kind: string; code?: string; qty?: number; price?: number; fee?: number; amount?: number
  slippage?: number; cash?: number; minimum_hit?: boolean; purpose?: string; after?: number
}
interface Statement {
  month: string; through: string; complete: boolean; net: number; opening: number; ending: number
  commission: number; slippage: number; dividend: number; receivable: number; invested: number
  gross_ex_dividend: number; rounding: number; cash: number; available: number
  events: Trade[]; issues: { day: string; code: string; kind: string; reason?: string }[]
  positions: Record<string, [number, number]>
}
interface Check {
  day: string; signal: string; mode: 'reduce_only' | 'rebuild'; forecast: number; scale: number
  eligible: string[]; targets: string[]; restricted: string[]
}
interface External {
  coverage_confirmed: boolean; listed_cash: number; listed_minutes: number; listed_time: number | null
  reference_cash: number; reference_time: number | null; cash_profit: number | null
  economic_profit: number | null; economic_edge: number | null; missing_rates: number
}
export interface Scenario {
  stats: Record<Key, Stats>; months: Month[]; rolling: Reset[]; ledgers: Record<Key, Statement[]>
  rates: Record<Key, { commission: number; minimum: number; slip: number; buy_extra: number; sell_extra: number }>
  checks: Record<Key, Check[]>; screen: { status: 'paused'; stops: string[]; promotion_allowed: false }
  overlap: { mean_shared_weight: number; risk_matched: null; largest_exposure_gap: number }
  economics: { whole: Period & { break_even: number }; cases: Budget[]; removed: string[]
    median_break_even: number; rest_break_even: number | null; block: number; seed: number; draws: number }
  external: { actual_net: null; covered_months: number; summary: External; months: (External & { month: string })[] }
  withdrawals: Record<'Mr' | 'L', { full: number; preserved: number }>
}
export interface Report {
  format: string; protocol_sha256: string; manifest: string; initial: number; from: string; through: string
  sessions: number; simulation_only: boolean; status: string; promotion_allowed: boolean; forward_trials_added: number
  actual_net: null; personal_loss_limit: null; receipts: { status: string; matched?: number; unsettled?: number }
  quotes_verified: boolean; taxes_verified: boolean; distributions_settled: boolean
  names: Record<string, string>; costs: Record<Tier, Scenario>; monthly_target: number
}
interface Copy {
  diagnostic: boolean; added_periods: number; original_valid_periods: number; original_verified: boolean
  from: string; through: string; original_baseline: number; original_g_end: number; original_positions: number
  original_g_fills: number; scaled_nonlots: number; personal_initial: number; personal_positions: number
  costs: Record<'standard' | 'double', { price_only: { books: Record<string, { stats: Stats }> }
    with_actions: { books: Record<string, { stats: Stats }> } | null }>
}
export interface Evidence {
  format: string; protocol_sha256: string; diagnostic: Copy; replica: Copy | null
  promotion_allowed: boolean; forward_trials_added: number; actual_net: null
  audit: { as_of: string; start: string; through: string; valid_periods: number; required_periods: number
    sessions_per_period: number; records: number; decisions_sealed: number; missing_weekdays: string[]
    sources_verified: number; promotion_allowed: boolean; eligible_weekday_slots_upper_bound: number }
}
export interface Input { cash: string; minutes: string; rate: string; upfront: string; benchmark: string }
const number = (v: string) => /^(0|[1-9]\d{0,8})(\.\d{1,2})?$/.test(v.trim()) ? Number(v) : NaN
export function calculate(s: Scenario, v: Input) {
  const [cash, minutes, rate, upfront, benchmark] = [v.cash, v.minutes, v.rate, v.upfront, v.benchmark].map(number)
  if (![cash, minutes, upfront, benchmark].every(Number.isFinite) || !Number.isInteger(minutes) ||
    minutes > 44640 || (minutes > 0 && !Number.isFinite(rate)) || (v.rate.trim() && !Number.isFinite(rate))) return null
  const time = minutes ? minutes * rate / 60 : 0
  const delta = cash + time - benchmark
  const value = (p: Period) => {
    const edge = p.spread - delta * p.factor - upfront * p.initial_factor
    const profit = p.active - (cash + time) * p.months - upfront
    return { edge, profit, cashProfit: p.active - cash * p.months - upfront, both: profit > 0 && edge > 0 }
  }
  const results = s.rolling.map(value)
  const rest = s.rolling.filter(w => w.start.endsWith('-01') && !s.economics.removed.includes(w.start))
  const x = results.map(r => r.edge).sort((a,b) => a-b)
  return { delta, time, ...value(s.economics.whole),
    median: (x[Math.floor(x.length / 2)] + x[Math.floor((x.length - 1)/2)]) / 2,
    ahead: results.filter(r => r.edge > 0).length, bothCount: results.filter(r => r.both).length,
    rest: rest.length ? rest.reduce((n,p) => n + value(p).edge, 0) : null }
}

function check(ok: unknown): asserts ok {
  if (!ok) throw new Error('报告格式、金额或研究边界不符。')
}
const close = (a: number,b: number, epsilon = 0.005) => Number.isFinite(a) && Number.isFinite(b) && Math.abs(a-b) < epsilon
const count = (n: number) => Number.isSafeInteger(n) && n >= 0
const day = (d: string) => /^\d{4}-\d\d-\d\d$/.test(d) && new Date(d).toISOString().slice(0,10) === d
const positive = (v: number) => Number.isFinite(v) && v > 0
function external(x: External) {
  check(typeof x.coverage_confirmed === 'boolean' && count(x.listed_minutes) && count(x.missing_rates))
  check([x.listed_cash, x.listed_time, x.reference_cash, x.reference_time].every(n => n === null || (Number.isFinite(n) && n >= 0)))
  check([x.economic_profit, x.economic_edge, x.cash_profit].every(n => n === null || (x.coverage_confirmed && Number.isFinite(n))))
  if (x.missing_rates > 0) check(x.economic_edge === null)
}
function inspect(d: Report, tier: Tier) {
  const s = d.costs[tier]
  const { whole, cases, removed } = s.economics
  const { months, rolling } = s
  const complete = months.filter(m => m.complete)
  check(months.length >= 12 && months.length <= 1200 && rolling.length === complete.length - 11 && rolling.length > 0)
  check(months[months.length-1].through === d.through && s.screen.status === 'paused' && s.screen.promotion_allowed === false)
  check(s.external.actual_net === null && s.external.months.length === months.length && s.overlap.risk_matched === null)
  external(s.external.summary)
  check(s.external.covered_months === s.external.months.filter(m => m.coverage_confirmed).length)
  for (const k of keys) {
    let last = initial, fee = 0, slip = 0, receivable = 0, fills = 0
    const r = s.stats[k]
    check(s.ledgers[k].length === months.length && [r.fills,r.minimum_hits,r.risk_trim,r.forced_exit,r.unfilled].every(count))
    check(r.minimum_hits <= r.fills && r.drawdown >= 0 && r.drawdown <= 1 && close(r.net, r.end-initial))
    check(close(r.price_net,r.net-r.receivable) && Number.isFinite(r.vol) && Number.isFinite(r.avg_exposure))
    s.ledgers[k].forEach((m,i) => {
      const pair = months[i]
      check(m.month === pair.month && m.through === pair.through && m.complete === pair.complete)
      check(close(m.opening,last) && close(m.ending,m.opening+m.net) && close(m.ending,m.cash+m.invested+m.receivable))
      check(close(m.net,m.gross_ex_dividend+m.dividend-m.commission-m.slippage+m.rounding))
      check(m.available >= 0 && m.available <= m.cash && m.receivable >= 0 && m.commission >= 0 && m.slippage >= 0)
      check(close(m.invested,Object.entries(m.positions).reduce((v,[c,[qty,p]]) => {
        check(Object.prototype.hasOwnProperty.call(d.names,c) && count(qty) && positive(p))
        return v+qty*p
      },0)))
      for (const e of m.events) {
        check(day(e.day) && e.day.slice(0,7) === m.month && e.day <= m.through)
        if (e.kind === 'rebalance') continue
        check(e.code && d.names[e.code] && count(e.qty!) && e.qty! > 0)
        if (e.kind === 'buy' || e.kind === 'sell') {
          check(positive(e.price!) && e.fee! >= 0 && e.slippage! >= 0 && e.cash! >= 0)
          check(e.kind === 'sell' || e.qty! % 100 === 0)
          fills++
        } else check(e.kind === 'conversion' ? count(e.after!) : e.kind === 'receivable' && positive(e.amount!))
      }
      last = m.ending
      fee += m.commission
      slip += m.slippage
      receivable += m.dividend
    })
    check(close(last,r.end) && close(receivable,r.receivable) && fills === r.fills)
    check(close(fee,r.commission,0.01) && close(slip,r.slippage,0.01))
    check(s.checks[k].every(c => day(c.signal) && c.signal < c.day && c.scale >= 0 && c.scale <= 1 &&
      c.eligible.length >= 8 && c.targets.every(code => c.eligible.includes(code))))
    const rate = s.rates[k]
    if (tier !== 'custom') {
      const x = tier === 'double' ? 2 : 1
      check(rate.commission === 0.0003*x && rate.minimum === 5*x && rate.buy_extra === 0 && rate.sell_extra === 0)
      check(rate.slip === (tier === 'adverse' && k === 'Mr' ? 0.001 : 0.0005*x))
    }
  }
  months.forEach((m,i) => {
    check(day(m.through) && m.month === m.through.slice(0,7) && (!i || months[i-1].month < m.month))
    check(typeof m.complete === 'boolean' && close(m.spread,m.active-m.reference))
    check(close(m.active_end,s.ledgers.Mr[i].ending) && close(m.reference_end,s.ledgers.L[i].ending))
    check(close(m.active,s.ledgers.Mr[i].net) && close(m.reference,s.ledgers.L[i].net))
    check(s.external.months[i].month === m.month)
    external(s.external.months[i])
  })
  check(whole.months === complete.length && close(whole.active,s.stats.Mr.net) && close(whole.reference,s.stats.L.net))
  check(close(whole.spread,whole.active-whole.reference) && close(whole.initial_factor,s.stats.L.end/initial,1e-9))
  check(close(whole.factor,complete.reduce((a,m) => a + s.stats.L.end/m.reference_end,0),1e-8))
  check(close(whole.break_even,whole.spread/whole.factor))
  rolling.forEach((w,i) => {
    check(w.months === 12 && w.start === complete[i].month && w.through === complete[i+11].through)
    check(positive(w.factor) && close(w.initial_factor,1+w.reference/initial,1e-8) && close(w.spread,w.active-w.reference))
    check([w.Mr_gap,w.L_gap,w.matched_paid].every(n => n >= 0 && n <= 360000) && typeof w.blocked === 'boolean')
  })
  for (const k of ['Mr','L'] as const) {
    const paid = rolling.filter(r => r[k === 'Mr' ? 'Mr_gap' : 'L_gap'] === 0)
    check(s.withdrawals[k].full === paid.length && s.withdrawals[k].preserved === paid.filter(r =>
      r[k === 'Mr' ? 'Mr_individual_end' : 'L_individual_end'] >= initial).length)
  }
  const years = rolling.filter(w => w.start.endsWith('-01')).sort((a,b) => b.spread - a.spread || a.start.localeCompare(b.start))
  check(removed.join() === years.slice(0,2).map(w => w.start).join())
  check(cases.length === 8 && s.economics.draws === 10000 && s.economics.seed === 20261210 && s.economics.block === 4)
  cases.forEach((c,i) => {
    check(c.monthly === [0,100,200,300,500,1000,2000,100][i] && c.upfront === (i === 7 ? 600 : 0))
    const x = calculate(s,{ cash: String(c.monthly), minutes:'0', rate:'', upfront:String(c.upfront), benchmark:'0' })
    check(x && close(c.edge,x.edge) && close(c.profit,x.profit) && close(c.median,x.median))
    check(c.ahead === x.ahead && c.both_count === x.bothCount && Number.isFinite(c.low) && c.low <= c.high && Number.isFinite(c.high))
    check(x.rest === null ? c.rest === null : close(c.rest!,x.rest))
  })
  const stops = []
  if (s.stats.Mr.drawdown > 0.15) stops.push('drawdown_over_15pct')
  if (whole.spread <= 0) stops.push('nonpositive_edge')
  if (cases[0].rest !== null && cases[0].rest <= 0) stops.push('nonpositive_after_two_years')
  check(stops.join() === s.screen.stops.join())
}

export function validate(d: Report) {
  check(d.format === 'qp.costs.v1' && d.protocol_sha256 === protocol && /^[0-9a-f]{64}$/.test(d.manifest))
  check(d.initial === initial && d.monthly_target === 30000 && d.simulation_only === true && d.status === 'paused')
  check(d.actual_net === null && d.personal_loss_limit === null && d.promotion_allowed === false && d.forward_trials_added === 0)
  check(d.quotes_verified === false && d.taxes_verified === false && d.distributions_settled === false)
  check(day(d.from) && day(d.through) && d.from < d.through && count(d.sessions) && d.sessions > 0)
  check(Object.keys(d.names).length >= 8 && Object.entries(d.names).every(([k,v]) => /^\d{6}$/.test(k) && typeof v === 'string'))
  for (const k of tiers) if (k !== 'custom' || d.costs.custom) inspect(d,k)
  return d
}
export async function openReport(file: File) {
  return validate(await archive(file,'costs'))
}
export async function openEvidence(file: File): Promise<Evidence> {
  check(file.size > 0 && file.size <= 32000000)
  const bytes = await file.arrayBuffer()
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))
  check(file.name === 'observer-'+Array.from(digest,x=>x.toString(16).padStart(2,'0')).join('')+'.json')
  const d = JSON.parse(new TextDecoder().decode(bytes)) as Evidence
  check(d.format === 'qp.costs.observer.v1' && d.protocol_sha256 === protocol && d.promotion_allowed === false)
  check(d.forward_trials_added === 0 && d.actual_net === null && d.audit.promotion_allowed === false)
  check(day(d.audit.as_of) && d.audit.required_periods === 12 && d.audit.sessions_per_period === 20 && !d.audit.missing_weekdays.length)
  check(count(d.audit.valid_periods) && (d.replica?.original_valid_periods ?? 0) === d.audit.valid_periods)
  check(d.diagnostic.diagnostic === true && d.diagnostic.original_valid_periods === 0)
  for (const item of [d.diagnostic, d.replica]) {
    if (!item) continue
    check(item.personal_initial === initial && item.personal_positions === 0 && item.original_verified === true && item.added_periods === 0)
    for (const fee of ['standard','double'] as const) {
      const b = item.costs[fee].price_only.books
      check((item === d.diagnostic) === !b.A && count(b.G.stats.fills) && count(b.L.stats.fills))
      for (const key of Object.keys(b)) check(close(b[key].stats.net+initial,b[key].stats.end))
    }
  }
  return d
}
