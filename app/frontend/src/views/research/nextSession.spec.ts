import { expect, it } from 'vitest'
import { briefCounts, briefSummary, verifyBrief, type Checked } from './nextSession'
function sample(): Checked {
  return {
    state: 'checked', for_day: '2025-01-07', close_day: '2025-01-06', as_of: '2025-01-06T18:00:00+08:00',
    scanned: 4, decisions: 3, events: 2, mature: 0, required: 2, horizon: 20, run_id: 1, gate: 'FAIL',
    next_due: null, mean_excess: null, median_excess: null, win_rate: null, overdue: 0, blocked: ['count'],
    watch: [
      { name: '甲', code: 'A', source: '2025-01-03', first: '2025-01-03', kind: 'weekly', state: 'pending', due: null },
      { name: '乙', code: 'B', source: '2025-01-03', first: '2025-01-06', kind: 'weekly', state: 'pending', due: null },
    ],
  }
}
it('keeps new observations apart from daily repetitions and does not approve a trade', () => {
  const b = sample()
  expect(verifyBrief(b)).toEqual(b)
  expect(briefCounts(b)).toEqual({ fresh: 1, repeats: 1 })
  expect(briefSummary(b)).toContain('样本还不够')
  expect(briefSummary({ ...b, gate: 'PASS' })).toContain('人工判断')
})
it('refuses stale dates, contradictory gate claims and events from the future', () => {
  const b = sample()
  expect(() => verifyBrief({ ...b, for_day: b.close_day })).toThrow()
  expect(() => verifyBrief({ ...b, gate: 'PASS' })).toThrow()
  expect(() => verifyBrief({ ...b, as_of: '2025-01-08T12:00:00+08:00' })).toThrow()
  expect(() => verifyBrief({ ...b, watch: [{ ...b.watch[0], first: b.for_day }] })).toThrow()
})
it('does not treat a missing calendar or waiting run as an empty list of verified signals', () => {
  for (const state of ['calendar', 'waiting', 'unverified'] as const) {
    expect(verifyBrief({ ...sample(), state }).state).toBe(state)
  }
})
