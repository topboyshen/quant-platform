import { states, type Ledger } from './signalLedger'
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

export function pairedLedger(d: Ready, ledger?: Ledger) {
  if (!ledger?.account.complete || ledger.coverage.last_day !== d.close_day
    || ledger.as_of >= d.for_day + 'T15:00:00' || ledger.rows.some(r => r.state === 'unknown')
    || !d.watch.every(s => !!findRow(d, s, ledger))) return
  return ledger
}

// Match the exact closing attempt. Repeated reminders never consume new funds.
export function allocation(d: Daily, input?: Ledger) {
  const fresh = d.watch.filter(s => s.first === d.close_day)
  if (!fresh.length) return '无需为本批次追加模拟资金。'
  if (d.quality === 'warning' || d.macro_incomplete || !['ok', 'growth_blocked'].includes(d.risk ?? '')) {
    return '收盘数据或风控待核对，暂停展示新增预算。'
  }
  const check = '账本或批次待核对，暂不分配新增资金。'
  const ledger = pairedLedger(d, input)
  if (!ledger) return check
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

export function decisionTitle(d: Ready, marks?: Valuation) {
  const check = marks?.positions.filter(p => p.alert !== 'planned').length
  if (d.quality === 'warning') return '数据检查有异常，先核对本次收盘记录'
  if (check) return '先核对 ' + check + ' 笔持仓的退出提醒'
  const n = d.watch.filter(s => s.first === d.close_day).length
  if (n) return '有 ' + n + ' 条新信号，先核对可用资金'
  return d.watch.length ? '只有重复提醒，无新增模拟买入' : '没有新信号，无新增模拟买入'
}

export function eventState(d: Ready, s: Observation, ledger?: Ledger) {
  const row = ledger && findRow(d, s, ledger)
  if (!row) return '账本待核对'
  if (row.state !== 'repeat') return states[row.state]
  const first = ledger?.rows.find(r => r.state !== 'repeat' && r.event_id === row.event_id)
  return first ? '首次记录 · ' + states[first.state] : '首次记录待核对'
}
