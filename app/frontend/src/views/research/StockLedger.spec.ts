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

it('keeps detail counts in sync with the selected asset and search without changing the whole account', async () => {
  vi.mocked(api).mockResolvedValueOnce(ledger())
  const book = mount(SignalLedger, { global })
  await flushPromises()
  const check = (n: number) => {
    expect(book.get('.records .pub-options button').text()).toBe('全部 ' + n)
    expect(book.get('[data-filter="new"]').text()).toBe('新增 ' + n)
    expect(book.get('[data-filter="pending"]').text()).toBe('待开盘 ' + n)
    expect(book.findAll('.entry')).toHaveLength(n)
    expect(book.get('.activity').text()).toContain('本期 6 条提醒')
  }
  check(6)
  await book.get('select').setValue('etf')
  check(2)
  await book.get('[data-filter="pending"]').trigger('click')
  await book.get('[aria-label="筛选明细"]').setValue('510300')
  check(1)
  await book.get('select').setValue('stock')
  check(0)
  await book.get('[aria-label="筛选明细"]').setValue('')
  check(4)
})

function protect(l: Ledger, etf_used: number, etf_available: number, stock_available: number) {
  Object.assign(l.rules, { etf_limit: 210000, reserve_from: day })
  Object.assign(l.account, { etf_used, etf_available, stock_available })
  return l
}

it('protects stock cash even if a third ETF has a signal before the stock ranking arrives', () => {
  const l = protect(ledger(), 0, 210000, 90000)
  // Reconciliation must follow the actual opening order, not the array order.
  l.rows.push(pending('510999', 0, 0))
  l.counts.new++
  l.counts.pending++
  expect(readLedger(l)).toBe(l)
  expect(allocation(brief(l), l)).toContain('ETF 200,000.00 元，个股 90,000.00 元')
  l.rows = l.rows.filter(r => r.asset !== 'stock')
  l.counts.new = l.counts.pending = 3
  l.stock_feed = { state: 'waiting', day, message: '等待日线' }
  expect(readLedger(l)).toBe(l)
  l.rows[2].planned = 100000
  expect(() => readLedger(l)).toThrow()
})

const etfCost = 99079.21485
function threeEtfs(date: string) {
  const l = protect(ledger(), 3 * etfCost, 0, 300000 - 3 * etfCost)
  l.as_of = entry + 'T10:00:00+08:00'
  l.coverage.first_day = date
  l.rows = ['510300', '510880', '510999'].map((c, i) => {
    const r = pending(c, 0, 0)
    Object.assign(r, {
      planned: undefined, state: 'holding', first: date, source: date, trade_date: date,
      event_id: [c, r.kind, date].join(':'), source_reason: 'awaiting_exit',
      cash_before: 300000 - etfCost * i, cash_after_buy: 300000 - etfCost * (i + 1),
      buy: { price: 10, shares: 9900, fill: 10.005, amount: 99049.5, slippage: 49.5, fee: 29.71485 },
    })
    return r
  })
  Object.assign(l.counts, { new: 3, pending: 0, holding: 3 })
  Object.assign(l.account, { cash: 300000 - 3 * etfCost, open_cost: 3 * etfCost })
  return l
}

it('preserves pre-rule positions, shows the reserve shortfall and never reallocates a future sale', async () => {
  const l = threeEtfs('2026-12-30')
  expect(readLedger(l)).toBe(l)
  expect(() => readLedger(threeEtfs(day))).toThrow()
  const d = { ...brief(l), watch: [] }
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')))
  vi.mocked(api).mockImplementation(async path => path.endsWith('?center=1') ? d : l)
  const center = mount(DecisionCenter, { global })
  const book = mount(SignalLedger, { global })
  await flushPromises()
  for (const view of [center, book]) {
    const panel = view.get('.funds').text()
    expect(panel).toContain('可用现金 2,762.36 元')
    expect(panel).toContain('ETF 上限 21 万元')
    expect(panel).toContain('已占 297,237.64')
    expect(panel).toContain('个股预留还差 87,237.64 元')
    expect(panel).toContain('个股可覆盖 0 笔')
    expect(panel).toContain('暂停新增 ETF')
    expect(panel).toContain(exit + ' 收盘退出')
    expect(panel).toContain('若成交，回款下个交易日可用')
  }
})

it('allows only the remaining ETF headroom for an uncertain buy and rejects partial or invented balances', () => {
  const l = protect(threeEtfs(day), 210000, 0, 90000)
  const missing = l.rows[2], reserved = 210000 - 2 * etfCost
  Object.assign(missing, { state: 'unknown', buy: null, cash_after_buy: null, reserved })
  Object.assign(l.counts, { holding: 2, unknown: 1 })
  Object.assign(l.account, { cash: 90000, open_cost: 2 * etfCost, reserved, complete: false })
  expect(readLedger(l)).toBe(l)
  for (const damage of [
    (x: Ledger) => x.account.stock_available! -= .01,
    (x: Ledger) => x.account.etf_available! += .01,
    (x: Ledger) => x.account.etf_used! += .01,
    (x: Ledger) => delete x.rules.reserve_from,
    (x: Ledger) => x.rules.etf_limit = 300000,
    (x: Ledger) => x.rules.reserve_from = '2027-01-01',
  ]) {
    const changed = structuredClone(l)
    damage(changed)
    expect(() => readLedger(changed)).toThrow()
  }
  l.account.cash--
  l.account.reserved++
  missing.reserved++
  expect(() => readLedger(l)).toThrow()
})

it('can verify a zero-allowance rejection without inventing a day or blocking the old positions', () => {
  const l = threeEtfs('2026-12-30')
  l.rows.forEach(r => { r.entry_date = day })
  const blocked = pending('510888', 0, 0)
  Object.assign(blocked, { planned: undefined, entry_date: null, expected_exit: null,
    state: 'unfilled', source_reason: 'etf_limit', cash_before: l.account.cash })
  l.rows.push(blocked)
  l.counts.new++
  l.counts.unfilled++
  expect(readLedger(l)).toBe(l)
  blocked.source_reason = 'calendar_unknown'
  expect(() => readLedger(l)).toThrow()
})

it('protects the remaining stock reserve after entry and makes the shared account absorb a realized loss', () => {
  const l = protect(holding(), 0, 210000, 60962.01)
  expect(readLedger(l)).toBe(l)
  const sell = { price: 10, shares: 2900, fill: 9.99, amount: 28971, slippage: 29,
    commission: 8.70, transfer: .29, stamp: 14.50, fee: 23.49 }
  l.valuation = null
  l.as_of = exit + 'T18:00:00+08:00'
  Object.assign(l.rows[0], { state: 'settled', sell, cash_after_exit: 299909.52, exit_date: exit,
    net: -90.48, gross: 0, fees: 32.48, slippage: 58 })
  Object.assign(l.counts, { holding: 0, settled: 1 })
  Object.assign(l.account, { cash: 299909.52, stock_used: 0, open_cost: 0, fees: 32.48, slippage: 58, net: -90.48,
    stock_available: 90000, etf_available: 209909.52 })
  expect(readLedger(l)).toBe(l)
  l.account.etf_available = 210000
  expect(() => readLedger(l)).toThrow()
})

function slots(l: Ledger, used: number) {
  Object.assign(l.rules, { notional: 70000, etf_max_positions: 3 })
  l.account.etf_slots_used = used
  return l
}

it('previews three 70,000 ETF orders without taking slots from cash or stocks', async () => {
  const l = slots(protect(ledger(), 0, 210000, 90000), 0)
  for (const r of l.rows) if (r.asset !== 'stock') r.planned = 70000
  l.rows.push(pending('510900', 0, 70000), { ...pending('510999', 0, 0), source_reason: 'etf_slots', reason: 'ETF 已占满 3 笔' })
  l.counts.new = l.counts.pending = 8
  expect(readLedger(l)).toBe(l)
  expect(allocation(brief(l), l)).toContain('ETF 210,000.00 元，个股 90,000.00 元，预计剩余 0.00 元。预计占用 ETF 3 / 3 笔')
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')))
  vi.mocked(api).mockImplementation(async path => path.endsWith('?center=1') ? brief(l) : l)
  const center = mount(DecisionCenter, { global })
  await flushPromises()
  expect(center.get('.funds').text()).toContain('已用 0 / 3 笔')
  expect(center.get('.funds').text()).toContain('ETF 可覆盖 3 笔 · 个股可覆盖 3 笔，每笔 3 万元')
  expect(center.get('.funds').text()).toContain('ETF 新单每笔 7 万元')
  expect(center.get('.trade-costs').text()).toContain('按 2026-12-31 新增信号计算')
  expect(center.get<HTMLInputElement>('.trade-costs input').element.value).toBe('70000')
  expect(center.get('.account').find('input').exists()).toBe(false)
  expect(center.findAll('.watch-row')).toHaveLength(4)
  expect(center.get('.today').text()).toContain('预计占用 ETF 3 / 3 笔')
  for (const damage of [
    (x: Ledger) => delete x.account.etf_slots_used,
    (x: Ledger) => delete x.rules.etf_max_positions,
    (x: Ledger) => x.rules.etf_max_positions = 4,
    (x: Ledger) => x.rules.notional = 100000,
    (x: Ledger) => x.rows[6].source_reason = 'etf_slots',
    (x: Ledger) => x.rows[7].planned = 70000,
    (x: Ledger) => x.account.etf_slots_used = 3,
  ]) {
    const changed = structuredClone(l)
    damage(changed)
    expect(() => readLedger(changed)).toThrow()
  }
})

it('keeps the original 100,000 budget if the signal predates the cutoff, even when the fill comes later', async () => {
  const l = slots(threeEtfs('2026-12-30'), 3)
  expect(readLedger(l)).toBe(l)
  expect(() => readLedger(slots(threeEtfs(day), 3))).toThrow()
  vi.mocked(api).mockResolvedValueOnce(l)
  const book = mount(SignalLedger, { global })
  await flushPromises()
  expect(book.get('.funds').text()).toContain('已用 3 / 3 笔')
  expect(book.get('.funds').text()).toContain('3 笔旧单沿用 10 万元预算')
  expect(book.get('.trace').text()).toContain('首次 ETF 信号预算 100,000.00 元')
})

const cost = 69055.21035
function fundedEtfs() {
  const l = slots(threeEtfs(day), 3)
  l.rows.forEach((r, i) => {
    r.buy = { price: 10, shares: 6900, fill: 10.005, amount: 69034.5, slippage: 34.5, fee: 20.71035 }
    r.cash_before = 300000 - i * cost
    r.cash_after_buy = r.cash_before - cost
  })
  Object.assign(l.account, { open_cost: 3 * cost, cash: 300000 - 3 * cost, stock_available: 90000, etf_used: 3 * cost })
  return l
}

it('a third funded or reserved entry closes the ETF allowance despite spare budget', () => {
  const l = fundedEtfs()
  for (const unknown of [false, true]) {
    if (unknown) {
      Object.assign(l.rows[2], { buy: null, state: 'unknown', reserved: 70000, cash_after_buy: null })
      Object.assign(l.counts, { holding: 2, unknown: 1 })
      Object.assign(l.account, { cash: 230000 - 2 * cost, reserved: 70000, open_cost: 2 * cost,
        complete: false, etf_used: 2 * cost + 70000 })
    }
    expect(readLedger(l)).toBe(l)
    l.account.etf_available = 210000 - l.account.etf_used!
    expect(() => readLedger(l)).toThrow()
    l.account.etf_available = 0
    l.account.etf_slots_used = 2
    expect(() => readLedger(l)).toThrow()
    l.account.etf_slots_used = 3
  }
})

it('releases the slot on sale and uses the original order size for the ETF benchmark', () => {
  const l = fundedEtfs(), r = l.rows[0]
  const sell = { price: 10, shares: 6900, fill: 9.995, amount: 68965.5, slippage: 34.5, fee: 20.68965 }
  l.rows = [r]
  l.as_of = exit + 'T18:00:00+08:00'
  Object.assign(r, { state: 'settled', sell, cash_after_exit: 299889.6, exit_date: exit, net: -110.4, gross: 0,
    fees: 41.4, slippage: 69, excess: 0, benchmark: { code: '510300', buy: r.buy, sell, net: -110.4 } })
  Object.assign(l.counts, { new: 1, holding: 0, settled: 1 })
  Object.assign(l.account, { cash: 299889.6, open_cost: 0, fees: 41.4, slippage: 69, net: -110.4, matched: 1,
    benchmark_net: -110.4, excess: 0, etf_used: 0, etf_available: 209889.6, etf_slots_used: 0 })
  expect(readLedger(l)).toBe(l)
  r.benchmark = { code: '510300', buy: threeEtfs(day).rows[0].buy!, net: -158.4,
    sell: { price: 10, shares: 9900, fill: 9.995, amount: 98950.5, slippage: 49.5, fee: 29.68515 } }
  l.account.benchmark_net = -158.4
  l.account.excess = r.excess = 48
  expect(() => readLedger(l)).toThrow()
})
