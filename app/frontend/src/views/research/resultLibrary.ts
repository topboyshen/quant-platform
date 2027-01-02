import { ApiError } from '../../api/client'
import reports from './reportPages.json'

export const base = import.meta.env.BASE_URL + 'api/research-library/'
export const stages = Object.keys(reports.studies)
export const bands = ['recent', 'early'] as const
export type Band = typeof bands[number]
export const periods = { recent: '近期', early: '早期' }
export const models = {
  core: '等额组合', w30: 'ETF 30% / 股票 70%', w70: 'ETF 70% / 股票 30%',
  fund: '只做 ETF 动量', picks: '只做主线强股', hold: '股票持满', peers: '换成配对同行',
  erR: '等权 ETF + 强股', erM: '等权 ETF + 同行', equal: '只做等权 ETF',
  Mr: 'ETF 动量', Er: '20 日等权', R: '主线强股', L: '低换手等权',
  double: '佣金与滑点加倍', adverse: '滑点恶化', delay: '股票早退晚一日', lag_all: '股票买入及早退晚一日',
  pure: '无额外开支', m100: '每月 100 元', m500: '每月 500 元', m1000: '每月 1,000 元',
  m2000: '每月 2,000 元', outside: '账外支付费用',
}
export type Model = keyof typeof models
export interface Snapshot {
  start: string; end: string; net: number; dd: number; drop: number
}
export interface Stage {
  slug: string; title: string; value: string; metric: string; finding: string; action: string; sha256: string
}
export interface Catalog {
  conclusion: string; assumptions: string; mechanics: string
  allocation?: string
  etf?: string
  seats?: string
  drivers?: string
  durability?: string
  version: number; stages: Stage[]; highlights: (Snapshot & { band: Band; cashDrop: number; fundNet: number; windows: number; covered: number })[]; combined: string
}
export interface Scenario extends Snapshot {
  model: Model; n: number; months: number; wealth: number; economic: number; cagr: number
  peak: string; trough: string; recovery: string; account_dd: number; account_drop: number
  etf: number; stocks: number; reserve: number; gross: number; frictions: number
  overhead: number; time_cost: number; etf_gain: number; stock_gain: number
  initial: number; monthly: number; med_month: number; wins: number; mean_invested: number
  due: number; stock_commission: number; stock_stamp: number; stock_transfer: number
  stock_tax: number; stock_slippage: number; etf_comm: number; etf_slip: number; curve: number[]
}
export type Portfolio = Record<Band, {
  dates: string[]; scenarios: Scenario[]; count: number; covered: number; gap: number
}>
const formatter = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
export const money = (x: number) => formatter.format(x).replace('-', '−')
export const gain = (x: number) => (x > 0 ? '+' : '') + money(x)
export const pct = (x: number) => (100 * x).toFixed(2) + '%'

export class ReportCheckError extends Error {}

export function ensure(ok: boolean, field = '报告版本'): asserts ok {
  if (!ok) throw new ReportCheckError(field + '核对失败，请检查发布文件。')
}

export function validDay(value: string) {
  return typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value) && Number.isFinite(Date.parse(value))
    && new Date(value).toISOString().slice(0, 10) === value
}

function validWindows(count: number, covered: number) {
  return Number.isSafeInteger(count) && Number.isSafeInteger(covered)
    && count > 0 && covered >= 0 && covered <= count
}

const close = (a: number, b: number, tolerance = .001) => Math.abs(a - b) < tolerance

function verifyScenario(s: Scenario, dates: string[]) {
  const fees = [s.etf_comm, s.etf_slip, s.stock_commission, s.stock_transfer, s.stock_stamp, s.stock_slippage, s.stock_tax]
  ensure([...fees, s.frictions, s.overhead, s.time_cost, s.etf, s.stocks, s.reserve, s.initial, s.monthly, s.due]
    .every(x => Number.isFinite(x) && x >= 0) && s.etf + s.stocks + s.reserve === 300000, '期初资金或费用')
  ensure([s.net, s.gross, s.wealth, s.economic, s.etf_gain, s.stock_gain, s.cagr, s.med_month, s.mean_invested]
    .every(Number.isFinite) && s.mean_invested >= 0 && s.mean_invested <= 1, '组合数值')
  ensure(Number.isSafeInteger(s.months) && Number.isSafeInteger(s.wins) && s.wins >= 0 && s.wins <= s.months
    && close(s.time_cost, s.months * s.monthly / 2) && close(s.overhead, s.initial + s.time_cost), '月度开支')
  ensure(close(s.frictions, fees.reduce((a, b) => a + b, 0))
    && close(s.gross - s.frictions, s.etf_gain + s.stock_gain, .01)
    && close(s.etf_gain + s.stock_gain - s.overhead - s.time_cost, s.net), '费用分项或交易盈亏')
  ensure(s.n === dates.length && s.n === s.curve.length && s.curve.every(x => Number.isFinite(x) && x > 0)
    && s.start === dates[0] && s.end === dates[s.n - 1], '交易日或净值曲线')
  ensure(close(s.economic, s.wealth - s.time_cost) && close(s.economic - 300000, s.net)
    && close(s.economic, s.curve[s.n - 1]), '期末余额')
  const { dd: loss, drop } = drawdown(s.curve, dates)
  ensure([s.dd, s.drop, s.account_dd, s.account_drop].every(x => Number.isFinite(x) && x >= 0)
    && s.account_dd <= 1 && close(s.dd, loss, 1e-9) && close(s.drop, drop), '最大回撤')
}

// The account starts with 300,000 before any first-day expenses. The drop in
// yuan is measured over the same peak and trough as the worst percentage.
export function drawdown(curve: number[], dates: string[]) {
  let peak = 300000, high = -1, from = -1, to = -1, dd = 0, drop = 0
  curve.forEach((value, i) => {
    if (value > peak) {
      peak = value
      high = i
    }
    if (1 - value / peak > dd) {
      dd = 1 - value / peak
      drop = peak - value
      from = high
      to = i
    }
  })
  const recovered = to < 0 ? -1 : curve.findIndex((v, i) => i > to && v >= (curve[from] ?? 300000))
  return { dd, drop, peak: dates[from] ?? '期初', trough: dates[to] ?? '', recovery: dates[recovered] ?? '' }
}

async function read(name: string, signal: AbortSignal, max: number) {
  const res = await fetch(base + name, { credentials: 'same-origin', cache: 'no-store', signal, redirect: 'error' })
  if (!res.ok) throw new ApiError(res.status, '无法读取站点报告')
  ensure(Number(res.headers.get('Content-Length')) <= max)
  const data = await res.arrayBuffer()
  ensure(data.byteLength > 0 && data.byteLength <= max)
  return data
}

export async function catalog(signal: AbortSignal): Promise<Catalog> {
  const data: Catalog = JSON.parse(new TextDecoder().decode(await read('catalog.json', signal, 64000)))
  const hash = /^[0-9a-f]{64}$/
  ensure([data.conclusion, data.assumptions, data.mechanics].every(t => typeof t === 'string' && t.trim().length))
  ensure(data.version === 1 && hash.test(data.combined) && data.stages.length === stages.length
    && stages.every((s, i) => data.stages[i].slug === s && !!data.stages[i].action && hash.test(data.stages[i].sha256))
    && data.highlights.length === 2 && bands.every((b, i) => {
      const h = data.highlights[i]
      return h.band === b && validDay(h.start) && validDay(h.end) && h.start <= h.end
        && validWindows(h.windows, h.covered) && [h.net, h.dd, h.drop, h.cashDrop, h.fundNet].every(Number.isFinite)
    }))
  return data
}

export async function study(stage: Stage, signal: AbortSignal) {
  ensure(stages.includes(stage.slug))
  const bytes = await read(stage.slug + '.json.gz', signal, 32000000)
  // The existing study reader checks the file name against the actual SHA-256 before decoding.
  return new File([bytes], stage.slug + '-' + stage.sha256 + '.json.gz')
}

export async function checkedPlan(name: 'combined' | 'allocation' | 'etf' | 'seats' | 'drivers' | 'durability', digest: string, signal: AbortSignal) {
  ensure((name === 'combined' || name === 'allocation' || name === 'etf' || name === 'seats' || name === 'drivers' || name === 'durability')
    && typeof digest === 'string' && /^[0-9a-f]{64}$/.test(digest), '组合摘要')
  const bytes = await read(name + '.json', signal, 4000000)
  const sha = await crypto.subtle.digest('SHA-256', bytes)
  ensure(Array.from(new Uint8Array(sha), n => n.toString(16).padStart(2, '0')).join('') === digest)
  return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes)) as unknown
}

export async function portfolio(data: Catalog, signal: AbortSignal): Promise<Portfolio> {
  const plan = await checkedPlan('combined', data.combined, signal) as Portfolio
  for (const h of data.highlights) {
    const { dates, scenarios, count, covered, gap } = plan[h.band]
    ensure(validWindows(count, covered) && Number.isFinite(gap) && gap >= 0 && gap <= 360000, '年度提款缺口')
    ensure(dates.length > 0 && dates.every((d, i) => validDay(d) && (!i || dates[i - 1] < d))
      && dates[0] === h.start && dates[dates.length - 1] === h.end, '交易日期')
    ensure(scenarios.length === Object.keys(models).length
      && Object.keys(models).every(key => scenarios.some(s => s.model === key)))
    for (const s of scenarios) {
      verifyScenario(s, dates)
      if (s.model === 'core') ensure(s.net === h.net && s.dd === h.dd && s.drop === h.drop
        && s.account_drop === h.cashDrop && count === h.windows && covered === h.covered)
      if (s.model === 'fund') ensure(s.net === h.fundNet)
    }
  }
  return plan
}
