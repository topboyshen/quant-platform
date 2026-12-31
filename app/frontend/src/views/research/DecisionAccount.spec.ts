import { mount, RouterLinkStub } from '@vue/test-utils'
import { expect, it } from 'vitest'
import DecisionAccount from './DecisionAccount.vue'
import type { Valuation } from './ledgerValuation'
import type { Ledger } from './signalLedger'

const asOf = '2026-12-30T10:00:00+08:00'

function sample() {
  const marks: Valuation = {
    as_of: asOf, phase: 'trading', mode: 'live', basis_day: '2026-12-30', issues: [],
    refresh_at: null, expires_at: '2026-12-30T10:01:00+08:00',
    market_value: 99300, floating: -600, equity: 299700, pnl: -300, liquidation_pnl: -379.43,
    series: [], drawdown: { amount: 300, ratio: .001, peak: 300000, trough: 299700, peak_day: null, trough_day: '2026-12-30' },
    maximum: { amount: 3000, ratio: .01, peak: 300000, trough: 297000, peak_day: null, trough_day: '2026-12-25' },
    positions: [{
      event_id: 'a', alert: 'planned', remaining: 3, message: '距计划退出还有 3 个交易日',
      value: 99300, price: 1, at: asOf, source: 'tencent', run_id: null, outcome_uid: null, floating: -600, liquidation_pnl: -679.43,
    }],
  }
  // This child receives ledger data already reconciled by the parent's feed.
  const ledger = {
    as_of: asOf, coverage: { first_day: '2026-11-26' }, rules: { capital: 300000 },
    account: { cash: 200400, reserved: 0, net: 300, complete: true },
    counts: { settled: 1 }, valuation: marks,
    rows: [
      { state: 'settled', event_id: 's' },
      { state: 'repeat', event_id: 'a' },
      { state: 'holding', event_id: 'a', name: '甲 ETF', code: '000001', expected_exit: '2027-01-05',
        buy: { shares: 99300, amount: 99870, fee: 30 } },
    ],
  } as Ledger
  return { ledger, marks, warning: '' }
}

function page(props = sample()) {
  return mount(DecisionAccount, { props, global: { stubs: { RouterLink: RouterLinkStub } } })
}

it('distinguishes intraday marks, current and historical losses, settled and hypothetical profit', () => {
  const view = page()
  expect(view.text()).toContain('盘中估值')
  expect(view.findAll('.figures strong').map(e => e.text())).toEqual(['299,700.00', '200,400.00', '99,300.00', '−600.00'])
  expect(view.text()).toContain('当前回撤 0.10% · 300.00')
  expect(view.text()).toContain('收盘最大回撤 1.00% · 3,000.00')
  expect(view.findAll('li')).toHaveLength(1)
  expect(view.get('li').text()).toContain('99,900.00')
  expect(view.get('li').text()).toContain('还剩 3 个交易日')
  expect(view.get('.totals').text()).toContain('+300.00')
  expect(view.get('.totals').text()).toContain('累计盈亏 −300.00')
  expect(view.get('.totals').text()).toContain('−379.43')
  expect(view.getComponent(RouterLinkStub).props('to')).toBe('/research/ledger')
})

it('subtracts personal expenses only once from the liquidation total, never assumes blanks are zero', async () => {
  const props = sample(), view = page(props)
  const [cash, time] = view.findAll('input')
  const result = view.get('[aria-live]')
  await cash.setValue('20.57')
  for (const value of ['', '-1', '0.001', 'a']) {
    await time.setValue(value)
    expect(result.text()).toContain('请填写两项')
  }
  await time.setValue('0')
  expect(result.text()).toContain('−400.00 元')
  await time.setValue('100')
  expect(result.text()).toContain('−500.00 元')
  expect(props.ledger.account.cash).toBe(200400)
  expect(props.marks.liquidation_pnl).toBe(-379.43)
  await view.setProps({ ledger: { ...props.ledger, as_of: '2026-12-31T10:00:00+08:00' } })
  expect(result.text()).toContain('暂无可核算')
  expect(cash.element.value).toBe('')
  expect(time.element.value).toBe('')
})

it('keeps urgent reminders first even when pricing is incomplete and avoids a false settlement', () => {
  const props = sample(), { ledger, marks } = props
  ledger.account.complete = false
  ledger.counts.settled = 0
  ledger.rows.push({ ...ledger.rows[2], event_id: 'b', name: '乙 ETF', expected_exit: null })
  marks.positions.push({ ...marks.positions[0], event_id: 'b', alert: 'unknown', remaining: null, value: null,
    price: null, floating: null, liquidation_pnl: null, message: '核对交易日历' })
  Object.assign(marks, { mode: 'unavailable', equity: null, floating: null, market_value: null, pnl: null,
    liquidation_pnl: null, drawdown: null, maximum: null, issues: ['缺收盘价'] })
  const view = page(props)
  expect(view.get('li').text()).toContain('乙 ETF')
  expect(view.get('li').text()).toContain('核对交易日历')
  expect(view.text()).toContain('金额暂计')
  expect(view.text()).toContain('缺收盘价')
  expect(view.get('.totals').text()).toContain('暂无结算')
  expect(view.get('[aria-live]').text()).toContain('暂无可核算')
  expect(view.text()).not.toContain('0.00%')
})

it('labels prior closes and never reuses expired prices from the raw response', async () => {
  const props = sample()
  Object.assign(props.marks, { mode: 'close', basis_day: '2026-12-29', expires_at: null })
  const view = page(props)
  expect(view.text()).toContain('前收盘参考 2026-12-29')
  await view.setProps({ marks: undefined, warning: '报价已失效' })
  expect(view.get('[role=alert]').text()).toBe('报价已失效')
  expect(view.text()).not.toContain('299,700.00')
  expect(view.text()).not.toContain('−600.00')
  expect(view.text()).toContain('计划 2027-01-05')
})

it('when flat uses only booked trades and suppresses an empty account result', async () => {
  const props = sample()
  props.ledger.rows = props.ledger.rows.slice(0, 1)
  props.marks.positions = []
  const view = page(props)
  for (const field of view.findAll('input')) await field.setValue('20')
  expect(view.get('[aria-live]').text()).toContain('+260.00 元')
  expect(view.text()).not.toContain('假设全部卖出')
  await view.setProps({ ledger: { ...props.ledger, rows: [], counts: { ...props.ledger.counts, settled: 0 } } })
  expect(view.get('[aria-live]').text()).toContain('暂无可核算')
})
