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

it('expires old observations at the exchange close and checks the local timestamp', () => {
  const b = sample()
  expect(verifyBrief({ ...b, as_of: '2025-01-07T14:59:59+08:00' }).state).toBe('checked')
  for (const as_of of ['2025-01-07T15:00:00+08:00', '2025-01-06T14:59:59+08:00', '2025-01-07T02:00:00Z']) {
    expect(() => verifyBrief({ ...b, as_of })).toThrow()
  }
  expect(() => verifyBrief({ ...b, for_day: '2025-02-29' })).toThrow()
})
it('allows two different triggers in one decision but rejects a duplicated trigger or a false zero', () => {
  const b = sample(), s = b.watch[0]
  const two = { ...b, decisions: 1, watch: [s, { ...s, kind: 'trend' }] }
  expect(verifyBrief(two).state).toBe('checked')
  expect(() => verifyBrief({ ...two, watch: [s, s] })).toThrow()
  expect(() => verifyBrief({ ...b, mean_excess: 0 })).toThrow()
  expect(() => verifyBrief({ ...b, mature: 2, gate: 'PASS', blocked: [] })).toThrow()
  expect(verifyBrief({ ...b, mature: 2, mean_excess: 0.01, median_excess: 0.01, win_rate: 0.5,
    gate: 'PASS', blocked: [] }).state).toBe('checked')
})
