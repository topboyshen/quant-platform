import type { Valuation } from './ledgerValuation'
import type { Ledger } from './signalLedger'

function basis(v: Valuation | undefined, offline: boolean) {
  if (!v || v.mode === 'unavailable') return '估值不完整'
  if (v.mode === 'live') return offline ? '盘中快照' : '盘中估值'
  if (v.phase === 'trading' || v.phase === 'lunch') return '前收盘参考，非盘中价'
  return '收盘参考'
}

// The feed can invalidate prices while retaining the ledger. Never fall back to ledger.valuation.
export function accountSummary(ledger: Ledger, checked?: Valuation, offline = false) {
  const marks = checked?.as_of === ledger.as_of ? checked : undefined
  const prices = new Map(marks?.positions.map(p => [p.event_id, p]))
  const holdings = ledger.rows.filter(r => r.state === 'holding')
    .map(r => ({ r, p: prices.get(r.event_id), cost: r.buy!.amount + r.buy!.fee }))
    .sort((a, b) => (a.r.expected_exit ?? '').localeCompare(b.r.expected_exit ?? ''))
  const pendingExits = holdings.filter(({ r }) => r.source_reason === 'awaiting_exit' && r.expected_exit
    && r.expected_exit + 'T15:00:00' > ledger.as_of)
  const settled = ledger.counts.settled ? ledger.account.net : null
  // This is already the cumulative net after both trading legs, including settled trades.
  const liquidation = ledger.coverage.invalid_sources ? null
    : !holdings.length ? settled
    : marks && marks.mode !== 'unavailable' ? marks.liquidation_pnl : null
  return {
    ledger, marks, settled, liquidation, holdings, quoteType: basis(marks, offline),
    attention: holdings.filter(({ p }) => p?.alert !== 'planned' || p.price === null),
    nextExit: pendingExits[0]?.r.expected_exit,
    nextEtfExit: pendingExits.find(({ r }) => r.asset !== 'stock')?.r.expected_exit,
    stocks: holdings.filter(({ r }) => r.asset === 'stock').length,
    fees: holdings.reduce((sum, { r }) => sum + r.buy!.fee, 0),
    slippage: holdings.reduce((sum, { r }) => sum + r.buy!.slippage, 0),
  }
}

export type AccountSummary = ReturnType<typeof accountSummary>
