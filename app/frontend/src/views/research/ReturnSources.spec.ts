import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import ReturnSources from './ReturnSources.vue'
import * as source from './sources'
import { archive } from './researchArchive'

const line = { M: 0, E: 0, Mc: 0, Ec: 0, Mr: 0, Er: 0, selection: 0, spread: 0, m_resize: 0, e_resize: 0, sizing: 0, uncapped: 0 }
const fees = { gross: 0, commission_delta: 0, slippage_delta: 0, rounding_delta: 0 }

function byBook<T>(make: (key: source.Key) => T): Record<source.Key, T> {
  return { M: make('M'), E: make('E'), Mr: make('Mr'), Er: make('Er'), Mc: make('Mc'), Ec: make('Ec') }
}

function report(): source.Report {
  const months = Array.from({ length: 12 }, (_, i) => {
    const month = '2024-' + String(i + 1).padStart(2, '0')
    return { ...line, ...fees, month, through: month + '-25', complete: true,
      m_end: 300000, e_end: 300000, m_factor: 1, e_factor: 1 }
  })
  const names = Object.fromEntries(Array.from({ length: 8 }, (_, i) => [String(510300 + i), '样本 ' + i]))
  const books = byBook(() => ({
    gross: 0, net: 0, commission: 0, slippage: 0, rounding: 0,
  }))
  const continuous = byBook(k => ({
    ...books[k], end: 300000, receivable: 0, vol: 0, cagr: 0, drawdown: 0, drop: 0, peak: '', trough: '',
    worst_month: '2024-01', worst_return: 0, loss_months: 0, avg_exposure: 0, annual_turnover: 0, max_planned_vol: 0,
    scaled: 0, rebalances: 12, blocked: 0, stale: 0, stress: [0.05, 0.1, 0.15].map(level => ({ level, first: null })),
  }))
  const scenario: source.Scenario = {
    continuous, months, drawdowns: {},
    total: { ...line, ...fees, books, securities: Object.keys(names).map(code => ({ ...line, code })) },
    interval: { low: 0, high: 0, months: 12, block: 4, draws: 10000, seed: 20261210 },
    expenses: { months: 12, factor: 12, nominal_break_even: 0, opportunity_break_even: 0, annualized_equivalent: 0,
      cases: [0, 250, 500, 1000].map(cash => ({ cash, time: cash, nominal_net: -24 * cash, opportunity_net: -24 * cash })),
      actual_cash: null, actual_time: null, actual_net: null },
    screen: { stop: ['nonpositive_spread'], too_few_years: true, realized_vol_gap: 0 },
    windows: { count: 1, positive: 0, median: 0, clean_count: 0, clean_positive: 0, clean_median: null,
      years: 1, positive_years: 0, removed: ['2024'], remaining: null, m_paid: 0, e_paid: 0, m_kept: 0, e_kept: 0,
      median_gap_m: 60000, median_gap_e: 60000, median_paired: 0 },
    rolling: [{ ...line, start: '2024-01', through: '2024-12-25', blocked: true, m_gap: 60000, e_gap: 60000,
      m_end_draw: 0, e_end_draw: 0, matched_paid: 300000, m_end_matched: 0, e_end_matched: 0, draw_spread: 0 }],
  }
  return { format: 'qp.sources.v1', manifest: 'a'.repeat(64), protocol_sha256: source.protocol, signal: '2023-12-29',
    from: '2024-01-02', through: '2024-12-25', sessions: 240, names, budget: 0.1, lookback: 60,
    initial: 300000, monthly_target: 30000, simulation_only: true, history_only: true, promotion_allowed: false,
    forward_trials_added: 0, personal_loss_limit: null, costs: { 1: scenario, 2: structuredClone(scenario) }, status: 'pause_candidate' }
}

afterEach(() => vi.restoreAllMocks())

it('reconciles six books and keeps omitted expenses unknown', () => {
  const s = source.validate(report()).costs[1]
  expect(source.costs(s, '', '0')).toBeNull()
  expect(source.costs(s, '1.001', '20')).toBeNull()
  expect(source.costs(s, '250', '250')).toEqual({ fee: 500, nominal: -6000, opportunity: -6000 })
  s.expenses.factor = 15
  expect(source.costs(s, '250', '250')?.opportunity).toBe(-7500)
  expect(s.total.spread).toBe(0)
})

it('rejects a different protocol, fabricated progress, inconsistent totals and weakened screens', () => {
  for (const damage of [
    (d: source.Report) => Object.assign(d, { forward_trials_added: 1 }),
    (d: source.Report) => Object.assign(d, { simulation_only: false }),
    (d: source.Report) => Object.assign(d, { promotion_allowed: true }),
    (d: source.Report) => { d.protocol_sha256 = '0'.repeat(64) },
    (d: source.Report) => { d.status = 'research_only' },
    (d: source.Report) => { d.costs[2].screen.stop = [] },
    (d: source.Report) => { d.costs[1].months[2].complete = false },
    (d: source.Report) => { d.costs[1].months[0].m_end -= 10 },
    (d: source.Report) => { d.costs[1].months[0].m_factor = NaN },
    (d: source.Report) => { d.costs[2].total.securities[0].Mr = 1 },
    (d: source.Report) => { d.costs[2].total.securities[0].code = '510301' },
    (d: source.Report) => { d.costs[2].rolling[0].draw_spread = -1 },
    (d: source.Report) => { d.costs[1].windows.m_kept = 1 },
    (d: source.Report) => { d.costs[2].expenses.cases[1].nominal_net = 1 },
    (d: source.Report) => { d.costs[1].continuous.Er.max_planned_vol = 0.11 },
    (d: source.Report) => { d.costs[1].continuous.Mr.drawdown = 0.16 },
  ]) {
    const d = report()
    damage(d)
    expect(() => source.validate(d)).toThrow()
  }
})

it('rejects invalid archive sizes before reading bytes', async () => {
  await expect(archive({ size: 32000001 } as File, 'personal')).rejects.toThrow()
  await expect(archive({ size: 0 } as File, 'sources')).rejects.toThrow()
})

it('keeps filters local and clears stale screen and what-if costs after a bad replacement', async () => {
  const open = vi.spyOn(source, 'openSources').mockResolvedValueOnce(source.validate(report()))
  const embedded = new File(['test'], 'test.gz')
  const wrapper = mount(ReturnSources, { props: { embedded } })
  try {
    await flushPromises()
    expect(wrapper.text()).toContain('历史表现触发风险提示')
    expect(wrapper.text()).toContain('只展示已归档的历史测算')
    await wrapper.findAll('nav button')[2].trigger('click')
    expect(wrapper.text()).toContain('经济净增未知')
    const inputs = wrapper.findAll('.inputs input')
    await inputs[0].setValue('250')
    await inputs[1].setValue('250')
    expect(wrapper.get('dl').text()).toContain('-6,000')
    await wrapper.findAll('.segment button')[1].trigger('click')
    expect(wrapper.get('dl').text()).toContain('-6,000')
    await wrapper.findAll('nav button')[1].trigger('click')
    await wrapper.get('input[type=checkbox]').setValue(true)
    expect(wrapper.text()).toContain('无样本')
    await wrapper.findAll('nav button')[3].trigger('click')
    expect(wrapper.text()).toContain('样本 0')
    open.mockRejectedValueOnce(new Error('bad checksum'))
    const file = wrapper.get('input[type=file]')
    Object.defineProperty(file.element, 'files', { value: [embedded] })
    await file.trigger('change')
    await flushPromises()
    expect(wrapper.get('[role=alert]').text()).toContain('核验失败')
    expect(wrapper.text()).not.toContain('历史表现触发风险提示')
  } finally {
    wrapper.unmount()
  }
})
