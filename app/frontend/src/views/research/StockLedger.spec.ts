import { enableAutoUnmount, flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../../api/client'
import DecisionCenter from './DecisionCenter.vue'
import SignalLedger from './SignalLedger.vue'
import { allocation, decisionTitle, stockBatch, type Daily } from './decision'
import { readValuation } from './ledgerValuation'
import { readLedger, type Ledger, type LedgerRow } from './signalLedger'

vi.mock('../../api/client', () => ({ api: vi.fn(), ApiError: class extends Error {} }))
vi.mock('../../router', () => ({ setAuthed: vi.fn() }))
vi.mock('vue-router', () => ({ useRouter: vi.fn(), useRoute: vi.fn() }))
enableAutoUnmount(afterEach)
afterEach(() => { vi.unstubAllGlobals(); vi.mocked(api).mockReset() })

const day = '2026-12-31', entry = '2027-01-04', exit = '2027-01-29'
const global = { stubs: { RouterLink: RouterLinkStub } }
function pending(code: string, rank: number, planned: number): LedgerRow {
  const kind = rank ? 'leader' : 'volume_breakout_ma60'
  return {
    code, name: rank ? '第' + rank + '行业强股' : '样本 ETF', kind, event_id: [code, kind, day].join(':'),
    source: day, first: day, trade_date: day, run_id: 33, decision_id: rank ? -rank : Number(code),
    decision_uid: 'd', attempt_id: 'a', outcome_uid: null, revision: null, horizon: 20,
    state: 'pending', source_reason: planned ? 'awaiting_open' : 'stock_limit',
    reason: planned ? '等待开盘' : '个股总额度不足', reference_basis: rank ? 'stock_raw' : 'raw',
    entry_date: entry, expected_exit: exit, exit_date: null, planned,
    cash_before: null, cash_after_buy: null, cash_after_exit: null, reserved: 0,
    buy: null, sell: null, gross: null, fees: null, slippage: null, net: null, benchmark: null, excess: null,
    ...(rank ? { asset: 'stock', sector: ['515220','512400','512690','159870'][rank - 1], rank, budget: 30000 } : {}),
  }
}
function ledger(): Ledger {
  return {
    as_of: day + 'T18:00:00+08:00',
    coverage: { first_day: day, last_day: day, runs: 1, incomplete_runs: 0, invalid_sources: 0 },
    stock_feed: { state: 'ready', day, message: '强势行业首名入选 4 只。' },
    rules: { capital: 300000, notional: 100000, lot_size: 100, horizon: 20, commission_rate: .0003,
      min_commission: 5, slippage_rate: .0005, stamp_duty_rate: 0, benchmark_code: '510300',
      stock: { notional: 30000, limit: 90000, slippage_rate: .001, transfer_rate: .00001, stamp_duty_rate: .0005 } },
    counts: { new: 6, repeat: 0, holding: 0, pending: 6, unfilled: 0, settled: 0, unknown: 0 },
    account: { cash: 300000, stock_used: 0, open_cost: 0, reserved: 0, gross: 0, fees: 0, slippage: 0, net: 0,
      benchmark_net: null, excess: null, matched: 0, complete: true },
    // Force reconcilers to sort ETF first and by strength, not by code or JSON order.
    rows: [pending('000111', 4, 0), pending('000222', 3, 30000), pending('600111', 2, 30000),
      pending('600222', 1, 30000), pending('510300', 0, 100000), pending('510880', 0, 100000)],
  }
}
function brief(l: Ledger): Daily {
  return { as_of: l.as_of, close_day: day, for_day: entry, state: 'ready', run_id: 33,
    scanned: 40, blocked_count: 0, risk: 'ok', quality: 'ok', watch: l.rows.filter(r => r.asset !== 'stock') }
}

it('assigns ETF budgets first, caps stocks at 90,000 and distinguishes preview from paid cost', async () => {
  const l = ledger(), d = brief(l)
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')))
  vi.mocked(api).mockImplementation(async path => path.endsWith('?center=1') ? d : l)
  const view = mount(DecisionCenter, { global })
  await flushPromises()
  expect(view.get('.today').text()).toContain('ETF 200,000.00 元，个股 90,000.00 元，预计剩余 10,000.00 元')
  expect(view.get('.today').text()).toContain('可用 300,000.00 元')
  const stocks = view.findAll('[data-testid=stock-candidate]')
  expect(stocks).toHaveLength(4)
  expect(stocks[0].text()).toContain('第1行业强股')
  expect(stocks[0].text()).toContain('预分配 30,000.00 元')
  expect(stocks[3].text()).toContain('个股总额度不足')
  expect(l.account.cash).toBe(300000)
  l.rows[0].planned = 30000
  expect(() => readLedger(l)).toThrow()
  l.rows[1].planned = 0
  expect(() => readLedger(l)).toThrow()
})

it('does not spend cash twice or invent a no-signal day from a missing journal', () => {
  const l = ledger()
  l.rows.push(pending('510500', 0, 100000))
  l.counts.new++
  l.counts.pending++
  expect(() => readLedger(l)).toThrow()
  l.rows.forEach(r => { if (r.asset === 'stock') r.planned = 0 })
  expect(readLedger(l)).toBe(l)
  const d = brief(l)
  expect(allocation(d, l)).toContain('个股 0.00 元')
  l.rows = l.rows.filter(r => r.asset === 'stock')
  d.watch = []
  l.rows.forEach(r => { if (r.rank! < 4) r.planned = 30000 })
  expect(allocation(d, l)).toContain('个股 90,000.00 元')
  l.stock_feed!.day = entry
  expect(stockBatch(d, l)).toBeUndefined()
  expect(decisionTitle(d, undefined, l)).toContain('个股待核对')
  l.stock_feed = { day, state: 'waiting', message: '待更新' }
  l.rows = []
  expect(decisionTitle(d, undefined, l)).toContain('等待个股资料')
  l.stock_feed.state = 'blocked'
  expect(decisionTitle(d, undefined, l)).toContain('个股暂停新增')
  l.stock_feed.state = 'ready'
  expect(decisionTitle(d, undefined, l)).toContain('个股无新增候选')
})

// Hand-calculated at 10 yuan per share on entry and 11 at liquidation.
function holding(): Ledger {
  const l = ledger(), r = l.rows[3]
  const buy = { price: 10, shares: 2900, fill: 10.01, amount: 29029, slippage: 29,
    commission: 8.70, transfer: .29, stamp: 0, fee: 8.99 }
  Object.assign(r, { state: 'holding', planned: undefined, source_reason: 'awaiting_exit',
    buy, cash_before: 300000, cash_after_buy: 270962.01 })
  l.rows = [r]
  l.as_of = entry + 'T18:00:00+08:00'
  Object.assign(l.counts, { new: 1, holding: 1, pending: 0 })
  Object.assign(l.account, { cash: 270962.01, stock_used: 29037.99, open_cost: 29037.99 })
  const equity = 302862.01
  const dd = { amount: 0, ratio: 0, peak: equity, trough: equity, peak_day: entry, trough_day: entry }
  l.valuation = {
    phase: 'closed', as_of: l.as_of, refresh_at: null, expires_at: null, mode: 'close', basis_day: entry,
    market_value: 31900, floating: 2862.01, equity, pnl: 2862.01, liquidation_pnl: 2804.27, issues: [],
    series: [{ day: entry, equity }], drawdown: dd, maximum: dd,
    positions: [{ event_id: r.event_id, price: 11, value: 31900, floating: 2862.01, liquidation_pnl: 2804.27,
      at: entry + 'T15:00:00+08:00', source: 'eod', run_id: null, outcome_uid: null,
      remaining: 19, alert: 'planned', message: '等待到期' }],
  }
  return l
}

it('checks raw daily stock marks, remaining cost, fees and hypothetical after-tax liquidation', () => {
  const l = holding()
  expect(readValuation(readLedger(l))).toBe(l.valuation)
  for (const damage of [
    (x: Ledger) => x.account.stock_used! += .01,
    (x: Ledger) => x.rules.stock!.slippage_rate = .0005,
    (x: Ledger) => x.rows[0].buy!.transfer = 0,
    (x: Ledger) => x.rows[0].buy!.commission! += .01,
    (x: Ledger) => x.rows[0].buy!.stamp = 1,
    (x: Ledger) => x.rows[0].buy!.slippage = 0,
    (x: Ledger) => x.rows[0].buy!.price = 10.00001,
    (x: Ledger) => x.valuation!.positions[0].liquidation_pnl! += 15.95,
  ]) {
    const changed = holding()
    damage(changed)
    expect(() => readValuation(readLedger(changed))).toThrow()
  }
})

it('reconstructs a mixed opening with ETF cash consumed before a lower-code stock', () => {
  const l = holding(), stock = l.rows[0], etf = pending('510300', 0, 100000)
  const amount = 99900 * 1.0005, fee = amount * .0003
  Object.assign(etf, { state: 'holding', source_reason: 'awaiting_exit', planned: undefined,
    buy: { price: 1, shares: 99900, fill: 1.0005, amount, slippage: 49.95, fee },
    cash_before: 300000, cash_after_buy: 300000 - amount - fee })
  l.valuation = null
  l.rows.push(etf)
  stock.code = '000222'
  stock.event_id = [stock.code, stock.kind, day].join(':')
  stock.cash_before = etf.cash_after_buy
  stock.cash_after_buy! -= amount + fee
  Object.assign(l.counts, { new: 2, holding: 2 })
  l.account.cash -= amount + fee
  l.account.open_cost += amount + fee
  expect(readLedger(l)).toBe(l)
  // Same terminal balance, wrong order.
  stock.cash_before = 300000
  stock.cash_after_buy = etf.cash_before = 270962.01
  etf.cash_after_buy = l.account.cash
  expect(() => readLedger(l)).toThrow()
})

it('includes an open or uncertain stock in the cap and never adds to the same stock', () => {
  const l = holding(), held = l.rows[0]
  const repeat = { ...pending(held.code, 1, 0), source: entry, first: entry, trade_date: entry,
    event_id: held.code + ':leader:' + entry, decision_id: -123, entry_date: '2027-01-05' }
  l.rows.unshift(repeat)
  l.coverage.last_day = entry
  Object.assign(l.counts, { new: 2, pending: 1 })
  for (const unknown of [false, true]) {
    if (unknown) {
      Object.assign(held, { buy: null, state: 'unknown', reserved: 30000, cash_after_buy: null })
      Object.assign(l.counts, { holding: 0, unknown: 1 })
      Object.assign(l.account, { cash: 270000, stock_used: 30000, reserved: 30000, open_cost: 0, complete: false })
    }
    expect(readLedger(l)).toBe(l)
    repeat.planned = 30000
    expect(() => readLedger(l)).toThrow()
    repeat.planned = 0
  }
})

it('shows stock tax, cost and net exactly once, without manufacturing a benchmark', async () => {
  const l = holding(), r = l.rows[0]
  const sell = { price: 11, shares: 2900, fill: 10.989, amount: 31868.10, slippage: 31.90,
    commission: 9.57, transfer: .32, stamp: 15.95, fee: 25.84 }
  Object.assign(r, { state: 'settled', sell, cash_after_exit: 302804.27, exit_date: exit, reason: '到期卖出',
    net: 2804.27, gross: 2900, fees: 34.83, slippage: 60.90 })
  l.valuation = null
  l.as_of = exit + 'T18:00:00+08:00'
  Object.assign(l.counts, { holding: 0, settled: 1 })
  Object.assign(l.account, { cash: 302804.27, stock_used: 0, open_cost: 0, gross: 2900, fees: 34.83, slippage: 60.90, net: 2804.27 })
  vi.mocked(api).mockResolvedValueOnce(l)
  const view = mount(SignalLedger, { global })
  await flushPromises()
  expect(view.get('.assets').text()).toContain('95.73')
  expect(view.get('.assets').text()).toContain('+2,804.27')
  expect(view.get('.trace').text()).toContain('印花税 15.95')
  expect(view.get('.trace').text()).toContain('过户费 0.29')
  expect(view.get('.trace').text()).toContain('2900 股')
  expect(view.get('.trace').text()).toContain('实收 31,842.26')
  expect(view.text()).not.toContain('模拟信号相差')
  await view.get('select').setValue('etf')
  expect(view.findAll('.entry')).toHaveLength(0)
  await view.get('select').setValue('stock')
  expect(view.findAll('.entry')).toHaveLength(1)
  l.account.excess = r.net
  expect(() => readLedger(l)).toThrow()
})
