import { ApiError } from '../../api/client'

export const base = import.meta.env.BASE_URL + 'api/research-library/'
export const stages = [
  'trend', 'industry', 'leaders', 'persistence', 'rotation', 'restart', 'precursor',
  'relay', 'horizon', 'capture', 'rebound', 'patience', 'competition',
]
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

function ensure(ok: boolean) {
  if (!ok) throw new Error('报告校验未通过，请核对发布版本。')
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
      return h.band === b && [h.net, h.dd, h.drop, h.cashDrop, h.fundNet, h.windows, h.covered].every(Number.isFinite)
    }))
  return data
}

export async function study(stage: Stage, signal: AbortSignal) {
  ensure(stages.includes(stage.slug))
  const bytes = await read(stage.slug + '.json.gz', signal, 32000000)
  // The existing study reader checks the file name against the actual SHA-256 before decoding.
  return new File([bytes], stage.slug + '-' + stage.sha256 + '.json.gz')
}

export async function portfolio(data: Catalog, signal: AbortSignal): Promise<Portfolio> {
  const bytes = await read('combined.json', signal, 4000000)
  const sha = await crypto.subtle.digest('SHA-256', bytes)
  ensure(Array.from(new Uint8Array(sha), n => n.toString(16).padStart(2, '0')).join('') === data.combined)
  const plan: Portfolio = JSON.parse(new TextDecoder().decode(bytes))
  for (const h of data.highlights) {
    const { dates, scenarios, count, covered, gap } = plan[h.band]
    ensure(count > 0 && covered >= 0 && covered <= count && Number.isFinite(gap))
    ensure(scenarios.length === Object.keys(models).length
      && Object.keys(models).every(key => scenarios.some(s => s.model === key)))
    for (const s of scenarios) {
      ensure(s.n === dates.length && s.n === s.curve.length && s.curve.every(Number.isFinite)
        && s.start === dates[0] && s.end === dates[s.n - 1] && s.dd >= 0 && s.dd <= 1
        && s.etf + s.stocks + s.reserve === 300000 && Math.abs(s.economic - 300000 - s.net) < .001
        && Math.abs(s.gross - s.frictions - s.overhead - s.time_cost - s.net) < .01
        && Math.abs(s.economic - s.curve[s.n - 1]) < .001)
      if (s.model === 'core') ensure(s.net === h.net && s.dd === h.dd && s.drop === h.drop
        && s.account_drop === h.cashDrop && count === h.windows && covered === h.covered)
      if (s.model === 'fund') ensure(s.net === h.fundNet)
    }
  }
  return plan
}
