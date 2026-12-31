import type { Valuation } from './ledgerValuation'

export interface Leg {
  price: number; fill: number; shares: number; amount: number; fee: number; slippage: number
  commission?: number; transfer?: number; stamp?: number
}
export interface LedgerRow {
  asset?: 'stock' | 'etf'; sector?: string; rank?: number; budget?: number; planned?: number
  event_id: string; code: string; name: string; kind: string; source: string; first: string; trade_date: string
  run_id: number; decision_id: number; decision_uid: string; attempt_id: string; outcome_uid: string | null; revision: number | null; horizon: number | null
  state: 'repeat' | 'pending' | 'unknown' | 'holding' | 'settled' | 'unfilled'
  reason: string; source_reason: string | null; reference_basis?: 'qfq' | 'raw' | 'unknown' | 'stock_raw'
  entry_date: string | null; expected_exit: string | null; exit_date: string | null
  cash_before: number | null; cash_after_buy: number | null; cash_after_exit: number | null; reserved: number
  buy: Leg | null; sell: Leg | null
  gross: number | null; fees: number | null; slippage: number | null; net: number | null
  benchmark: { code: string; buy: Leg; sell: Leg; net: number } | null; excess: number | null
}
export interface Ledger {
  as_of: string
  valuation?: Valuation | null
  stock_feed?: { state: 'ready' | 'waiting' | 'blocked' | 'unavailable'; day: string | null; message: string }
  coverage: { first_day: string | null; last_day: string | null; runs: number; incomplete_runs: number; invalid_sources: number }
  rules: {
    capital: number; notional: number; lot_size: number; horizon: number; commission_rate: number
    min_commission: number; stamp_duty_rate: number; slippage_rate: number; benchmark_code: string
    etf_limit?: number; reserve_from?: string; etf_max_positions?: number
    stock?: { notional: number; limit: number; slippage_rate: number; transfer_rate: number; stamp_duty_rate: number }
  }
  counts: Record<'new' | LedgerRow['state'], number>
  account: {
    cash: number; open_cost: number; reserved: number; gross: number; fees: number; slippage: number; net: number
    benchmark_net: number | null; excess: number | null; matched: number; complete: boolean
    stock_used?: number; etf_used?: number; etf_available?: number; stock_available?: number; etf_slots_used?: number
  }
  rows: LedgerRow[]
}

export const states = {
  new: '新增', repeat: '重复', pending: '待开盘', unfilled: '未成交', holding: '持有中', settled: '已结算', unknown: '待核对',
} as const

export const unit = (row: LedgerRow) => row.asset === 'stock' ? '股' : '份'

export const legacyEtfBudget = 100000
export const currentEtfBudget = { reserve_from: '2026-12-31', notional: 70000 } as const

// A repeated alert, its realized trade and its benchmark all belong to
// the first closing decision. A later fill or settlement never resizes it.
export const etfBudget = (rules: Pick<Ledger['rules'], 'reserve_from' | 'notional'>, first: string) =>
  rules.reserve_from && first < rules.reserve_from ? legacyEtfBudget : rules.notional

export const day = (s: string) => /^\d{4}-\d{2}-\d{2}$/.test(s) && Number.isFinite(Date.parse(s))
  && new Date(s).toISOString().slice(0, 10) === s

const rowStates: string[] = Object.keys(states).filter(k => k !== 'new')
function check(ok: boolean) {
  if (!ok) throw new Error('信号账本金额或记录不一致')
}

const part = (s: string) => encodeURIComponent(s).replace(/[!'()*]/g, c => '%' + c.charCodeAt(0).toString(16).toUpperCase())
const close = (a: number | null, b: number) => a !== null && Number.isFinite(a) && Math.abs(a - b) < 0.0001
// Stage 3 rounds each charge separately, in fen, on the unadjusted notional.
// This is also the hypothetical stock sale used when marking the portfolio.
export function stockLeg(price: number, shares: number, sale: boolean) {
  const cents = Math.round(price * 100) * shares
  check(Number.isSafeInteger(cents * 100 + 50000) && cents > 0 && price === Math.round(price * 100) / 100)
  const charge = (rate: number) => Math.floor((cents * rate + 50000) / 100000)
  const commission = Math.max(500, charge(30)), transfer = charge(1), stamp = sale ? charge(50) : 0
  const slippage = charge(100)
  const amount = (cents + (sale ? -slippage : slippage)) / 100
  return {
    amount, fill: amount / shares, fee: (commission + transfer + stamp) / 100,
    commission: commission / 100, transfer: transfer / 100, stamp: stamp / 100, slippage: slippage / 100,
  }
}

function checkLeg(leg: Leg, direction: number, rules: Ledger['rules'], row: LedgerRow) {
  check([leg.price, leg.fill, leg.amount, leg.fee, leg.slippage].every(n => Number.isFinite(n) && n >= 0)
    && leg.price > 0 && leg.fill > 0 && Number.isSafeInteger(leg.shares) && leg.shares > 0
    && leg.shares % rules.lot_size === 0)
  if (row.asset === 'stock') {
    const expected = stockLeg(leg.price, leg.shares, direction < 0)
    for (const key of Object.keys(expected) as (keyof typeof expected)[]) {
      if (key === 'fill') check(Math.abs(leg.fill - expected.fill) < 1e-9)
      else check(leg[key] === expected[key])
    }
    if (direction === 1) {
      const next = stockLeg(leg.price, leg.shares + rules.lot_size, false)
      const budget = rules.stock!.notional
      check(leg.amount + leg.fee <= budget + 1e-8 && next.amount + next.fee > budget + 1e-8)
    }
    return
  }
  if (direction === 1) {
    const budget = etfBudget(rules, row.first)
    const next = (leg.shares + rules.lot_size) * leg.fill
    check(leg.amount + leg.fee <= budget + 1e-8
      && next + Math.max(rules.min_commission, next * rules.commission_rate) > budget)
  }
  check(close(leg.fill, leg.price * (1 + direction * rules.slippage_rate))
    && close(leg.fee, Math.max(rules.min_commission, leg.amount * rules.commission_rate)
      + (direction < 0 ? leg.amount * rules.stamp_duty_rate : 0))
    && close(leg.amount, leg.shares * leg.fill)
    && close(leg.slippage, direction * (leg.fill - leg.price) * leg.shares))
}

function checkSale(buy: Leg, sell: Leg, net: number | null, rules: Ledger['rules'], row: LedgerRow) {
  checkLeg(buy, 1, rules, row)
  checkLeg(sell, -1, rules, row)
  check(buy.shares === sell.shares && close(net, sell.amount - sell.fee - buy.amount - buy.fee))
}

// Reconstruct the opening queue and the separate closing queue. Never recycle
// closing proceeds into an opening purchase on the same date.
function checkCash({ rows, as_of, rules, account }: Ledger) {
  const moves: { key: string; row: LedgerRow; sale: boolean }[] = []
  const orders = new Set<number>()
  const pending: LedgerRow[] = []
  const key = (r: LedgerRow) => [r.trade_date, r.asset === 'stock' ? r.rank : 0, r.code, r.kind, r.source].join('\0')
  const compare = (a: string, b: string) => a < b ? -1 : a > b ? 1 : 0
  for (const r of [...rows].sort((a, b) => compare(key(a), key(b)))) {
    check(r.planned === undefined || r.state === 'pending')
    check([r.cash_before, r.cash_after_buy, r.cash_after_exit].every(n => n === null || (Number.isFinite(n) && n >= 0))
      && (r.cash_after_buy !== null) === !!r.buy && (r.cash_after_exit !== null) === !!r.sell)
    if (r.state === 'repeat') {
      check(r.cash_before === null && !r.entry_date && !r.expected_exit)
      continue
    }
    if (orders.has(r.decision_id)) {
      check(r.asset !== 'stock' && r.state === 'unfilled' && r.cash_before === null)
      continue
    }
    orders.add(r.decision_id)
    // With an unknown trading calendar the server reserves as of the next
    // calendar day, but never infers a trade or a price from that date.
    const entry = r.entry_date ?? new Date(Date.parse(r.trade_date) + 86400000).toISOString().slice(0, 10)
    // With no confirmed entry date, a zero ETF allowance can still prove
    // non-execution. Recheck that allowance at the provisional queue time.
    const blocked = r.entry_date === null && r.state === 'unfilled' && r.asset !== 'stock'
      && rules.reserve_from && r.trade_date >= rules.reserve_from
      && (r.source_reason === 'etf_limit' || r.source_reason === 'stock_reserve' || r.source_reason === 'etf_slots')
    check(day(entry) && entry > r.trade_date && (r.entry_date !== null || r.state === 'unknown' || !!blocked))
    if (entry + (r.entry_date ? 'T09:30:00' : 'T00:00:00') > as_of) {
      check(r.cash_before === null && r.reserved === 0 && r.state === (r.entry_date ? 'pending' : 'unknown'))
      if (r.state === 'pending') pending.push(r)
      continue
    }
    check(r.state !== 'pending' && r.cash_before !== null)
    moves.push({ key: entry + '0' + key(r), row: r, sale: false })
    if (r.sell) moves.push({ key: r.exit_date + '1' + key(r), row: r, sale: true })
  }
  let cash = rules.capital, used = 0, etfUsed = 0, etfSlots = 0
  const held = new Set<string>()
  const stockRoom = () => rules.stock!.limit - used
  const slotsFull = (r?: LedgerRow) => !!rules.etf_max_positions && etfSlots >= rules.etf_max_positions
    && (!r || (r.asset !== 'stock' && r.trade_date >= rules.reserve_from!))
  // Pre-change ETF orders keep their original cash test, including an old
  // signal whose opening falls after the cutoff. Marks never enter the limits.
  const etfRoom = (r?: LedgerRow) => {
    if (!rules.reserve_from || (r && r.trade_date < rules.reserve_from)) return cash
    if (slotsFull(r)) return 0
    return Math.max(0, Math.min(rules.etf_limit! - etfUsed, cash - stockRoom()))
  }
  const canFund = (r: LedgerRow) => r.asset === 'stock'
    ? !held.has(r.code) && Math.min(cash, stockRoom()) + 1e-8 >= rules.stock!.notional
    : etfRoom(r) + 1e-8 >= etfBudget(rules, r.trade_date)
  for (const { row: r, sale } of moves.sort((a, b) => compare(a.key, b.key))) {
    const stock = r.asset === 'stock'
    if (sale) {
      cash += r.sell!.amount - r.sell!.fee
      check(close(r.cash_after_exit, cash))
      const released = r.buy!.amount + r.buy!.fee
      if (stock) {
        check(held.delete(r.code))
        used -= released
      } else {
        etfUsed -= released
        etfSlots--
      }
    } else {
      check(close(r.cash_before, cash))
      if (r.source_reason === 'etf_slots') check(r.state === 'unfilled' && slotsFull(r))
      if (r.entry_date === null && r.state === 'unfilled') check(etfRoom(r) < 1e-8)
      if (!r.buy && r.state !== 'unknown') continue
      const cost = r.buy ? r.buy.amount + r.buy.fee : r.reserved
      if (stock) {
        check(canFund(r) && (r.buy !== null || close(r.reserved, rules.stock!.notional)))
        held.add(r.code)
        used += cost
      } else {
        const limit = etfRoom(r)
        check(cost <= limit + 1e-8)
        if (!r.buy) {
          if (rules.reserve_from && r.trade_date >= rules.reserve_from) check(r.reserved > 0)
          check(close(r.reserved, Math.min(etfBudget(rules, r.trade_date), limit)))
        }
        etfUsed += cost
        if (cost > 0) etfSlots++
      }
      cash -= cost
      if (r.buy) check(close(r.cash_after_buy, cash))
    }
  }
  check(close(account.cash, cash))
  if (!rules.stock) return
  check(close(account.stock_used ?? null, used))
  if (rules.etf_max_positions) check(account.etf_slots_used === etfSlots)
  if (rules.reserve_from) {
    check(close(account.etf_used ?? null, etfUsed)
      && close(account.etf_available ?? null, etfRoom())
      && close(account.stock_available ?? null, Math.min(stockRoom(), cash)))
  }
  // Preview the opening queue without changing posted cash or using closing proceeds.
  for (const r of pending) {
    const stock = r.asset === 'stock'
    if (r.source_reason === 'etf_slots') check(slotsFull(r))
    const plan = canFund(r) ? (stock ? rules.stock.notional : etfBudget(rules, r.trade_date)) : 0
    check(r.planned === plan)
    cash -= plan
    if (stock && plan) {
      held.add(r.code)
      used += plan
    } else if (plan) {
      etfUsed += plan
      etfSlots++
    }
  }
}

// Reconcile the rendered entries independently of the response totals.
// These checks never suppress the independent ETF closing brief.
export function readLedger(data: Ledger) {
  const { rows, account: a, counts, rules, coverage: c, as_of } = data
  if (rules.etf_max_positions !== undefined || a.etf_slots_used !== undefined) {
    check(rules.etf_max_positions === 3 && rules.notional === currentEtfBudget.notional && rules.etf_limit === 210000
      && Number.isSafeInteger(a.etf_slots_used) && a.etf_slots_used! >= 0)
  } else check(rules.notional === legacyEtfBudget)
  check(rules.capital === 300000 && rules.lot_size === 100 && rules.horizon === 20
    && rules.benchmark_code === '510300' && rules.slippage_rate === .0005 && rules.commission_rate === .0003
    && rules.min_commission === 5 && rules.stamp_duty_rate === 0)
  const s = rules.stock, feed = data.stock_feed
  // Older exported snapshots have none of these fields. A partial response
  // must not masquerade as a historical, unrestricted account.
  if ([rules.etf_limit, rules.reserve_from, a.etf_used, a.etf_available, a.stock_available].some(x => x !== undefined)) {
    check(!!s && rules.etf_limit === 210000 && rules.reserve_from === currentEtfBudget.reserve_from
      && [a.etf_used, a.etf_available, a.stock_available].every(x => x != null && Number.isFinite(x) && x >= 0))
  }
  if (s) check(s.limit === 90000 && s.notional === 30000 && s.slippage_rate === .001
    && s.transfer_rate === .00001 && s.stamp_duty_rate === .0005)
  if (feed) check(!!s && ['ready', 'waiting', 'blocked', 'unavailable'].includes(feed.state)
    && (feed.day === null || day(feed.day)) && typeof feed.message === 'string')
  const today = as_of.slice(0, 10)
  check(Array.isArray(rows) && day(today) && /T([01]\d|2[0-3]):[0-5]\d:[0-5]\d\+08:00$/.test(as_of)
    && [a.cash, a.reserved, a.open_cost].every(n => Number.isFinite(n) && n >= 0) && typeof a.complete === 'boolean')
  check([c.runs, c.incomplete_runs, c.invalid_sources].every(n => Number.isSafeInteger(n) && n >= 0)
    && c.incomplete_runs <= c.runs && (c.runs > 0 ? !!c.first_day && !!c.last_day && day(c.first_day)
      && day(c.last_day) && c.first_day <= c.last_day && c.last_day <= today : rows.length === 0))
  const first = new Map<string, string>(), seen = new Set<string>(), ranks = new Set<string>()
  let open = 0, reserve = 0, gross = 0, fees = 0, slip = 0, net = 0, matched = 0, benchmark = 0
  for (const r of rows) {
    const stock = r.asset === 'stock'
    if (stock) {
      check(!!s && r.budget === s.notional && r.kind === 'leader' && r.reference_basis === 'stock_raw'
        && /^(00|60)\d{4}$/.test(r.code) && /^\d{6}$/.test(r.sector ?? '')
        && r.first === r.trade_date && r.source === r.trade_date && r.benchmark === null
        && Number.isInteger(r.rank) && r.rank! >= 1 && r.rank! <= 9)
      for (const field of [r.sector, r.rank]) {
        const key = r.trade_date + '/' + field
        check(!ranks.has(key))
        ranks.add(key)
      }
    } else check((!r.asset || r.asset === 'etf') && r.reference_basis !== 'stock_raw' && r.kind !== 'leader')
    check([r.trade_date, r.first, r.source].every(day) && r.source <= r.first && r.first <= r.trade_date
      && r.trade_date >= c.first_day! && r.trade_date <= c.last_day! && r.event_id === [r.code, r.kind, r.source].map(part).join(':')
      && Number.isSafeInteger(r.run_id) && r.run_id > 0 && Number.isSafeInteger(r.decision_id)
      && (stock ? r.decision_id < 0 : r.decision_id > 0)
      && rowStates.includes(r.state)
      && (r.state === 'repeat') === (r.trade_date !== r.first))
    const key = r.trade_date + ':' + r.event_id
    check(!seen.has(key))
    seen.add(key)
    check(Number.isFinite(r.reserved) && r.reserved >= 0 && (r.state === 'unknown' || r.reserved === 0))
    reserve += r.reserved
    if (r.state !== 'repeat') {
      check(!first.has(r.event_id))
      first.set(r.event_id, r.first)
    }
    if (r.state !== 'settled') {
      check(r.net === null && r.sell === null && r.exit_date === null && r.benchmark === null && r.excess === null
        && r.gross === null && r.fees === null && r.slippage === null)
      if (r.buy) {
        check(r.state === 'holding')
        checkLeg(r.buy, 1, rules, r)
        open += r.buy.amount + r.buy.fee
      } else check(r.state !== 'holding')
      continue
    }
    const { buy, sell } = r
    if (!buy || !sell || !r.entry_date || !r.exit_date) throw new Error('结算信息不完整')
    check(day(r.exit_date) && r.exit_date === r.expected_exit && r.entry_date < r.exit_date
      && r.exit_date + 'T15:00:00' <= as_of && r.horizon === rules.horizon)
    checkSale(buy, sell, r.net, rules, r)
    check(close(r.gross, (sell.price - buy.price) * buy.shares)
      && close(r.fees, buy.fee + sell.fee) && close(r.slippage, buy.slippage + sell.slippage))
    gross += r.gross!
    fees += r.fees!
    slip += r.slippage!
    net += r.net!
    const b = r.benchmark
    if (b) {
      checkSale(b.buy, b.sell, b.net, rules, r)
      check(b.code === rules.benchmark_code && close(r.excess, r.net! - b.net))
      matched++
      benchmark += b.net
    } else check(r.excess === null)
  }
  checkCash(data)
  check(rows.every(r => first.get(r.event_id) === r.first) && counts.new === first.size)
  for (const s of Object.keys(states) as (keyof typeof states)[]) {
    if (s !== 'new') check(counts[s] === rows.filter(r => r.state === s).length)
  }
  check(close(a.reserved, reserve) && close(a.open_cost, open) && close(a.gross, gross) && close(a.fees, fees) && close(a.slippage, slip)
    && close(a.net, net) && close(a.cash + open + a.reserved, rules.capital + net) && matched === a.matched)
  check(matched && matched === counts.settled
    ? close(a.benchmark_net, benchmark) && close(a.excess, net - benchmark)
    : a.benchmark_net === null && a.excess === null)
  const gaps = ['suspended_or_no_next_session_bar', 'entry_bar_invalid', 'late_reminder']
  check(a.complete === (c.runs > 0 && !c.incomplete_runs && !c.invalid_sources && !counts.unknown
    && matched === rows.filter(r => r.state === 'settled' && r.asset !== 'stock').length && !rows.some(r =>
      (r.state === 'holding' && (r.source_reason !== 'awaiting_exit' || !r.expected_exit || !day(r.expected_exit)
        || r.expected_exit + 'T15:00:00' <= as_of))
      || (r.state === 'unfilled' && gaps.includes(r.source_reason ?? '')))))
  return data
}
