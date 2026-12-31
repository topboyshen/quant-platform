import { day, stockLeg, type Ledger, type LedgerRow } from './signalLedger'

export const alerts = {
  planned: '未到期', next_session: '下个交易日到期', today: '今日到期',
  awaiting_receipt: '等退出记录', overdue: '已过计划日', blocked: '卖出受阻',
  review: '需核对', unknown: '日期待确认',
} as const

export interface Position {
  event_id: string
  price: number | null; value: number | null; floating: number | null; liquidation_pnl: number | null
  at: string | null; source: 'tencent' | 'eod' | null; run_id: number | null; outcome_uid: string | null
  remaining: number | null; alert: keyof typeof alerts; message: string
}

export interface PointDD {
  peak: number; peak_day: string | null; trough: number; trough_day: string | null
  amount: number; ratio: number
}

export interface Valuation {
  phase: 'preopen' | 'trading' | 'lunch' | 'closed' | 'calendar_unknown'
  mode: 'live' | 'close' | 'unavailable'
  as_of: string; refresh_at: string | null; expires_at: string | null
  basis_day: string | null; issues: string[]
  market_value: number | null; floating: number | null; equity: number | null
  pnl: number | null; liquidation_pnl: number | null
  drawdown: PointDD | null; maximum: PointDD | null
  series: { day: string; equity: number | null }[]
  positions: Position[]
}

const timestamp = (s: string | null) => !!s && day(s.slice(0, 10))
  && /^T([01]\d|2[0-3]):[0-5]\d:[0-5]\d\+08:00$/.test(s.slice(10))
const close = (a: number | null, b: number, tolerance = .0001) =>
  a !== null && Number.isFinite(a) && Math.abs(a - b) < tolerance
function check(ok: boolean) {
  if (!ok) throw new Error('持仓估值或账户回撤未核平')
}

function checkReminder(p: Position, row: LedgerRow, asOf: string) {
  const due = row.expected_exit, today = asOf.slice(0, 10)
  check(Object.prototype.hasOwnProperty.call(alerts, p.alert) && typeof p.message === 'string'
    && (p.remaining === null || (Number.isSafeInteger(p.remaining) && p.remaining >= 0)))
  if (row.source_reason === 'limit_down_no_executable_liquidity') {
    check(p.alert === 'blocked' && p.remaining === 0)
  } else if (p.alert === 'unknown' || p.alert === 'review') {
    check(p.remaining === null)
  } else if (due && day(due) && due > row.entry_date!) {
    if (due < today) check(p.alert === 'overdue' && p.remaining === 0)
    else if (due === today) check(p.alert === (asOf.slice(11, 16) < '15:00' ? 'today' : 'awaiting_receipt') && p.remaining === 0)
    else check(p.remaining !== null && p.remaining > 0 && p.alert === (p.remaining === 1 ? 'next_session' : 'planned'))
  } else check(false)
}

function sessionEnd(s: string) {
  const time = s.slice(11, 16)
  if (time >= '09:30' && time < '11:30') return '11:30'
  if (time >= '13:00' && time < '15:00') return '15:00'
}

// Reconstruct the closing high water mark from the initial account and the
// supplied closes only. An intraday observation is never a historical close.
function checkDrawdowns(v: Valuation, capital: number) {
  let peak = capital, previous = '', gap = false
  let peakDay: string | null = null, worst: PointDD | null = null
  function point(date: string, equity: number): PointDD {
    if (equity > peak) {
      peak = equity
      peakDay = date
    }
    const amount = peak - equity
    return { peak, peak_day: peakDay, trough: equity, trough_day: date, amount, ratio: amount / peak }
  }
  for (const p of v.series) {
    check(day(p.day) && previous < p.day && p.day + 'T15:00:00' <= v.as_of)
    previous = p.day
    if (p.equity === null) {
      gap = true
      continue
    }
    check(Number.isFinite(p.equity) && p.equity >= 0)
    if (v.mode === 'close' && p.day === v.basis_day) check(close(v.equity, p.equity))
    const dd = point(p.day, p.equity)
    if (!worst || dd.ratio > worst.ratio) worst = dd
  }
  function verify(dd: PointDD | null, expected: PointDD | null) {
    check(gap || !expected ? dd === null : !!dd && dd.peak_day === expected.peak_day
      && dd.trough_day === expected.trough_day && close(dd.peak, expected.peak) && close(dd.trough, expected.trough)
      && close(dd.amount, expected.amount) && close(dd.ratio, expected.ratio, 1e-8))
  }
  verify(v.maximum, worst)
  verify(v.drawdown, v.basis_day && v.equity !== null ? point(v.basis_day, v.equity) : null)
}

// Bind all quantities and paid costs to the first, held event. A missing
// position or price cannot silently become a zero-valued share of the total.
export function readValuation(ledger: Ledger): Valuation {
  const { account, rules, valuation: v } = ledger
  if (!v) throw new Error('未提供估值')
  const today = ledger.as_of.slice(0, 10)
  check(v.as_of === ledger.as_of && ['live', 'close', 'unavailable'].includes(v.mode)
    && ['preopen', 'trading', 'lunch', 'closed', 'calendar_unknown'].includes(v.phase)
    && (v.refresh_at === null || timestamp(v.refresh_at))
    && (v.expires_at === null || timestamp(v.expires_at))
    && (v.basis_day === null || (day(v.basis_day) && v.basis_day <= today))
    && Array.isArray(v.issues) && v.issues.every(s => typeof s === 'string')
    && Array.isArray(v.positions) && Array.isArray(v.series))
  if (v.mode === 'live') check(!!v.expires_at)
  if (v.expires_at) {
    const end = sessionEnd(v.as_of)
    check(v.mode !== 'close' && v.phase === 'trading' && !!end && v.basis_day === today && !!v.positions.length
      && v.expires_at > v.as_of && v.expires_at <= today + 'T' + end + ':00+08:00')
  }
  const held = new Map(ledger.rows.filter(r => r.state === 'holding').map(r => [r.event_id, r]))
  let value = 0, sale = account.net, missing = false
  for (const p of v.positions) {
    const row = held.get(p.event_id)
    if (!row?.buy) throw new Error('持仓与账本不一致')
    held.delete(p.event_id)
    checkReminder(p, row, v.as_of)
    if (p.price === null) {
      check(p.value === null && p.floating === null && p.liquidation_pnl === null
        && p.source === null && p.at === null && p.run_id === null && p.outcome_uid === null)
      missing = true
      continue
    }
    const market = row.buy.shares * p.price
    const cost = row.buy.amount + row.buy.fee
    const stock = row.asset === 'stock'
    const trade = stock ? stockLeg(p.price, row.buy.shares, true) : null
    const sell = market * (1 - rules.slippage_rate)
    const after = trade ? trade.amount - trade.fee - cost
      : sell - Math.max(rules.min_commission, sell * rules.commission_rate) - sell * rules.stamp_duty_rate - cost
    check(Number.isFinite(p.price) && p.price > 0 && timestamp(p.at) && p.at! <= v.as_of
      && p.at!.slice(0, 10) >= row.entry_date! && p.at!.slice(0, 10) === v.basis_day
      && close(p.value, market) && close(p.floating, market - cost) && close(p.liquidation_pnl, after))
    if (v.expires_at) {
      check(!stock && p.source === 'tencent' && p.run_id === null && p.outcome_uid === null
        && sessionEnd(p.at!) === sessionEnd(v.as_of) && Date.parse(v.expires_at) <= Date.parse(p.at!) + 120_000)
    } else {
      check(p.source === 'eod' && p.at!.endsWith('T15:00:00+08:00')
        && ((stock && p.run_id === null) || (Number.isSafeInteger(p.run_id) && p.run_id! > 0))
        && (p.outcome_uid === null || (!stock && typeof p.outcome_uid === 'string')))
    }
    value += market
    sale += after
  }
  check(!held.size)
  if (v.mode === 'unavailable') {
    check([v.market_value, v.floating, v.equity, v.pnl, v.liquidation_pnl, v.drawdown].every(x => x === null))
  } else {
    const equity = value + account.cash + account.reserved
    const c = ledger.coverage
    check(v.basis_day !== null && !ledger.counts.unknown && !!c.runs && !c.invalid_sources && !c.incomplete_runs
      && !missing && close(v.market_value, value) && close(v.floating, value - account.open_cost)
      && close(v.equity, equity) && close(v.pnl, equity - rules.capital) && close(v.liquidation_pnl, sale))
  }
  checkDrawdowns(v, rules.capital)
  return v
}
