import { mount, RouterLinkStub } from '@vue/test-utils'
import { expect, it } from 'vitest'
import DecisionAccount from './DecisionAccount.vue'
import LedgerExpenses from './LedgerExpenses.vue'
import { accountSummary } from './accountSummary'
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
      { state: 'holding', event_id: 'a', name: '甲 ETF', code: '000001', expected_exit: '2027-01-05', source_reason: 'awaiting_exit',
        buy: { shares: 99300, amount: 99870, fee: 30, slippage: 10 } },
    ],
  } as Ledger
  return { ledger, marks, warning: '' }
}

function page({ ledger, marks, warning } = sample()) {
  return mount(DecisionAccount, {
    props: { summary: accountSummary(ledger, marks), warning },
    global: { stubs: { RouterLink: RouterLinkStub } },
  })
}

function expenses({ ledger, marks } = sample()) {
  return mount(LedgerExpenses, { props: { summary: accountSummary(ledger, marks), expand: true } })
}

it('keeps the earliest exit and links to details without duplicating the ledger', () => {
  const view = page()
  expect(view.text()).toContain('盘中估值')
  expect(view.text()).toContain('持仓 1 笔')
  expect(view.text()).toContain('最早计划于 2027-01-05 收盘退出')
  expect(view.find('li, input, .breakdown, .figures, .totals').exists()).toBe(false)
  expect(view.text()).not.toContain('99,900.00')
  expect(view.findAllComponents(RouterLinkStub).map(link => link.props('to')))
    .toEqual(['/research/ledger', '/research/ledger#expenses'])
})

it('deducts the same personal costs once from each net and clears them when the ledger day changes', async () => {
  const props = sample(), view = expenses(props)
  const [cash, time] = view.findAll('input')
  const result = view.get('[aria-live]')
  await cash.setValue('20.57')
  for (const value of ['', '-1', '0.001', 'a']) {
    await time.setValue(value)
    expect(result.text()).toContain('请填写两项')
    expect(result.text()).not.toContain('−400.00')
  }
  await time.setValue('0')
  expect(result.text()).toContain('−400.00 元')
  await time.setValue('100')
  expect(view.get('[data-testid=settled-after-costs]').text()).toContain('+179.43 元')
  expect(view.get('[data-testid=liquidation-after-costs]').text()).toContain('−500.00 元')
  expect(props.ledger.account.cash).toBe(200400)
  expect(props.marks.liquidation_pnl).toBe(-379.43)
  const tomorrow = { ...props.ledger, as_of: '2026-12-31T10:00:00+08:00' }
  await view.setProps({ summary: accountSummary(tomorrow, props.marks) })
  expect(result.text()).toContain('报价缺失或估值失效')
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
  expect(view.findAll('li')).toHaveLength(1)
  expect(view.get('li').text()).toContain('乙 ETF')
  expect(view.get('li').text()).toContain('核对交易日历')
  expect(view.text()).toContain('金额暂计')
  expect(view.text()).toContain('缺收盘价')
  const trial = expenses(props)
  expect(trial.text()).toContain('暂无已结算记录')
  expect(trial.text()).toContain('报价缺失或估值失效')
})

it('labels prior closes and never reuses expired prices from the raw response', async () => {
  const props = sample()
  Object.assign(props.marks, { mode: 'close', basis_day: '2026-12-29', expires_at: null })
  const view = page(props)
  expect(view.text()).toContain('前收盘参考，非盘中价 2026-12-29')
  const trial = expenses(props)
  for (const field of trial.findAll('input')) await field.setValue('10')
  expect(trial.text()).toContain('−399.43')
  const summary = accountSummary(props.ledger)
  await view.setProps({ summary, warning: '报价已失效' })
  await trial.setProps({ summary })
  expect(view.get('[role=alert]').text()).toBe('报价已失效')
  expect(view.text()).toContain('计划 2027-01-05')
  expect(trial.text()).not.toContain('−399.43')
  expect(trial.text()).toContain('+280.00')
  expect(trial.text()).toContain('报价缺失或估值失效')
})

it('can estimate a priced holding before its first settlement and rejects invalid sources', async () => {
  const props = sample()
  props.ledger.counts.settled = 0
  props.ledger.account.net = 0
  props.marks.liquidation_pnl = -679.43
  const view = expenses(props)
  for (const field of view.findAll('input')) await field.setValue('0.01')
  expect(view.findAll('.totals b').map(b => b.text())).toEqual(['暂无已结算记录', '−679.45 元'])
  const incomplete = { ...props.ledger, coverage: { ...props.ledger.coverage, invalid_sources: 1 } }
  await view.setProps({ summary: accountSummary(incomplete, props.marks) })
  expect(view.text()).toContain('来源异常')
  expect(view.text()).not.toContain('−679.45')
})

it('uses only booked trades when flat and suppresses an empty account result', async () => {
  const props = sample()
  props.ledger.rows = props.ledger.rows.slice(0, 1)
  props.marks.positions = []
  const view = expenses(props)
  for (const field of view.findAll('input')) await field.setValue('20')
  expect(view.findAll('.totals b').map(b => b.text())).toEqual(['+260.00 元', '+260.00 元'])
  const empty = { ...props.ledger, rows: [], counts: { ...props.ledger.counts, settled: 0 } }
  await view.setProps({ summary: accountSummary(empty) })
  expect(view.text()).toContain('暂无持仓或结算记录')
  expect(view.text()).not.toContain('+260.00 元')
})
