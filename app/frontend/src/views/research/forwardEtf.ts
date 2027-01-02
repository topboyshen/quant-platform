import { etfBudget, legacyEtfBudget, type Ledger } from './signalLedger'

// readLedger has reconciled every fill, charge, benchmark and duplicate.
// Freeze the cohort at the change of budget. Later signals never replace
// missing originals, even if they have a return available sooner.
export function forwardEtf({ as_of, rows, rules, coverage }: Ledger) {
  const cutoff = rules.reserve_from
  if (!cutoff || as_of.slice(0, 10) < cutoff) return null
  const reminders = rows.filter(r => r.asset !== 'stock' && r.first < cutoff && r.trade_date <= cutoff)
  const entries = reminders.filter(r => r.state !== 'repeat')
    .sort((a, b) => a.first.localeCompare(b.first) || a.code.localeCompare(b.code))
    .map(r => {
      const budget = etfBudget(rules, r.first)
      const net = r.state === 'settled' ? r.net : null
      const benchmark = net !== null && r.benchmark ? r.benchmark.net : null
      const excess = benchmark === null ? null : r.excess
      return { r, budget, net, benchmark, excess, overdue: r.state === 'holding'
        && !!r.expected_exit && r.expected_exit + 'T15:00:00' <= as_of }
    })
  const budget = entries.reduce((sum, x) => sum + x.budget, 0)
  const settled = entries.filter(x => x.net !== null).length
  const matched = entries.filter(x => x.excess !== null).length
  const intact = !!coverage.last_day && coverage.last_day >= cutoff && !coverage.incomplete_runs
    && !coverage.invalid_sources && budget === rules.capital && entries.every(x => x.budget === legacyEtfBudget)
  // The group is three simultaneous allocations. No annualization or
  // reinvestment of proceeds, and no imputation of missing observations.
  const net = intact && settled === entries.length ? entries.reduce((sum, x) => sum + x.net!, 0) : null
  const benchmark = net !== null && matched === entries.length
    ? entries.reduce((sum, x) => sum + x.benchmark!, 0) : null
  const excess = net !== null && benchmark !== null ? net - benchmark : null
  return { cutoff, entries, reminders: reminders.length, intact, settled, matched, budget, net, benchmark, excess }
}
