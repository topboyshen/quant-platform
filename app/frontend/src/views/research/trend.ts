import { archive } from './researchArchive'
import type { Period, Stats } from './costs'

export const protocol = '135b1267a23aae53a39f2d73973b9ff0435c332c0754387207feda449ce2d1f9'
export const titles = { standard: '标准费用', double: '双倍费用', adverse: 'T 多 5 基点', late: 'T 延迟一天', partial: 'T 部分成交' }
export const books = ['M', 'T', 'K', 'L'] as const
export const labels = { M: '原动量', T: '趋势动量', K: '固定半预算', L: '低换手等权' }
export type Book = typeof books[number]
export type Tier = keyof typeof titles
export const tiers = Object.keys(titles) as Tier[]
export const statuses = { stop: '本版择时未通过盈利验证', pause: '暂停进一步验证', insufficient: '证据不足' }
export const colors = { M: '#305393', T: '#007767', K: '#b96c1c', L: '#855496' }
export interface Signal {
  day: string; raw: number | null; confirmed: number | null; change: boolean; benchmark: number | null
  ma60: number | null; direction: boolean | null; up: number; eligible: number; coverage: number; universe: number
  reasons: string[]; ranked: string[]; seal: string; previous: string | null; leader: string | null
}
interface Mark {
  nav: number; exposure: number; drawdown: number; cash: number; receivable: number; level: number; base: number
  target: number | null; unfilled_value: number; unpriced: number; buys: number; sells: number; decision: string | null
}
export type Day = { day: string } & Record<Book, Mark>
export interface Episode {
  start: string; through: string; opening: number; initial: boolean; closed: boolean; days: number; flat: number
  weak: string; confirm: string; sold: string | null; repair: string | null; full_confirm: string | null
  restore_open: string | null; bought: string | null; exit_lag: number | null; entry_lag: number | null
  net: number; positive: number; negative: number; missed_up: number; giveback: number; unfilled_value: number
  partial_restore: boolean; unpriced: number; commission_delta: number; slippage_delta: number; rounding_delta: number
  parallel_M: number; T: number
}
type Balance = Stats & {flat: number; shortfalls: number; max_single: number; max_class: number}
interface Scenario {
  block: number; monthly: number; upfront: number; edge: number; profit: number; low: number | null; high: number | null
  without_top_two: number | null; wins: number
}
interface Reset extends Period {
  start: string; through: string; T_gap: number; T_end: number; M_end: number; K_end: number; L_end: number
  T_drawdown: number; T_shortfalls: number; matched_paid: number; matched_spread: number
}
interface Case {
  stats: Record<Book | 'B', Balance>; daily: Day[]; episodes: Episode[]; closed: number; losing: number
  economics: Period & { cases: Scenario[]; periods: number; dropped_tail: number; best: string[]; median_window: number | null }
  comparisons: Record<'M'|'K'|'L',Period & {break_even: number}>
  withdrawals: Record<Book,{full: number; preserved: number}>; windows: Reset[]; receipt: string
  attribution: { less_risk: number; timing: number; residual: number; commission: number; slippage: number; rounding: number
    missing: number; net: number; rebounds: {day: string; basket_return: number}[] }
  external: { covered_months: number; summary: { economic_edge: number | null } }
}
export interface Report {
  format: string; initial: number; sessions: number; from: string; through: string; protocol_sha256: string; manifest: string
  promotion_allowed: false; simulation_only: true; forward_trials_added: 0; actual_net: null; personal_loss_limit: null
  monthly_target: number; quotes_verified: false; taxes_verified: false; receipt_verified: false
  scope: { point_in_time: false; snapshot: string; index_identity: string; included: Record<string,string> }
  signals: Signal[]; cases: Record<Tier,Case>; verdict: {status: keyof typeof statuses; independent_review: false}
  feasibility: { cases: { sessions: number; annual: number; detection: number }[] }
}

function check(ok: boolean) {
  if (!ok) throw new Error('研究文件不完整或账目与协议不符。')
}
const date = (v: string) => /^\d{4}-\d{2}-\d{2}$/.test(v) && new Date(v).toISOString().slice(0,10) === v
const sha = (v: string) => /^[a-f0-9]{64}$/.test(v)
const near = (x: number, y: number) => Number.isFinite(x) && Number.isFinite(y) && Math.abs(x - y) < 0.002
const ratio = (x: number) => Number.isFinite(x) && x >= 0 && x <= 1.000001
const level = (x: number | null) => x === 0 || x === 0.5 || x === 1
const count = (x: number) => Number.isInteger(x) && x >= 0
export function validate(r: Report) {
  check(r.format === 'qp.trend.v1' && r.protocol_sha256 === protocol && sha(r.manifest) && r.initial === 300000 &&
    r.simulation_only === true && r.promotion_allowed === false && r.verdict.independent_review === false &&
    r.forward_trials_added === 0 && r.actual_net === null && r.personal_loss_limit === null && r.monthly_target === 30000 &&
    r.scope.point_in_time === false && r.scope.index_identity === 'code_proxy' && date(r.scope.snapshot) &&
    r.quotes_verified === false && r.receipt_verified === false && r.taxes_verified === false)
  const n = Object.keys(r.scope.included).length
  check(n >= 8 && r.sessions > 0 && r.signals.length >= r.sessions + 2 && date(r.from) && date(r.through))
  let last: Signal | undefined
  let confirmed: number | null = null
  for (const s of r.signals) {
    check(date(s.day) && (!last || s.day > last.day) && sha(s.seal) && s.previous === (last?.seal ?? null))
    check(s.universe === n && count(s.eligible) && count(s.up) && s.up <= s.eligible && s.eligible <= s.coverage &&
      s.coverage <= n && s.ranked.length === s.eligible && new Set(s.ranked).size === s.eligible &&
      s.ranked.every(c => /^\d{6}$/.test(c) && Object.prototype.hasOwnProperty.call(r.scope.included,c)))
    if (s.raw !== null) {
      check(!s.reasons.length && s.eligible >= 8 && s.ma60 !== null && s.benchmark !== null &&
        s.ma60 > 0 && s.benchmark > 0 && s.direction === (s.benchmark > s.ma60) &&
        s.raw === (Number(s.direction) + Number(2*s.up > s.eligible))/2)
      if (s.raw === last?.raw) confirmed = s.raw
    } else check(s.reasons.length > 0)
    check(s.confirmed === confirmed && s.change === (confirmed !== (last?.confirmed ?? null)))
    last = s
  }
  const observations = r.signals.slice(-r.sessions - 1)
  for (const tier of tiers) {
    const c = r.cases[tier], e = c.economics, a = c.attribution
    check(c.daily.length === r.sessions && c.daily[0].day === r.from && c.daily[c.daily.length-1].day === r.through && sha(c.receipt))
    for (const [i,d] of c.daily.entries()) {
      check(d.day === observations[i+1].day)
      for (const k of books) {
        const m = d[k]
        check(Number.isFinite(m.nav) && m.nav > 0 && m.cash >= 0 && m.receivable >= 0 && ratio(m.exposure) &&
          near(m.nav*(1-m.exposure),m.cash+m.receivable) && level(m.level) && ratio(m.drawdown) && ratio(m.base) &&
          (m.target === null || ratio(m.target)) && m.unfilled_value >= 0 && count(m.unpriced) &&
          (m.decision === null || (m.decision < d.day && m.decision === observations[i-Number(k==='T' && tier==='late')]?.day)))
      }
      if (tier !== 'late' && observations[i].raw !== null) check(d.T.level === observations[i].confirmed)
      if (observations[i].raw === null) check(books.every(k => !d[k].decision))
    }
    for (const k of books) {
      const s = c.stats[k]
      check(near(s.end, r.initial+s.net) && near(s.end, c.daily[c.daily.length-1][k].nav) && ratio(s.avg_exposure) &&
        ratio(s.drawdown) && near(s.drawdown,c.daily.reduce((v,d) => Math.max(v,d[k].drawdown),0)))
      check(c.withdrawals[k].preserved <= c.withdrawals[k].full && c.withdrawals[k].full <= c.windows.length)
    }
    check(near(e.spread,c.stats.T.end-c.stats.M.end) && near(e.spread,a.net) &&
      near(a.net,a.less_risk+a.timing+a.residual-a.commission-a.slippage+a.rounding))
    check(c.daily.every(d=>d.K.level===0.5 && d.M.level===1 && d.T.base >= 0 &&
      (tier==='late' || (d.M.base===d.K.base && d.T.base===d.M.base))))
    check(c.closed === c.episodes.filter(x=>x.closed).length && c.losing === c.episodes.filter(x=>x.closed && x.net<=0).length)
    c.episodes.forEach((x,i) => check(date(x.start) && date(x.through) && x.start <= x.through &&
      (!i || x.start > c.episodes[i-1].through) && near(x.net,x.T-x.parallel_M) &&
      near(x.net,x.positive-x.negative-x.commission_delta-x.slippage_delta+x.rounding_delta)))
    check(e.cases.length === 24 && e.cases.every((v,i) => {
      const monthly = [0,100,200,300,500,1000,2000,100][i%8]
      return v.monthly === monthly && v.upfront === (i%8===7 ? 600 : 0) && v.block === [4,2,6][Math.floor(i/8)] &&
        near(v.edge,e.spread-v.monthly*e.factor-v.upfront*e.initial_factor) &&
        near(v.profit,e.active-v.monthly*e.months-v.upfront) && count(v.wins) &&
        v.wins === c.windows.filter(w=>w.spread-v.monthly*w.factor-v.upfront*w.initial_factor>0).length &&
        (v.low === null ? v.high === null : v.high !== null && v.low <= v.high)
    }))
    check(c.windows.every(w=>near(w.spread,w.T_end-w.M_end) && w.T_gap >= 0))
    for (const k of ['M','K','L'] as const) check(near(c.comparisons[k].spread,c.stats.T.end-c.stats[k].end))
  }
  const risk = tiers.slice(0,3).some(k=>r.cases[k].stats.T.drawdown > Math.min(.15,r.cases[k].stats.M.drawdown))
  check(r.verdict.status === (r.cases.standard.economics.spread <= 0 ? 'stop' : risk ? 'pause' : 'insufficient'))
  return r
}
export const openTrend = async (file: File) => validate(await archive(file,'trend'))
