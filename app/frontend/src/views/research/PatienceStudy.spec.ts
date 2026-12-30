import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { protocol as parent } from './rebound'
import * as loader from './patience'
import { books, protocol, tiers, validate, type Book, type Period, type Report } from './patience'
import PatienceStudy from './PatienceStudy.vue'

const hash = 'a'.repeat(64)
const roots = (names: string) => Object.fromEntries(names.split(' ').map(k => [k, hash]))
const wallet = { cash: 300000, invested: 0, nav: 300000, receivable: 0, drawdown: 0, seal: hash }
const byBook = (make: (b: Book) => unknown) => Object.fromEntries(books.map(b => [b, make(b)]))
const moves = { exit: 0, wait: 0, reuse: 0, total: 0 }
const verdict = {
  ...moves, status: 'stop', stop: true, direction: 0, matched: 0, profit: 0, late: 0, promotion_allowed: false,
  sparse: true, above_random: false, above_simple: false, drawdown_flag: false,
}
const seed = 20261210

function fixture(gap = false): Report {
  function period(from: string, through: string) {
    const day = (n: number) => new Date(Date.parse(from) + n * 86400000).toISOString().slice(0, 10)
    const days: string[] = []
    for (let n = 0; day(n) <= through; n++) {
      if (n < 25 || day(n).endsWith('-09') || day(n) === through) days.push(day(n))
    }
    const dates = days.slice(1, 22), event = from + '/512400'
    const curve = [...Array(10).fill(0), ...Array(6).fill(-.03125), 0, ...Array(4).fill(.125)]
    if (gap) curve[13] = null
    const wait = 1 / .96875 - 1, tail = 1.125 / .96875 - 1, after = .125
    const second = { peak: 0, pace: 0, burst: null, recover: null, reach: null, observed: gap ? 2 : 5 }
    const events = [{
      event, etf: '512400', group: '09+32', name: '合成行业', admission: 'admitted', signal: from, entry: days[1],
      protocol: parent, origin: hash, seal: hash, codes: ['000002', '000001', '000003'], names: ['合成甲', '合成乙', '合成丙'],
      review: { eligible: 5, valid: 5, needed: 5, up: 2, down: 3, flat: 0, universe: hash, regime: 'fade',
        sector: -.01, sector_prices: [100, 99, 100, 99, 100, 99] },
      dates, asof: dates[10], peer_asof: dates[9], left: { low: 0, high: 0, width: 0 },
      right: { low: -.03125, high: 0, width: .03125 }, tight: false, floor: false, breadth: false,
      votes: 0, state: 'weak', ten: curve[10], losing: true, eligible: true, prefix: curve.slice(0, 11),
      later: { ...second, event, asof: dates[15], prior: hash, seal: hash, curve: curve.slice(0, 16), active: gap ? null : false },
      ...second, ...(!gap && { recover: 16, burst: 17, reach: 17, observed: 10 }),
      curve, complete: !gap, whole: .125, big: true, tail, bridge: 0, after, waiting: wait,
      red: gap ? null : true, clock: gap ? 'unknown' : 'open',
    }]
    const empty = {
      events: 0, eligible: 0, n: 0, months: 0, big: 0, wait: null, after: null, tail: null,
      wait_positive: 0, after_positive: 0, sparse: true,
    }
    const valid = { events: 1, n: 1, big: 1, wait, after, tail }
    const interval = { draws: 10000, defined: 8000, low: null, high: null }
    const test = {
      ...valid, eligible: 1, months: 1, sparse: true, wait_positive: 1, after_positive: 1,
      wait_interval: interval, after_interval: interval,
      clocks: ['pre', 'open', 'late', 'never', 'unknown'].map(clock => ({ clock, ...(clock === events[0].clock ? valid : empty) })),
      profile: curve.slice(11).map((v, i) => {
        const known = Number(!gap || i < 2), recovered = Number(!gap && i >= 5)
        return {
          extra: i, offset: i + 12, known, recovered, unrecovered: known - recovered, unknown: 1 - known,
          wait: v === null ? null : (1 + v) / .96875 - 1,
          remaining: v === null ? null : 1.125 / (1 + v) - 1,
        }
      }),
    }
    const masks = [{ by: 'exclude_group', value: '09+32' }, { by: 'exclude_year', value: from.slice(0, 4) }]
    const robustness = ['admitted', 'all'].flatMap(scope => masks.map(m => ({ scope, ...m, ...empty })))
    const omissions = masks.map(m => ({ ...m, R: 0, K: 0, W: 0, spread: 0, reuse: 0 }))
    const months = days.filter((d, i) => days[i + 1]?.slice(0, 7) !== d.slice(0, 7)).map(end => ({
      month: end.slice(0, 7), through: end, complete: end !== '2026-11-13', reference_end: 300000, active_end: 300000,
    }))
    const n = months.filter(m => m.complete).length
    const windows = Array.from({ length: n - 11 }, (_, i) => ({
      start: months[i].month, through: months[i + 11].through, factor: 12, initial_factor: 1, spread: 0,
      ...Object.fromEntries(books.flatMap(b => [
        [b + '_profit', 0], [b + '_paid', 300000], [b + '_gap', 60000], [b + '_nav', 0],
      ])),
    }))
    const blocks = [4, 2, 6]
    const economics = { active: 0, reference: 0, spread: 0, months: n, factor: n, initial_factor: 1, break_even: 0 }
    const costs = blocks.flatMap(block => [0, 100, 200, 300, 500, 1000, 2000, 100].map((monthly, i) => {
      const upfront = i === 7 ? 600 : 0, nominal = upfront + n * monthly
      return { block, monthly, upfront, nominal, future: nominal, edge: -nominal, profit: -nominal, low: -nominal, high: -nominal, wins: 0 }
    }))
    const matched = (prior: number, other: number) => ({
      net: 0, A_net: 0, fees: 0, A_fees: 0, actual: 0, matched: 0, unmatched: 0, matched_net: 0, matched_A_net: 0,
      prior, post: prior, A_prior: other, A_post: other, common_prior: Math.min(prior, other), common_post: Math.min(prior, other),
      overlap: Math.min(prior, other) / Math.max(prior, other),
      scaled_overnight: 0, scaled_intraday: 0, scaled_A_overnight: 0, scaled_A_intraday: 0,
      intervals: blocks.map(block => ({ block, low: 0, high: 0, defined: 10000 })),
    })
    const zero = { profit: 0, costs: 0, buys: 1, blocked: 0, retries: 0, open_lots: 0, drawdown: 0 }
    const mean = (amount: number) => amount / days.length / 300000
    const cases = Object.fromEntries(tiers.map(k => {
      const lag = Number(k === 'lag_all')
      const exit = (b: Book) => {
        if (b === 'K' || (gap && (b === 'S' || b === 'A'))) return 21
        return (['L', 'X', 'B'].includes(b) ? 12 : 17) + lag + Number(k === 'delay' && b === 'R')
      }
      const capital = (b: Book) => (exit(b) - 1 - lag) * 1000
      const stats = byBook(b => ({
        ...wallet, ...zero, gross_cash: 0, tax: 0, sells: 1, commission: 0, slippage: 0, stamp: 0, transfer: 0,
        days: days.length, paid: 0, gap: 0, drop: 0, mean_exposure: mean(capital(b)),
      }))
      const daily = byBook(b => days.map((day, i) => {
        const invested = i > lag && i < exit(b) ? 1000 : 0
        return { ...wallet, day, opening: 300000, previous: i ? hash : null, paid: 0, exposure: invested / 300000,
          invested, cash: 300000 - invested, positions: invested ? { '000002': [100, 10] } : {} }
      }))
      const slot_days = 20 - exit('R')
      return [k, {
        costs, windows, months, stats, daily: k === 'standard' ? daily : {}, economics,
        equal: byBook(b => matched(capital('R'), capital(b))), locked: matched(capital('W'), capital('K')),
        efficiency: byBook(b => ({ capital_days: capital(b), efficiency: 0 })),
        payouts: byBook(() => ({ full: 0, median_gap: 60000, preserve: 0 })),
        attribution: [{ ...moves, ...byBook(() => 0), event, group: '09+32', buys: 1, exits: 1, selected: true,
          original: true, released: days[exit('R') + 1], slot_days }],
        capacity: { ...moves, added: 0, filled: 0, lost: 0, freed: 1, slot_days, new_net: 0, displaced: 0,
          common: 0, late: 0, timing: 0, early_reuse: 0, universal: 0, red: 0, acceleration: 0 },
      }]
    }))
    const grid = ['standard', 'double', 'lag_all'].flatMap(k => [false, true].flatMap(reuse =>
      Array.from({ length: 10 }, (_, extra) => {
        const lag = Number(k === 'lag_all'), offset = extra + 12
        const sell = Math.min(offset + lag, 21), capital_days = (sell - lag - 1) * 1000
        return {
          ...zero, case: k, extra, offset, reuse, mean_exposure: mean(capital_days), admitted: 1, capital_days,
          freed: Number(reuse && sell < 20), slot_days: reuse ? Math.max(20 - sell, 0) : 0,
          efficiency: 0, spread: 0, increment: extra ? 0 : null,
        }
      })))
    return {
      from, through, sessions: days.length, events, admitted: 1, onsets: 1, cases, verdict, test, all_test: test,
      grid, robustness, omissions, forecast_root: hash, confirmation_root: hash,
      parent: roots('signal_root events predictions fills accounts confirmation second'),
      influence: [{ event, difference: 0, direct: 0, downstream: 0, profit: 0, versus: 0 }],
      random: { seed, paths: 999, unique: 1, median: 0, at_least: 999, target: 0, pool: 1, planned: 1,
        equal: 999, low: 0, high: 0, median_exposure: 0 },
    }
  }
  return JSON.parse(JSON.stringify({
    format: 'qp.patience.v1', protocol, historical: true, actual_expenses: false, promotion_allowed: false,
    forward_samples: 0, seed, initial: 300000, withdrawal: 30000, block: 4, draws: 10000, books,
    source: { rebound_protocol: parent, point_in_time: false,
      ...roots('rebound_digest trades_digest stock_digest etf_digest execution_digest industry_root') },
    table_roots: roots('signals events forecasts comparisons confirmations breadth diagnostics robustness legs matched accounts monthly daily trades issues holdings windows costs seats attribution random profile grid influence omissions locked'),
    bands: { recent: period('2024-03-01', '2026-11-13'), early: period('2020-01-02', '2022-10-31') },
    verdict: { ...verdict, early_direction: 0 },
  }))
}
afterEach(() => { vi.restoreAllMocks() })

it('separates recovery at the exit auction from a censored path with comparable endpoints', () => {
  validate(fixture())
  const r = fixture(true)
  validate(r)
  const t = r.bands.recent.test
  expect(t.n).toBe(1)
  expect(t.profile[2].unknown).toBe(1)
  expect(t.profile[2].wait).toBeNull()
  t.profile[5].recovered = 1
  expect(() => validate(r)).toThrow()
})

it('rejects shifted clocks, early releases, omitted paths, changed controls and inconsistent fees or payouts', () => {
  const edits: ((p: Period) => void)[] = [
    p => { p.events[0].clock = 'pre' },
    p => { p.events[0].red = false },
    p => { p.events[0].waiting = 0 },
    p => { p.events[0].later.asof = p.events[0].dates[16] },
    p => { p.test.clocks.reverse() },
    p => { p.test.wait_interval.defined = 9999 },
    p => { p.all_test.sparse = false },
    p => { p.test.profile.pop() },
    p => { p.parent.confirmation = 'b'.repeat(64) },
    p => { p.omissions[0].value = '09' },
    p => { p.robustness.pop() },
    p => { p.grid[5].costs = 1 },
    p => { p.grid[9].profit = 1 },
    p => { p.grid[18].increment = 1 },
    p => { p.grid.pop() },
    p => { p.cases.standard.attribution[0].released = p.events[0].dates[16] },
    p => { p.cases.delay.attribution[0].released = p.events[0].dates[17] },
    p => { p.cases.lag_all.attribution[0].exits = 0 },
    p => { p.cases.standard.attribution[0].slot_days++ },
    p => { p.cases.standard.attribution[0].wait++ },
    p => { p.cases.standard.capacity.filled++ },
    p => { p.cases.standard.capacity.displaced++ },
    p => { p.cases.adverse.stats.K.seal = 'b'.repeat(64) },
    p => { p.cases.standard.stats.R.tax++ },
    p => { p.cases.standard.stats.K.transfer++ },
    p => { p.cases.standard.locked.fees++ },
    p => { p.cases.lag_all.equal.K.matched++ },
    p => { p.cases.standard.efficiency.R.capital_days++ },
    p => { p.cases.double.efficiency.W.efficiency = 100 },
    p => { p.cases.standard.months[0].active_end++ },
    p => { p.cases.standard.costs[7].future++ },
    p => { p.cases.double.windows[0].R_gap++ },
    p => { p.cases.double.payouts.K.preserve++ },
    p => { p.influence[0].downstream++ },
    p => { p.random.planned = 0 },
    p => { p.verdict.stop = false },
  ]
  const original = fixture()
  for (const edit of edits) {
    const r = structuredClone(original)
    edit(r.bands.early)
    expect(() => validate(r), String(edit)).toThrow()
  }
})

it('requires the complete historical protocol and keeps promotion disabled', () => {
  const r = fixture()
  for (const patch of [
    { protocol: parent }, { forward_samples: 1 }, { actual_expenses: true }, { promotion_allowed: true },
    { source: { ...r.source, point_in_time: true } }, { table_roots: { ...r.table_roots, locked: '' } },
    { verdict: { ...r.verdict, early_direction: 1000 } },
  ]) expect(() => validate({ ...r, ...patch } as Report)).toThrow()
})

it('keeps future points, price bounds and P&L hidden until their step, and drops stale data after a failed load', async () => {
  vi.spyOn(loader, 'openPatience').mockResolvedValueOnce(fixture()).mockRejectedValue(new Error('bad file'))
  const w = mount(PatienceStudy)
  try {
    const choose = async () => {
      const input = w.get('input[type=file]')
      Object.defineProperty(input.element, 'files', { configurable: true, value: [new File(['x'], 'x.gz')] })
      await input.trigger('change')
      await flushPromises()
    }
    const button = (name: string) => w.findAll('button').find(b => b.text() === name)!
    const click = (name: string) => button(name).trigger('click')
    expect(w.text()).toContain('无需解压')
    await choose()
    expect(w.text()).toContain('停止本版盈利候选')
    expect(w.text()).toContain('全期并列')
    await w.get('[aria-label="多等 8 日"]').trigger('click')
    expect(w.text()).toContain('计划 t+20')
    await w.get('[aria-label="等待情景"]').setValue('lag_all')
    await click('修复时钟')
    await click('全部机会')
    expect(w.text()).toContain('含原先未获配')
    await click('逐次复查')
    expect(w.findAll('circle')).toHaveLength(11)
    expect(w.text()).not.toContain('12.50%')
    expect(w.text()).not.toContain('实际净差')
    expect(button('到期揭晓').attributes('disabled')).toBeDefined()
    expect(w.find('[data-testid=second]').exists()).toBe(false)
    await click('十五日确认')
    expect(w.findAll('circle')).toHaveLength(16)
    expect(w.text()).not.toContain('12.50%')
    expect(w.find('[data-testid=reveal]').exists()).toBe(false)
    await click('到期揭晓')
    expect(w.findAll('circle')).toHaveLength(21)
    expect(w.get('[data-testid=reveal]').text()).toContain('12.50%')
    expect(w.get('[data-testid=reveal]').text()).toContain('退出开盘首次修复')
    await w.get('input[type=checkbox]').setValue(false)
    expect(w.findAll('circle')).toHaveLength(11)
    await click('十五日确认')
    await click('早期反证')
    expect(w.findAll('circle')).toHaveLength(11)
    await click('名额复用')
    await w.get('.ls-jump').trigger('click')
    expect(w.find('[data-testid=reveal]').exists()).toBe(false)
    await click('账户比较')
    await w.get('[aria-label=对照账户]').setValue('X')
    expect(w.text()).toContain('R − X')
    expect(w.text()).toContain('W − K · 原名额')
    await click('开支与提款')
    await w.get('[aria-label=账本情景]').setValue('double')
    await w.get('[aria-label=个人开支]').setValue(7)
    expect(w.text()).toContain('-4,000.00')
    expect(w.text()).toContain('60,000.00 元')
    await choose()
    expect(w.get('[role=alert]').text()).toContain('文件核验失败')
    expect(w.find('nav').exists()).toBe(false)
  } finally {
    w.unmount()
  }
})

it('uses the same loader in the embedded offline report', async () => {
  const open = vi.spyOn(loader, 'openPatience').mockResolvedValue(fixture())
  const embedded = new File(['x'], 'synthetic.gz')
  const w = mount(PatienceStudy, { props: { embedded } })
  try {
    await flushPromises()
    expect(open).toHaveBeenCalledWith(embedded)
    expect(w.find('input[type=file]').exists()).toBe(false)
    expect(w.text()).toContain('等待时间')
    expect(w.text()).toContain('不足以证明未来能盈利')
    expect(w.text()).toContain('历史最高')
  } finally {
    w.unmount()
  }
})
