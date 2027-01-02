import { mount } from '@vue/test-utils'
import { expect, it } from 'vitest'
import ForwardEtf from './ForwardEtf.vue'
import WithdrawalGap from './WithdrawalGap.vue'
import { forwardEtf } from './forwardEtf'
import type { Ledger, LedgerRow } from './signalLedger'

// Component inputs are the already reconciled ledger. Price, position and
// round-trip arithmetic are covered by the full readLedger tests.
function entry(code: string, net: number | null, benchmark: number | null): LedgerRow {
  return {
    asset: 'etf', first: '2026-12-21', trade_date: '2026-12-21', event_id: code, code, name: '测试',
    state: net === null ? 'holding' : 'settled', expected_exit: '2027-01-19',
    exit_date: net === null ? null : '2027-01-19', net,
    benchmark: benchmark === null ? null : { net: benchmark, code: '510300' },
    excess: benchmark === null || net === null ? null : net - benchmark,
  } as LedgerRow
}

function sample(): Ledger {
  const rows = [entry('01', 1250, -300), entry('02', -500, -300), entry('03', 0, -300)]
  const repeat = { ...entry('01', null, null), state: 'repeat', trade_date: '2026-12-31' }
  return {
    as_of: '2027-01-26T17:50:00+08:00',
    coverage: { last_day: '2027-01-26', incomplete_runs: 0, invalid_sources: 0 },
    rules: { horizon: 20, capital: 300000, notional: 70000, reserve_from: '2026-12-31', benchmark_code: '510300' },
    rows: [
      repeat, ...rows, { ...repeat, trade_date: '2027-01-04' },
      { ...entry('04', 66666, 300), asset: 'stock' },
      { ...entry('05', 55555, 400), first: '2026-12-31', trade_date: '2026-12-31' },
    ],
  } as Ledger
}

it('reports distinct original ETF positions on their old budget, including an actual zero', () => {
  const ledger = sample()
  expect(forwardEtf(ledger)).toMatchObject({ intact: true, budget: 300000, reminders: 4,
    settled: 3, matched: 3, net: 750, benchmark: -900, excess: 1650 })
  const view = mount(ForwardEtf, { props: { ledger } })
  expect(view.findAll('li')).toHaveLength(3)
  expect(view.get('.totals').text()).toContain('+750.00 元（0.25%）')
  expect(view.get('.totals').text()).toContain('+1,650.00 元（+0.55 个百分点）')
  expect(view.text()).toContain('净盈亏 0.00 元')
  expect(view.text()).toContain('预算 100,000.00 元')
})

it('keeps partial outcomes visible without extrapolating or replacing the first alert', async () => {
  const ledger = sample()
  ledger.rows[1] = entry('01', null, null)
  expect(forwardEtf(ledger)).toMatchObject({ settled: 2, net: null, benchmark: null, excess: null })
  const view = mount(ForwardEtf, { props: { ledger } })
  expect(view.get('li').text()).toContain('已到期，待核对')
  expect(view.find('.totals').exists()).toBe(false)
  await view.setProps({ ledger: { ...ledger, as_of: '2027-01-19T14:59:00+08:00' } })
  expect(view.get('li').text()).toContain('计划退出 2027-01-19')
  expect(view.get('li').text()).not.toContain('净盈亏')
  for (const state of ['unfilled', 'unknown', 'pending'] as const) {
    ledger.rows[1].state = state
    expect(forwardEtf(ledger)?.net).toBeNull()
  }
})

it('omits only the aggregate comparison when a benchmark is missing', () => {
  const ledger = sample()
  ledger.rows[1] = entry('01', 1250, null)
  expect(forwardEtf(ledger)).toMatchObject({ net: 750, matched: 2, excess: null, benchmark: null })
  const view = mount(ForwardEtf, { props: { ledger } })
  expect(view.get('.totals').text()).toContain('超额收益待核对')
})

it('never treats missing coverage or a missing original as the entire group', () => {
  const ledger = sample()
  const coverage = ledger.coverage
  for (const delta of [{ incomplete_runs: 1 }, { invalid_sources: 2 }, { last_day: '2026-12-30' }]) {
    expect(forwardEtf({ ...ledger, coverage: { ...coverage, ...delta } })).toMatchObject({ intact: false, net: null, excess: null })
  }
  ledger.rows.splice(2, 1)
  expect(forwardEtf(ledger)).toMatchObject({ intact: false, net: null })
  delete ledger.rules.reserve_from
  expect(forwardEtf(ledger)).toBeNull()
})

it('uses a cash requirement, without treating a scenario as an account return', async () => {
  const view = mount(WithdrawalGap, { props: { capital: 300000 } })
  expect(view.text()).toContain('120%')
  expect(view.text()).toContain('每月需净赚 10%')
  const output = view.get('[aria-live]')
  for (const [input, yearly, monthly] of [
    ['8', '336,000.00', '28,000.00'], ['10', '330,000.00', '27,500.00'],
    ['-8.25', '384,750.00', '32,062.50'], ['120', '0.00', '0.00'], ['150', '0.00', '0.00'],
  ]) {
    await view.get('input').setValue(input)
    expect(output.text()).toContain('全年缺口 ' + yearly)
    expect(output.text()).toContain('平均每月缺口 ' + monthly)
  }
  for (const input of ['', '-101', 'NaN', '1.234', '1e3', '1000']) {
    await view.get('input').setValue(input)
    expect(output.text()).toContain('请填写')
  }
})
