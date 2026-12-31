import { states, type Ledger, type LedgerRow } from './signalLedger'
import type { Ready, Observation } from './nextSession'
import type { Valuation } from './ledgerValuation'
import { money } from './resultLibrary'

export interface Sector {
  code: string; name: string; ret: number; gap: number; days: number; strong: boolean
}
interface StockGroup {
  n: number; above: number; members: number; eligible: number; breadth: number | null
  picks: { code: string; name: string; early: number; late: number }[]
}
export interface Market {
  day: string
  breadth: { up: number; down: number; flat: number; valid: number; eligible: number } | null
  prices: { ret: number; gap: number; sectors: Sector[] } | null
  stocks: { published: string; snapshot: string; groups: Record<string, StockGroup> } | null
}
export type Daily = Ready & { risk?: string; macro_incomplete?: boolean; market?: Market | null }

const levels = new Map([
  ['ok', '收盘风控正常'], ['growth_blocked', '成长类信号受限'],
  ['warning', '风险预警，暂停新增'], ['critical', '风险较高，暂停新增'],
  ['unavailable', '风控数据缺失，暂停新增'],
])
export function riskLabel(d: Daily) {
  return (levels.get(d.risk ?? '') ?? '风控等级待核对') + (d.macro_incomplete ? ' · 宏观数据不全' : '')
}

export function marketContext(d: Daily) {
  const market = d.market
  if (!market || market.day !== d.close_day) return
  const p = market.prices
  if (p && (!Array.isArray(p.sectors) || p.sectors.length !== 9
    || new Set(p.sectors.map(s => s.code)).size !== 9
    || ![p.ret, p.gap].every(Number.isFinite)
    || !p.sectors.every((s, i) => /^\d{6}$/.test(s.code) && s.name && [s.ret, s.gap].every(Number.isFinite)
      && (i === 0 || s.ret <= p.sectors[i - 1].ret) && Number.isInteger(s.days) && s.days >= 0 && s.days <= 5
      && s.strong === (s.gap > 0 && s.ret > p.ret && s.days >= 3)))) return
  return market
}

function findRow(d: Ready, s: Observation, ledger: Ledger) {
  return ledger.rows.find(r => r.run_id === d.run_id && r.trade_date === d.close_day && r.first === s.first
    && r.code === s.code && r.kind === s.kind && r.source === s.source)
}

// Show confirmed events even while an opening price is missing. A new
// budget additionally requires a complete, reconciled cash record.
export function pairedLedger(d: Ready, ledger?: Ledger) {
  if (!ledger || ledger.coverage.last_day !== d.close_day || ledger.as_of >= d.for_day + 'T15:00:00'
    || !d.watch.every(s => !!findRow(d, s, ledger))
    || ledger.rows.some(r => r.trade_date === d.close_day && (r.run_id !== d.run_id
      || (r.state === 'pending' && r.entry_date !== d.for_day)))) return
  return ledger
}

export function stockBatch(d: Ready, input?: Ledger) {
  const ledger = pairedLedger(d, input)
  const feed = ledger?.stock_feed
  if (!ledger || !feed || feed.day !== d.close_day) return
  const rows = ledger.rows.filter(r => r.trade_date === d.close_day && r.asset === 'stock')
    .sort((a, b) => a.rank! - b.rank!)
  if (rows.length && feed.state !== 'ready') return
  return { ...feed, rows }
}

export function stockAction(row: LedgerRow, budgets: boolean) {
  if (row.buy) return '实付 ' + money(row.buy.amount + row.buy.fee) + ' 元'
  if (row.reserved) return row.reason + ' · 暂留 ' + money(row.reserved) + ' 元'
  if (row.state === 'pending' && row.planned) return budgets ? '预分配 ' + money(row.planned) + ' 元' : '预算待核对'
  return row.reason
}

export function showPlan(d: Daily, ledger?: Ledger) {
  return !!ledger?.account.complete && !ledger.rows.some(r => r.state === 'unknown')
    && d.quality !== 'warning' && !d.macro_incomplete && ['ok', 'growth_blocked'].includes(d.risk ?? '')
    && ledger.as_of < d.for_day + 'T09:30:00' && d.as_of < d.for_day + 'T09:30:00'
}

// Match the exact closing attempt. Repeated reminders never consume new funds.
export function allocation(d: Daily, input?: Ledger) {
  const fresh = d.watch.filter(s => s.first === d.close_day)
  const batch = stockBatch(d, input)
  if (!fresh.length && !batch?.rows.length) {
    if (batch?.state === 'ready') return '无需为本批次追加模拟资金。'
    return 'ETF 无需为本批次追加模拟资金。'
  }
  if (d.quality === 'warning' || d.macro_incomplete || !['ok', 'growth_blocked'].includes(d.risk ?? '')) {
    return '收盘数据或风控待核对，暂停展示新增预算。'
  }
  const check = '账本或批次待核对，暂不展示新增预算。'
  const ledger = pairedLedger(d, input)
  if (!ledger?.account.complete || ledger.rows.some(r => r.state === 'unknown')) return check
  if (ledger.rules.stock) {
    const orders = ledger.rows.filter(r => r.trade_date === d.close_day && r.state === 'pending')
    if (!orders.length) return '开盘结果以账本为准。已处理的信号不再分配资金。'
    if (!showPlan(d, ledger)) return '已到开盘时间，等待模拟成交记录。'
    const planned = (stock: boolean) => orders.reduce((sum, r) => sum + ((r.asset === 'stock') === stock ? r.planned! : 0), 0)
    const etf = planned(false), stocks = planned(true)
    if (stocks && !batch) return check
    if (ledger.rules.etf_limit && !etf && !stocks) {
      return '本批次预分配 0 元。逐笔原因见下方，成交以开盘记录为准。'
    }
    const preview = batch?.state === 'ready' ? '，个股 ' + money(stocks) + ' 元' : ''
    const etfOrders = orders.filter(r => r.asset !== 'stock' && r.planned).length
    const slots = ledger.rules.etf_max_positions && etfOrders && d.close_day >= ledger.rules.reserve_from!
      ? '预计占用 ETF ' + (ledger.account.etf_slots_used! + etfOrders) + ' / ' + ledger.rules.etf_max_positions + ' 笔。' : ''
    return '预分配 · ETF ' + money(etf) + ' 元' + preview + '，预计剩余 ' + money(ledger.account.cash - etf - stocks)
      + ' 元。' + slots + '尚未扣款，以开盘记录为准。'
  }
  const pending = new Set<number>()
  for (const s of fresh) {
    const row = findRow(d, s, ledger)
    if (!row || row.state === 'repeat' || (row.state === 'pending' && row.entry_date !== d.for_day)) return check
    if (row.state === 'pending') pending.add(row.decision_id)
  }
  if (!pending.size) return '开盘结果以账本为准。已处理的信号不再分配资金。'
  if (ledger.as_of >= d.for_day + 'T09:30:00' || d.as_of >= d.for_day + 'T09:30:00') return '已到开盘时间，等待模拟成交记录。'
  const budget = ledger.rules.notional
  const available = Math.min(pending.size, Math.floor(ledger.account.cash / budget))
  return '待开盘 ' + pending.size + ' 笔，每笔预算 ' + money(budget) + ' 元。现有现金可覆盖 ' + available
    + ' 笔完整预算，共 ' + money(available * budget) + ' 元。整手数量与是否成交以开盘记录为准。'
}

export function decisionTitle(d: Ready, marks?: Valuation, ledger?: Ledger) {
  const check = marks?.positions.filter(p => p.alert !== 'planned').length
  if (d.quality === 'warning') return '数据检查有异常，先核对本次收盘记录'
  if (check) return '先核对 ' + check + ' 笔持仓的退出提醒'
  const n = d.watch.filter(s => s.first === d.close_day).length
  const batch = stockBatch(d, ledger)
  const etf = n ? 'ETF 新增 ' + n + ' 条' : d.watch.length ? 'ETF 只有重复提醒' : 'ETF 无新增'
  if (batch?.state === 'blocked') return etf + '，个股暂停新增'
  if (batch?.state !== 'ready') return etf + (batch?.state === 'waiting' ? '，等待个股资料' : '，个股待核对')
  if (!batch.rows.length) return etf + '，个股无新增候选'
  return etf + '，个股候选 ' + batch.rows.length + ' 只'
}

export function eventState(d: Daily, s: Observation, ledger?: Ledger) {
  const row = ledger && findRow(d, s, ledger)
  if (!row) return '账本待核对'
  if (row.state === 'pending' && row.planned !== undefined && showPlan(d, ledger)) {
    return row.planned ? '预分配 ' + money(row.planned) + ' 元' : row.reason
  }
  if (row.state === 'unfilled' || row.state === 'unknown') return states[row.state] + ' · ' + row.reason
  if (row.state !== 'repeat') return states[row.state]
  const first = ledger?.rows.find(r => r.state !== 'repeat' && r.event_id === row.event_id)
  return first ? '首次记录 · ' + states[first.state] : '首次记录待核对'
}
