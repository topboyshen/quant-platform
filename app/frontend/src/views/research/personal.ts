// Local statement schema. Nothing from the input is sent to an API or persisted.
export type Basis = 'raw' | 'legacy'
export type Strategy = 'c13' | 'ew20' | 'ew60'
export type Mode = 'draw' | 'hold'
export const strategies: Strategy[] = ['c13', 'ew20', 'ew60']
export const labels = { c13: 'C13 动量', ew20: '20 日等权', ew60: '60 日等权' }
export const issueNames: Record<string, string> = {
  dividend_pending: '分红未确认到账', conversion_estimated: '折算份额为估计值',
  stale_close: '缺价，沿用前收', below_lot: '不足一手或费用过高', cash_limited: '可买资金不足',
  rebalance_unfilled: '调仓未成交', withdraw_unfilled: '筹款未成交',
}
export const reasons: Record<string, string> = {
  missing: '缺报价', conversion: '折算日冻结', one_price: '全天单一价格', halted: '无成交量', fee_exceeds_value: '费用过高',
}
export const kinds = {
  rebalance: '调仓信号', deposit: '入金', withdrawal: '提款', buy: '买入', sell: '卖出',
  conversion: '估算折算', receivable: '应收分红',
}

export interface Entry {
  day: string
  kind: keyof typeof kinds
  code?: string
  qty?: number
  price?: number
  purpose?: string
  slippage?: number
  fee?: number
  cash?: number
  amount?: number
  signal?: string
  targets?: string[]
  after?: number
}
export interface Statement {
  month: string
  through: string
  complete: boolean
  opening: number
  ending: number
  net: number
  gross_ex_dividend: number
  deposit: number
  paid: number
  gap: number
  cash: number
  available: number
  invested: number
  receivable: number
  dividend: number
  commission: number
  slippage: number
  rounding: number
  drawdown: number
  drawdown_amount: number
  drawdown_from: string
  drawdown_to: string
  asset_drawdown: number
  asset_drop: number
  asset_from: string
  asset_to: string
  unit: number
  paired_net: number
  paired_ending: number
  paired_paid: number
  paired_drawdown: number
  paired_commission: number
  paired_slippage: number
  issues: { day: string; code: string; kind: string; reason?: string }[]
}
export interface Detailed extends Statement {
  events: Entry[]
  positions: Record<string, [number, number]>
  attribution: Record<string, number>
}
export interface Books { c13: Detailed[]; ew20: Statement[]; ew60: Statement[] }
export interface Report {
  format: 'qp.personal.v1'
  broker: 'unverified'
  simulation_only: true
  promotion_allowed: false
  manifest: string
  from: string
  through: string
  sessions: string[]
  initial: number
  monthly_target: number
  names: Record<string, string>
  starts: string[]
  cases: Record<string, Books>
}

export function book(d: Report, start: string, basis: Basis, cost: number, mode: Mode) {
  return d.cases[[start, basis, cost, mode].join('/')]
}

export function total(rows: Statement[], key: keyof Statement) {
  return rows.reduce((n, r) => n + Number(r[key]), 0)
}

export function balance(rows: Statement[], initial: number) {
  const end = rows[rows.length - 1].ending
  const gap = total(rows, 'gap')
  const deposit = total(rows, 'deposit')
  return { paid: total(rows, 'paid'), gap, deposit, end, net: total(rows, 'net'),
    first: rows.find(r => r.gap > 0)?.month,
    combined: Math.max(0, gap + initial + deposit - end) }
}

function median(values: number[]) {
  values.sort((a, b) => a - b)
  const mid = Math.floor(values.length / 2)
  return (values[mid] + values[Math.floor((values.length - 1) / 2)]) / 2
}

export function rolling(d: Report, basis: Basis, cost: number) {
  const windows = d.starts.map(start => {
    const rows = book(d, start, basis, cost, 'draw').c13
    const missing = rows.some(r => r.issues.some(i => i.kind === 'rebalance_unfilled' && i.reason === 'missing'))
    return { start, missing, ...balance(rows, d.initial) }
  }).sort((a, b) => a.combined - b.combined)
  return {
    paid: windows.filter(w => w.gap < 0.00005).length,
    kept: windows.filter(w => w.gap < 0.00005 && w.combined < 0.00005).length,
    medianGap: median(windows.map(w => w.gap)),
    combined: median(windows.map(w => w.combined)),
    middle: windows[Math.floor(windows.length / 2)].start,
    missing: windows.filter(w => w.missing).map(w => w.start).sort(),
  }
}

export function overhead(fixed: string, time: string): number | null {
  if (![fixed, time].every(s => /^\d{1,9}(?:\.\d{1,2})?$/.test(s))) return null
  return Number(fixed) + Number(time)
}

function check(condition: unknown): asserts condition {
  if (!condition) throw new Error('月结文件格式、校验值或账目不一致，请重新生成。')
}
const close = (a: number, b: number) => Math.abs(a - b) < 0.0003
const amount = (n: number) => Number.isFinite(n) && n >= 0
const day = (s: string) => /^\d{4}-\d\d-\d\d$/.test(s) &&
  Number.isFinite(Date.parse(s)) && new Date(s).toISOString().slice(0, 10) === s

function inspectEntries(r: Detailed, names: Report['names'], valid: (date: string) => boolean) {
  let held = 0, gross = 0
  for (const [code, [qty, price]] of Object.entries(r.positions)) {
    check(names[code] && Number.isSafeInteger(qty) && qty > 0 && amount(price) && price > 0)
    held += qty * price
  }
  for (const [code, value] of Object.entries(r.attribution)) {
    check(names[code] && Number.isFinite(value))
    gross += value
  }
  check(close(held, r.invested) && close(gross - r.commission - r.slippage + r.rounding, r.net))
  check(Array.isArray(r.events))
  let date = '', paid = 0, deposits = 0, dividends = 0
  for (const e of r.events) {
    check(valid(e.day) && date <= e.day && Object.prototype.hasOwnProperty.call(kinds, e.kind))
    date = e.day
    if (e.kind === 'rebalance') {
      check(e.signal && day(e.signal) && e.signal < e.day && e.targets?.length && e.targets.every(c => names[c]))
    } else if (e.kind === 'deposit' || e.kind === 'withdrawal') {
      check(amount(e.amount!) && amount(e.cash!))
      if (e.kind === 'deposit') deposits += e.amount!
      else paid += e.amount!
    } else {
      check(e.code && names[e.code] && Number.isSafeInteger(e.qty) && e.qty! > 0)
      if (e.kind === 'receivable') {
        check(amount(e.amount!))
        dividends += e.amount!
      } else if (e.kind === 'conversion') {
        check(Number.isSafeInteger(e.after) && e.after! > 0)
      } else {
        check([e.price, e.fee, e.slippage, e.cash].every(n => n !== undefined && amount(n)))
      }
    }
  }
  check(close(paid, r.paid) && close(deposits, r.deposit) && close(dividends, r.dividend))
}

function inspectMonth(r: Statement, prev: Statement | undefined, target: number, d: Report) {
  check([r.opening, r.ending, r.cash, r.invested, r.available, r.paid, r.deposit, r.commission,
    r.slippage, r.gap, r.dividend, r.receivable, r.drawdown_amount, r.asset_drop, r.unit,
    r.paired_paid, r.paired_ending, r.paired_commission, r.paired_slippage].every(amount))
  check([r.drawdown, r.asset_drawdown, r.paired_drawdown].every(x => amount(x) && x <= 1))
  check([r.net, r.paired_net, r.rounding].every(Number.isFinite))
  check(typeof r.complete === 'boolean' && close(r.opening, prev?.ending ?? d.initial))
  check(close(r.ending, r.opening + r.net + r.deposit - r.paid))
  check(close(r.gross_ex_dividend + r.dividend - r.commission - r.slippage + r.rounding, r.net))
  check(close(r.paired_ending, (prev?.paired_ending ?? d.initial) + r.paired_net + r.deposit - r.paired_paid))
  check(close(r.paid + r.gap, r.complete ? target : 0) && r.paired_paid <= (r.complete ? target : 0))
  check(close(r.cash + r.invested + r.receivable, r.ending) && r.available <= r.cash)
  check(close(r.receivable, (prev?.receivable ?? 0) + r.dividend))
}

export function validateReport(d: Report) {
  check(d.format === 'qp.personal.v1' && d.initial === 300000 && d.monthly_target === 30000)
  check(d.simulation_only === true && d.promotion_allowed === false && d.broker === 'unverified')
  check(/^[0-9a-f]{64}$/.test(d.manifest) && Array.isArray(d.sessions) && d.sessions.length > 0)
  check(Object.entries(d.names).every(([c, n]) => /^\d{6}$/.test(c) && typeof n === 'string'))
  const sessions = new Set(d.sessions)
  const months = new Map<string, string>()
  d.sessions.forEach((s, i) => {
    check(day(s) && (!i || s > d.sessions[i - 1]))
    months.set(s.slice(0, 7), s)
  })
  check(d.from === d.sessions[0] && d.through === d.sessions[d.sessions.length - 1])
  const all = [...months.keys()]
  const full = book(d, 'full', 'raw', 1, 'hold').c13
  const complete = full.filter(r => r.complete).map(r => r.month)
  check(complete.length >= 12 && Array.isArray(d.starts) && d.starts.length === complete.length - 11)
  check(d.starts.every((s, i) => s === complete[i]))
  check(Object.keys(d.cases).length === (d.starts.length + 1) * 8)
  for (const start of ['full', ...d.starts]) {
    const offset = all.indexOf(start)
    const expected = start === 'full' ? all : all.slice(offset, offset + 12)
    for (const basis of ['legacy', 'raw'] as const) for (const cost of [1,2]) for (const mode of ['hold','draw'] as const) {
      const books = book(d, start, basis, cost, mode)
      for (const strategy of strategies) {
        const rows = books[strategy]
        check(Array.isArray(rows) && rows.length === expected.length)
        rows.forEach((r, i) => {
          check(r.month === expected[i] && r.through === months.get(r.month))
          check(r.complete === full[start === 'full' ? i : offset + i].complete && (start === 'full' || r.complete))
          check(r.paired_paid === books.c13[i].paired_paid && r.deposit === books.c13[i].deposit)
          inspectMonth(r, rows[i - 1], mode === 'hold' ? 0 : d.monthly_target, d)
          const valid = (date: string) => sessions.has(date) && date.slice(0, 7) === r.month
          check(Array.isArray(r.issues) && r.issues.every(x => valid(x.day) && d.names[x.code] &&
            Object.prototype.hasOwnProperty.call(issueNames, x.kind) && (!x.reason || Object.prototype.hasOwnProperty.call(reasons, x.reason))))
          if (strategy === 'c13') inspectEntries(books.c13[i], d.names, valid)
        })
      }
    }
  }
  return d
}

export async function openStatement(file: File) {
  check(file.size > 0 && file.size <= 32000000)
  const input = await file.arrayBuffer()
  const sha = await crypto.subtle.digest('SHA-256', input)
  const hex = Array.from(new Uint8Array(sha), x => x.toString(16).padStart(2, '0')).join('')
  check(file.name === 'personal-' + hex + '.json.gz')
  const reader = new Blob([input]).stream().pipeThrough(new DecompressionStream('gzip')).getReader()
  const parts: Uint8Array[] = []
  let length = 0
  try {
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      length += value.byteLength
      check(length <= 96000000)
      parts.push(value)
    }
  } finally {
    await reader.cancel()
  }
  const raw = await new Blob(parts).text()
  return validateReport(JSON.parse(raw))
}
