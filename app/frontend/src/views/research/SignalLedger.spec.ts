import { enableAutoUnmount, flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useRouter, useRoute } from 'vue-router'
import { api, ApiError } from '../../api/client'
import { setAuthed } from '../../router'
import { fields, receipts } from './ledgerReceipts'
import { readValuation, type Valuation } from './ledgerValuation'
import { gain } from './resultLibrary'
import { readLedger, type Ledger, type LedgerRow } from './signalLedger'
import SignalLedger from './SignalLedger.vue'

vi.mock('../../api/client', () => ({ api: vi.fn(), ApiError: class extends Error {} }))
vi.mock('../../router', () => ({ setAuthed: vi.fn() }))
vi.mock('vue-router', () => ({ useRoute: vi.fn(), useRouter: vi.fn() }))
enableAutoUnmount(afterEach)
beforeEach(() => { vi.mocked(api).mockReset() })
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks() })

const event = '510880:weekly_macd_golden_cross:2025-02-06'
function leg(price: number, sale: boolean) {
  const shares = 99900, fill = price * (sale ? .9995 : 1.0005), amount = shares * fill
  return { price, fill, shares, amount, fee: amount * .0003, slippage: price * shares * .0005 }
}

function sample(): Ledger {
  const buy = leg(1, false), sell = leg(1.1, true)
  const gross = 9990, fees = buy.fee + sell.fee, slippage = buy.slippage + sell.slippage
  const net = gross - fees - slippage
  const row: LedgerRow = {
    code: '510880', name: '甲', kind: 'weekly_macd_golden_cross', event_id: event,
    source: '2025-02-06', trade_date: '2025-02-06', first: '2025-02-06', run_id: 1,
    decision_id: 1, decision_uid: 'd', attempt_id: 'a', outcome_uid: 'o', revision: 1, horizon: 20,
    state: 'settled', source_reason: null, reference_basis: 'raw', reason: '到期卖出', entry_date: '2025-02-07', expected_exit: '2025-03-06', exit_date: '2025-03-06',
    cash_before: 300000, cash_after_buy: 300000 - buy.amount - buy.fee, cash_after_exit: 300000 + net, reserved: 0,
    buy, sell, gross, fees, slippage, net, benchmark: { code: '510300', buy, sell, net }, excess: 0,
  }
  const repeat: LedgerRow = {
    ...row, trade_date: '2025-02-07', run_id: 2, state: 'repeat', reason: '重复提醒',
    entry_date: null, expected_exit: null, exit_date: null, cash_before: null, cash_after_buy: null,
    cash_after_exit: null, buy: null, sell: null, gross: null, fees: null, slippage: null, net: null,
    benchmark: null, excess: null,
  }
  return {
    as_of: '2025-03-07T17:00:00+08:00',
    coverage: { first_day: row.first, last_day: '2025-03-07', runs: 22, invalid_sources: 0, incomplete_runs: 0 },
    counts: { new: 1, repeat: 1, holding: 0, pending: 0, unfilled: 0, settled: 1, unknown: 0 },
    account: { cash: 300000 + net, open_cost: 0, reserved: 0, gross, fees, slippage, net, complete: true,
      matched: 1, benchmark_net: net, excess: 0 },
    rules: { capital: 300000, notional: 100000, lot_size: 100, horizon: 20, commission_rate: .0003,
      min_commission: 5, slippage_rate: .0005, stamp_duty_rate: 0, benchmark_code: '510300' },
    rows: [repeat, row],
  }
}

async function page(data = sample()) {
  vi.mocked(api).mockResolvedValueOnce(data)
  const view = mount(SignalLedger, { global: { stubs: { RouterLink: RouterLinkStub } } })
  await flushPromises()
  return view
}

it('links the repeat back to the original account entry and exposes each cash leg', async () => {
  const view = await page()
  expect(api).toHaveBeenCalledWith('/research-library/ledger.json', expect.objectContaining({ cache: 'no-store' }))
  expect(view.findAll('.entry')).toHaveLength(2)
  await view.get('[data-filter="repeat"]').trigger('click')
  const row = view.get('.entry')
  expect(row.get('summary').text()).not.toContain('元')
  expect(row.get('.trace').text()).toContain(event)
  expect(row.get('.trace').text()).toContain('信号参考价使用原价')
  expect(view.text()).not.toContain('含前复权参考价')
  expect(row.get('.trace').text()).toContain('买入后可用')
  expect(row.get('.trace').text()).toContain('卖出后可用')
  expect(view.findAllComponents(RouterLinkStub).slice(-2).map(r => r.props('to'))).toEqual([
    { path: '/signals', query: { run: 2 } }, { path: '/signals', query: { run: 1 } },
  ])
  for (const filter of ['new', 'settled']) {
    await view.get('[data-filter="' + filter + '"]').trigger('click')
    expect(view.findAll('.entry')).toHaveLength(1)
    expect(view.get('.entry > summary').text()).toContain(gain(sample().account.net))
  }
  await view.get('input[type=search]').setValue('510000')
  expect(view.findAll('.entry')).toHaveLength(0)
})

it('opens the expense calculator after asynchronous ledger loading only for its deep link', async () => {
  vi.mocked(useRoute).mockReturnValueOnce({ hash: '#expenses' } as ReturnType<typeof useRoute>)
  const view = await page()
  expect(view.get<HTMLDetailsElement>('details#expenses').element.open).toBe(true)
  expect(view.findAll('.costs input')).toHaveLength(2)
  const normal = await page()
  expect(normal.get<HTMLDetailsElement>('details#expenses').element.open).toBe(false)
})

it('requires both expense assumptions, keeps account cash independent and clears stale data on refresh', async () => {
  const view = await page()
  const before = view.get('[data-testid=simulation]').text()
  const [cash, time] = view.findAll('.costs input')
  await cash.setValue('100')
  expect(view.text()).toContain('待核算。请填写两项')
  await time.setValue('50')
  expect(view.text()).toContain(gain(sample().account.net - 150))
  expect(view.get('[data-testid=simulation]').text()).toBe(before)
  vi.mocked(api).mockRejectedValueOnce(new Error('offline'))
  await view.get('button').trigger('click')
  await flushPromises()
  expect(view.get('[role=alert]').text()).toContain('单独查看最新信号')
  expect(view.find('[data-testid=simulation]').exists()).toBe(false)
})

function holding() {
  const data = sample()
  const r = data.rows[1]
  const cost = r.buy!.amount + r.buy!.fee
  data.as_of = '2025-02-10T16:00:00+08:00'
  Object.assign(data.coverage, { last_day: '2025-02-10', runs: 3 })
  data.rows[1] = { ...r, state: 'holding', reference_basis: 'qfq', source_reason: 'awaiting_exit', reason: '等待到期', sell: null, horizon: 1, exit_date: null, cash_after_exit: null,
    gross: null, fees: null, slippage: null, net: null, benchmark: null, excess: null }
  Object.assign(data.counts, { settled: 0, holding: 1 })
  data.account = { cash: 300000 - cost, open_cost: cost, reserved: 0, gross: 0, fees: 0, slippage: 0, net: 0,
    complete: true, matched: 0, benchmark_net: null, excess: null }
  return data
}

it('shows paid buy costs once and traces repeats to the still open position', async () => {
  const view = await page(holding())
  const banner = view.get('[data-testid=simulation]').text()
  expect(banner).toContain('暂无结算')
  expect(banner).toContain('本期 2 条提醒，其中新增 1 个信号、重复 1 条')
  expect(banner).toContain('最早计划于 2025-03-06 收盘退出')
  expect(banner).toContain('含前复权参考价')
  expect(view.get('[data-state=holding] .trace').text()).toContain('信号参考价使用前复权')
  expect(banner).toContain('持有 1 笔，买入已付佣金 29.98 元，滑点 49.95 元')
  expect(view.get('[data-state=repeat] .trace').text()).toContain('首次信号的账目（持有中）')
  expect(view.text()).toContain('（待填写）')
})

it('shows uncertain reserves separately and never presents missing settlements as zero profit', async () => {
  const data = sample()
  data.rows = [{ ...data.rows[0], state: 'unknown', source_reason: 'calendar_unknown', first: '2025-02-07', reserved: 100000, cash_before: 300000 }]
  Object.assign(data.counts, { settled: 0, unknown: 1, repeat: 0 })
  data.account = { cash: 200000, open_cost: 0, reserved: 100000, gross: 0, fees: 0, slippage: 0, net: 0,
    complete: false, matched: 0, benchmark_net: null, excess: null }
  const view = await page(data)
  expect(view.get('[data-testid=simulation]').text()).toContain('暂无结算')
  expect(view.text()).toContain('以下模拟金额均为暂计')
  await view.get('[data-filter=unknown]').trigger('click')
  expect(view.get('.entry').text()).toContain('暂留 100,000.00 元')
})

it('rejects omitted repeats, duplicate profits and cash, fee, or benchmark discrepancies', () => {
  for (const damage of [
    (x: Ledger) => x.rows.shift(), (x: Ledger) => x.rows[0].net = 50,
    (x: Ledger) => x.account.cash += .01, (x: Ledger) => x.rows[1].buy!.fee += .01,
    (x: Ledger) => x.account.excess = .01, (x: Ledger) => x.rows[1].event_id = 'other',
  ]) {
    const data = sample()
    damage(data)
    expect(() => readLedger(data)).toThrow()
  }
})

it('checks trading hours, T+20, repeat identity, fixed budget and completeness before showing cash', () => {
  for (const damage of [
    (x: Ledger) => x.rows[0].first = '2025-02-07',
    (x: Ledger) => x.rows[1].exit_date = x.rows[1].expected_exit = '2025-03-10',
    (x: Ledger) => x.rows[1].entry_date = '2025-02-05',
    (x: Ledger) => x.rows[1].expected_exit = '2025-03-05',
    (x: Ledger) => x.rows[1].horizon = 1,
    (x: Ledger) => x.as_of = '2025-03-07T08:00:00Z',
    (x: Ledger) => x.rows[1].cash_after_exit = 50000000,
    (x: Ledger) => Object.assign(x.rows[1], { cash_before: 100, cash_after_buy: -98979 }),
    (x: Ledger) => x.rules.notional = 100,
    (x: Ledger) => x.coverage.invalid_sources = 2,
    (x: Ledger) => x.coverage.incomplete_runs = 1,
    (x: Ledger) => x.rows[1].buy!.shares++,
  ]) {
    const data = sample()
    damage(data)
    expect(() => readLedger(data)).toThrow()
  }
  const beforeClose = sample()
  beforeClose.coverage.last_day = '2025-03-06'
  beforeClose.as_of = '2025-03-06T14:59:59+08:00'
  expect(() => readLedger(beforeClose)).toThrow()
  beforeClose.as_of = '2025-03-06T15:00:00+08:00'
  expect(readLedger(beforeClose)).toBe(beforeClose)
  const repeat = beforeClose.rows[0]
  repeat.trade_date = '2025-02-10'
  repeat.first = '2025-02-07'
  expect(() => readLedger(beforeClose)).toThrow()
})

it('replays same-day opening purchases before closing receipts, even when final balances agree', () => {
  const data = sample(), r = data.rows[1], cost = r.buy!.amount + r.buy!.fee
  const later: LedgerRow = {
    ...r, event_id: '510880:weekly_macd_golden_cross:2025-03-05', trade_date: '2025-03-05', first: '2025-03-05',
    source: '2025-03-05', run_id: 3, decision_id: 3, state: 'holding', horizon: 1, source_reason: 'awaiting_exit',
    reason: '等待到期', entry_date: '2025-03-06', expected_exit: '2025-04-02', exit_date: null,
    cash_before: r.cash_after_buy, cash_after_buy: 300000 - 2 * cost, cash_after_exit: null,
    sell: null, gross: null, fees: null, slippage: null, net: null, benchmark: null, excess: null,
  }
  data.rows.unshift(later)
  Object.assign(data.counts, { new: 2, holding: 1 })
  data.account.open_cost = cost
  data.account.cash -= cost
  r.cash_after_exit = data.account.cash
  expect(readLedger(data)).toBe(data)
  later.cash_before = r.cash_after_exit = 300000 + data.account.net
  later.cash_after_buy = data.account.cash
  expect(() => readLedger(data)).toThrow()
})

const buy = 'A1,2025-02-07,buy,510880,100,1.50,5,155,2025-02-07'
const sell = 'A2,2025-03-06,sell,510880,100,1.70,5,165,2025-03-07'
const csv = [fields, buy, sell].join('\n')

it('keeps actual net cash after fees separate, only counting fully settled positions', () => {
  const data = sample()
  expect(receipts(csv, data)).toMatchObject({ inferred: true, closed: 1, net: 10 })
  expect(receipts([fields + ',event_id', buy + ',' + event, sell + ',' + event].join('\n'), data))
    .toMatchObject({ inferred: false, net: 10 })
  expect(receipts(csv.replace('2025-03-07', ''), data).net).toBeNull()
  expect(receipts(csv.replace('2025-03-07', '2025-03-10'), data).net).toBeNull()
  expect(receipts(fields + '\n' + buy, data).net).toBeNull()
  expect(data.account.net).toBe(sample().account.net)
})

it('does not import same-day trades before opening or book premature settlement', () => {
  const early = { ...sample(), as_of: '2025-03-06T09:29:59+08:00' }
  const explicit = [fields + ',event_id', buy + ',' + event, sell + ',' + event].join('\n')
  expect(() => receipts(explicit, early)).toThrow()
  early.as_of = '2025-03-06T09:30:00+08:00'
  expect(receipts(explicit, early).net).toBeNull()
  early.as_of = '2025-03-07T08:00:00+08:00'
  expect(receipts(explicit, early).net).toBeNull()
  expect(receipts(explicit.replace('2025-03-07', '2025-03-06'), sample()).net).toBeNull()
})

it('rejects duplicate, private, invalid, unlinked or oversold records without echoing their contents', () => {
  for (const invalid of [
    csv.replace('A2', 'A1'), csv.replace('1.50', '-1.50'), csv.replace('1.50', 'NaN'),
    csv.replace('1.50', '1.75'), csv.replace('5,155', '-5,145'), csv.replace('2025-03-07', '2025-02-01'),
    csv.replace('510880', '510300'), csv.replace('2025-02-07', '2025-02-30'),
    csv + ',PRIVATE', [fields, sell, buy].join('\n'), [fields + ',event_id', buy + ',other'].join('\n'),
  ]) expect(() => receipts(invalid, sample())).toThrow(/^(?!.*PRIVATE)/)
})

it('reads the file locally and never accumulates it on repeated imports', async () => {
  const view = await page()
  const input = view.get('input[type=file]')
  Object.defineProperty(input.element, 'files', { value: [{ text: async () => csv, size: csv.length }] })
  for (let i = 0; i < 2; ++i) {
    await input.trigger('change')
    await flushPromises()
    expect(view.text()).toContain('实盘交割净盈亏 +10.00 元')
    expect(view.text()).toContain('请逐项核实')
    expect(view.text()).not.toContain('A1')
  }
  window.dispatchEvent(new Event('pagehide'))
  await flushPromises()
  expect(view.text()).not.toContain('实盘交割净盈亏 +10.00 元')
  expect(api).toHaveBeenCalledTimes(1)
})

it('invalidates file reads in progress when leaving the page', async () => {
  const view = await page(), input = view.get('input[type=file]')
  let finish!: (text: string) => void
  const pending = new Promise<string>(resolve => { finish = resolve })
  Object.defineProperty(input.element, 'files', { value: [{ text: () => pending, size: csv.length }] })
  await input.trigger('change')
  window.dispatchEvent(new Event('pagehide'))
  finish(csv)
  await flushPromises()
  expect(view.text()).toContain('尚无实盘盈亏')
})

const stamp = (time: string) => '2025-02-10T' + time + '+08:00'
const portfolio = '/market/portfolio', ledgerPath = '/research-library/ledger.json'
function snapshot(live = true) {
  const data = holding(), previous = '2025-02-07', today = '2025-02-10'
  data.as_of = stamp('10:00:00')
  data.coverage.last_day = previous
  const price = live ? .99 : 1.01, value = 99900 * price, floating = value - data.account.open_cost
  const sale = leg(price, true), after = sale.amount - sale.fee - data.account.open_cost
  const peak = data.account.cash + 99900 * 1.01, equity = data.account.cash + value
  const basis = live ? today : previous
  const valuation: Valuation = {
    as_of: data.as_of, mode: live ? 'live' : 'close', phase: 'trading', basis_day: basis, issues: [],
    refresh_at: live ? stamp('10:01:00') : data.as_of, expires_at: live ? stamp('10:01:45') : null,
    market_value: value, floating, equity, pnl: floating, liquidation_pnl: after,
    series: [{ day: previous, equity: peak }],
    maximum: { peak, peak_day: previous, trough: peak, trough_day: previous, amount: 0, ratio: 0 },
    drawdown: { peak, peak_day: previous, trough: equity, trough_day: basis, amount: peak - equity, ratio: (peak - equity) / peak },
    positions: [{
      event_id: event, alert: 'planned', remaining: 18, message: '距计划退出还有 18 个交易日',
      at: live ? stamp('09:59:45') : previous + 'T15:00:00+08:00',
      source: live ? 'tencent' : 'eod', run_id: live ? null : 2, outcome_uid: live ? null : 'o1',
      price, value, floating, liquidation_pnl: after,
    }],
  }
  return { ...data, valuation }
}

function clock() {
  vi.useFakeTimers({ toFake: ['Date', 'performance', 'setTimeout', 'clearTimeout'] })
  return vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
}

it('reconciles each open event, hypothetical sale, session, source timestamp and both drawdowns', () => {
  for (const live of [true, false]) {
    const data = snapshot(live)
    expect(readValuation(readLedger(data))).toBe(data.valuation)
  }
  for (const corrupt of [
    (v: Valuation) => { v.positions.length = 0 },
    (v: Valuation) => v.positions.push(v.positions[0]),
    (v: Valuation) => v.positions[0].at = stamp('09:58:00'),
    (v: Valuation) => v.positions[0].at = stamp('10:00:01'),
    (v: Valuation) => v.positions[0].remaining = 1,
    (v: Valuation) => v.positions[0].value! += .01,
    (v: Valuation) => v.positions[0].liquidation_pnl! += .01,
    (v: Valuation) => v.phase = 'lunch',
    (v: Valuation) => v.mode = 'close',
    (v: Valuation) => v.expires_at = null,
    (v: Valuation) => v.expires_at = stamp('10:01:46'),
    (v: Valuation) => v.market_value! += .01,
    (v: Valuation) => v.pnl! += .01,
    (v: Valuation) => v.liquidation_pnl! += .01,
    (v: Valuation) => v.drawdown!.amount += .01,
    (v: Valuation) => v.drawdown!.peak_day = null,
    (v: Valuation) => v.maximum!.ratio += .01,
    (v: Valuation) => v.series[0].equity = null,
  ]) {
    const data = snapshot()
    corrupt(data.valuation)
    expect(() => readValuation(data)).toThrow()
  }
})

it('compares live to prior close, links exits to original buys and preserves local receipts on polling', async () => {
  clock()
  const view = await page(snapshot(false))
  expect(view.get('[data-testid=valuation]').text()).toContain('前收盘参考，非盘中价')
  expect(view.get('[data-testid=position]').text()).toContain('同日高精度收盘价')
  const [cash] = view.findAll('.costs input')
  await cash.setValue('100')
  const input = view.get('input[type=file]')
  const contents = fields + '\n' + buy
  Object.defineProperty(input.element, 'files', { value: [{ text: async () => contents, size: contents.length }] })
  await input.trigger('change')
  await flushPromises()
  const latest = snapshot()
  vi.mocked(api).mockResolvedValueOnce(latest)
  await vi.advanceTimersByTimeAsync(0)
  expect(vi.mocked(api).mock.calls.map(a => a[0])).toEqual([ledgerPath, portfolio])
  expect(view.get('[data-testid=valuation]').text()).toContain('盘中估值')
  expect(view.get('[data-testid=valuation]').text()).toContain(gain(latest.valuation.liquidation_pnl!))
  expect(view.get('[data-testid=drawdown]').text()).toContain('1,998.00 元')
  expect(view.get('[data-testid=position]').text()).toContain('剩 18 个交易日')
  expect(view.get('[data-testid=position]').text()).toContain(gain(latest.valuation.floating!))
  expect(view.text()).toContain('持有 100 份')
  expect((cash.element as HTMLInputElement).value).toBe('100')
  await view.get('[data-testid=position] button').trigger('click')
  expect(view.findAll('.entry')).toHaveLength(1)
  expect(view.get('.entry[open]').text()).toContain(event)
  vi.mocked(api).mockRejectedValueOnce(new Error('offline'))
  await vi.advanceTimersByTimeAsync(60_000)
  expect(view.get('[role=alert]').text()).toContain('估值已失效')
  expect(view.find('[data-testid=valuation]').exists()).toBe(false)
  expect(view.text()).toContain('持有 100 份')
  expect(view.get('[data-testid=positions]').text()).toContain('2025-03-06')
})

it('keeps due reminders without price or equity and never fills a gap in the closing history', async () => {
  const data = snapshot(false), v = data.valuation
  data.rows[1].expected_exit = '2025-02-10'
  Object.assign(v.positions[0], { at: null, source: null, run_id: null, outcome_uid: null, price: null, value: null,
    floating: null, liquidation_pnl: null, alert: 'today', remaining: 0, message: '计划今天收盘退出' })
  Object.assign(v, { mode: 'unavailable', market_value: null, floating: null, equity: null, pnl: null, liquidation_pnl: null,
    maximum: null, drawdown: null, refresh_at: null })
  v.series[0].equity = null
  const view = await page(data)
  expect(view.get('[data-alert=today]').text()).toContain('今日到期')
  expect(view.get('[data-testid=position]').text()).toContain('暂无报价')
  expect(view.get('[data-testid=drawdown]').text()).toContain('暂不能计算')
  expect(view.get('.history').text()).toContain('缺少可用估值')
  expect(view.findAll('[data-testid=valuation] .pub-summary strong').map(el => el.text()))
    .toEqual(['待核对', '待核对', '待核对', '待核对'])
})

it.each([false, true])('expires single quotes even with incomplete account coverage (%s)', async incomplete => {
  clock()
  const data = snapshot()
  data.valuation.refresh_at = null
  if (incomplete) {
    data.coverage.incomplete_runs = 1
    data.account.complete = false
    Object.assign(data.valuation, { mode: 'unavailable', equity: null, market_value: null, floating: null, pnl: null,
      liquidation_pnl: null, drawdown: null, maximum: null })
    data.valuation.series[0].equity = null
  }
  const view = await page(data)
  expect(view.get('[data-testid=position]').text()).toContain('0.99 元')
  await vi.advanceTimersByTimeAsync(105_000)
  expect(view.get('[role=alert]').text()).toContain('盘中报价已过期')
  expect(view.get('[data-testid=position]').text()).toContain('暂无报价')
  expect(view.get('[data-testid=positions]').text()).toContain('2025-02-10 10:00:00')
  expect(view.get('[data-testid=positions]').text()).toContain('2025-03-06')
  expect(api).toHaveBeenCalledTimes(1)
})

it('recovers missing or invalid marks with bounded read-only retries, then stops on unmount', async () => {
  clock()
  const view = await page(holding())
  const data = snapshot(false)
  data.as_of = data.valuation.as_of = stamp('16:00:01')
  data.valuation.phase = 'closed'
  data.valuation.refresh_at = null
  const broken = structuredClone(data)
  broken.valuation.equity! += 50
  vi.mocked(api).mockResolvedValueOnce(broken).mockResolvedValueOnce(data)
  await vi.advanceTimersByTimeAsync(60_000)
  expect(view.get('[role=alert]').text()).toContain('估值未核平')
  expect(view.find('[data-testid=simulation]').exists()).toBe(true)
  await vi.advanceTimersByTimeAsync(60_000)
  expect(view.get('[data-testid=valuation]').text()).toContain('收盘参考')
  view.unmount()
  await vi.advanceTimersByTimeAsync(120_000)
  expect(vi.mocked(api).mock.calls.map(a => a[0])).toEqual([ledgerPath, ledgerPath, ledgerPath])
})

it('aborts a hidden request, checks the schedule on return and ignores a superseded response', async () => {
  const hidden = clock()
  const view = await page(snapshot(false))
  let finish!: (v: Ledger) => void
  vi.mocked(api).mockReturnValueOnce(new Promise<Ledger>(resolve => { finish = resolve }))
  await vi.advanceTimersByTimeAsync(0)
  const signal = vi.mocked(api).mock.calls[1][1]!.signal!
  hidden.mockReturnValue(true)
  document.dispatchEvent(new Event('visibilitychange'))
  expect(signal.aborted).toBe(true)
  await vi.advanceTimersByTimeAsync(180_000)
  expect(api).toHaveBeenCalledTimes(2)
  const lunch = snapshot(false)
  lunch.as_of = lunch.valuation.as_of = stamp('12:00:00')
  lunch.valuation.phase = 'lunch'
  lunch.valuation.refresh_at = stamp('13:00:00')
  vi.mocked(api).mockResolvedValueOnce(lunch)
  hidden.mockReturnValue(false)
  document.dispatchEvent(new Event('visibilitychange'))
  await flushPromises()
  finish(snapshot())
  await flushPromises()
  expect(view.get('[data-testid=valuation]').text()).toContain('午间休市')
  await vi.advanceTimersByTimeAsync(3_599_000)
  expect(vi.mocked(api).mock.calls.map(a => a[0])).toEqual([ledgerPath, portfolio, ledgerPath])
})

it('disables all quote and retry requests for the standalone report', async () => {
  clock()
  const marker = document.createElement('script')
  marker.id = 'positions'
  document.body.appendChild(marker)
  try {
    const view = await page(snapshot(false))
    expect(view.get('[data-testid=valuation]').text()).toContain('离线快照')
    await vi.advanceTimersByTimeAsync(120_000)
    expect(api).toHaveBeenCalledTimes(1)
  } finally { marker.remove() }
})

it('clears account data and redirects to login when authorization expires during a poll', async () => {
  clock()
  const replace = vi.fn()
  vi.mocked(useRouter).mockReturnValue({ replace } as unknown as ReturnType<typeof useRouter>)
  vi.mocked(useRoute).mockReturnValue({ fullPath: '/research/ledger' } as ReturnType<typeof useRoute>)
  const view = await page(snapshot(false))
  vi.mocked(api).mockRejectedValueOnce(Object.assign(new ApiError(401, 'login'), { status: 401 }))
  await vi.advanceTimersByTimeAsync(120_000)
  expect(setAuthed).toHaveBeenCalledWith(false)
  expect(replace).toHaveBeenCalledWith({ name: 'login', query: { redirect: '/research/ledger' } })
  expect(view.find('[data-testid=simulation]').exists()).toBe(false)
  expect(api).toHaveBeenCalledTimes(2)
})
