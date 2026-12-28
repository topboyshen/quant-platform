import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { protocol as parent } from './capture'
import * as loader from './rebound'
import { books, protocol, tiers, validate, type Report } from './rebound'
import ReboundStudy from './ReboundStudy.vue'

const hash = 'a'.repeat(64)
const wallet = { cash: 300000, invested: 0, nav: 300000, receivable: 0, drawdown: 0, seal: hash }
const byBook = (value: unknown) => Object.fromEntries(books.map(b => [b, value]))
const verdict = {
  status: 'stop', stop: true, direction: 0, matched: 0, profit: 0, exit: 0, wait: 0, positive_screen: false, promotion_allowed: false,
  sparse: true, above_random: false, above_simple: false, drawdown_flag: false,
}
const seed = 20261210

function fixture(): Report {
  function period(from: string, through: string) {
    const day = (n: number) => new Date(Date.parse(from) + n * 86400000).toISOString().slice(0, 10)
    const days = [...Array.from({ length: 40 }, (_, i) => day(i)), through]
    const curve = [...Array(10).fill(0), -.03125, -.03125, .03125, ...Array(8).fill(.125)]
    const scan = { peak: 0, pace: 0, burst: 12, recover: 12, reach: 13 }
    const event = day(0) + '/515220', dates = days.slice(1, 22)
    const remaining = 1.125 / .96875 - 1
    const events = [{
      event, etf: '515220', group: '06', name: '合成行业', admission: 'admitted', signal: day(0), entry: days[1],
      protocol, origin: hash, seal: hash, codes: ['000002', '000001', '000003'], names: ['合成甲', '合成乙', '合成丙'],
      review: { eligible: 5, valid: 5, needed: 5, up: 2, down: 3, flat: 0, universe: hash, regime: 'fade',
        sector: -.01, sector_prices: [100, 99, 100, 99, 100, 99] },
      dates, asof: dates[10], peer_asof: dates[9], left: { low: 0, high: 0, width: 0 },
      right: { low: -.03125, high: 0, width: .03125 }, tight: false, floor: false, breadth: false,
      votes: 0, state: 'weak', ten: curve[10], losing: true, eligible: true, prefix: curve.slice(0, 11),
      later: { ...scan, event, asof: dates[15], prior: hash, seal: hash, curve: curve.slice(0, 16), observed: 5, active: true },
      ...scan, curve, complete: true, observed: 10, whole: .125, big: true, tail: remaining, bridge: 0, after: 0,
    }]
    const empty = {
      events: 0, eligible: 0, n: 0, months: 0, kept: 0, hit: 0, big: 0, false_keep: 0, miss: 0, correct_exit: 0,
      precision: null, exit_rate: null, recall: null, base: null, lift: null, edge: null, sparse: true,
    }
    const blank = {
      events: 0, n: 0, big: 0, rate: null, complete: 0, tails: 0, tail: null, median: null, positive: 0,
      bridge: null, after: null, burst: 0, burst_n: 0, reached: 0, reached_n: 0, recovered: 0, recovered_n: 0,
      before: 0, before_entry: 0,
    }
    const weak = {
      events: 1, n: 1, big: 1, rate: 1, complete: 1, tails: 1, tail: remaining, median: remaining, positive: 1,
      bridge: 0, after: 0, burst: 1, burst_n: 1, reached: 1, reached_n: 1, recovered: 1, recovered_n: 1,
      before: 1, before_entry: 0,
    }
    const interval = { coil: 0, weak: 1, draws: 10000, defined: 0, low: null, high: null }
    const test = {
      ...empty, events: 1, eligible: 1, n: 1, big: 1, miss: 1, months: 1, base: 1, exit_rate: 1, recall: 0,
      prior_complete: 1, prior_big: 1, losing: 1, ten_unknown: 0, unrated: 0, probability: null,
      groups: { weak, coil: blank, clear: blank, unknown: blank }, scores: [weak, blank, blank, blank],
      stages: { fast: weak, slow: blank, incomplete: blank }, rate_interval: interval, tail_interval: interval,
      profile: curve.slice(11).flatMap((mean, i) => [
        { day: 11 + i, state: 'coil', n: 0, mean: null, burst: 0, recover: 0, reach: 0 },
        { day: 11 + i, state: 'weak', n: 1, mean, burst: Number(i >= 1), recover: Number(i >= 1), reach: Number(i >= 2) },
      ]),
    }
    const robustness = ['admitted', 'all'].flatMap(scope => [
      ['exclude_group', '06'], ['exclude_year', from.slice(0, 4)],
    ].map(([by, value]) => ({ scope, by, value, ...empty })))
    const months = Array.from({ length: 12 }, (_, i) => ({
      month: day(i * 31).slice(0, 7), through: day(i * 31 + 26), complete: true, reference_end: 300000, active_end: 300000,
    }))
    const windows = [{
      start: months[0].month, through: months[11].through, factor: 12, initial_factor: 1, spread: 0,
      ...Object.fromEntries(books.flatMap(b => [
        [b + '_profit', 0], [b + '_paid', 300000], [b + '_gap', 60000], [b + '_nav', 0],
      ])),
    }]
    const stats = byBook({
      ...wallet, profit: 0, gross_cash: 0, tax: 0, buys: 0, sells: 0, retries: 0, blocked: 0,
      costs: 0, commission: 0, slippage: 0, stamp: 0, transfer: 0, days: days.length, paid: 0,
      open_lots: 0, gap: 0, drop: 0, mean_exposure: 0,
    })
    stats.B = { ...stats.B as object, buys: 1, sells: 1 }
    const daily = byBook(days.map((day, i) => ({
      ...wallet, day, opening: 300000, previous: i ? hash : null, paid: 0, exposure: 0, positions: {},
    })))
    const blocks = [4, 2, 6]
    const equal = byBook({
      net: 0, A_net: 0, fees: 0, A_fees: 0, actual: 0, matched: 0, unmatched: 0, matched_net: 0, matched_A_net: 0,
      prior: 0, post: 0, A_prior: 0, A_post: 0, common_prior: 0, common_post: 0, overlap: null,
      scaled_overnight: 0, scaled_intraday: 0, scaled_A_overnight: 0, scaled_A_intraday: 0,
      intervals: blocks.map(block => ({ block, low: 0, high: 0, defined: 10000 })),
    })
    const economics = { active: 0, reference: 0, spread: 0, months: 12, factor: 12, initial_factor: 1, break_even: 0 }
    const costs = blocks.flatMap(block => [0, 100, 200, 300, 500, 1000, 2000, 100].map((monthly, i) => {
      const upfront = i === 7 ? 600 : 0, nominal = upfront + 12 * monthly
      return { block, monthly, upfront, nominal, future: nominal, edge: -nominal, profit: -nominal, low: -nominal, high: -nominal, wins: 0 }
    }))
    const amounts = { ...byBook(0), total: 0, wait: 0, exit: 0 }
    const payouts = byBook({ full: 0, median_gap: 60000, preserve: 0 })
    const cases = Object.fromEntries(tiers.map(k => [k, {
      costs, windows, months, stats, daily: k === 'standard' ? daily : {}, economics, equal, payouts,
      attribution: [{ ...amounts, state: 'weak', big: true, event, group: '06', buys: 1, exits: 1 }],
      breakdown: Object.keys(loader.states).flatMap(state => [true, false, null].map(big => ({
        ...amounts, state, big, n: Number(state === 'weak' && big),
      }))),
    }]))
    const roots = (n: number) => Object.fromEntries(Array.from({ length: n }, (_, i) => [String(i), hash]))
    return {
      from, through, sessions: days.length, events, admitted: 1, onsets: 1, cases, verdict, test, all_test: test,
      robustness, forecast_root: hash, confirmation_root: hash, parent: roots(6),
      influence: [{ event, state: 'weak', difference: 0, direct: 0, downstream: 0, profit: 0, versus: 0 }],
      random: {
        seed, paths: 999, unique: 1, median: 0, at_least: 999, target: 0, pool: 1, planned: 0,
        equal: 999, low: 0, high: 0, median_exposure: 0,
      },
    }
  }
  return JSON.parse(JSON.stringify({
    format: 'qp.rebound.v1', protocol, historical: true, actual_expenses: false, promotion_allowed: false,
    forward_samples: 0, seed, initial: 300000, withdrawal: 30000, block: 4, draws: 10000, books,
    source: { capture_digest: hash, capture_protocol: parent, trades_digest: hash },
    table_roots: Object.fromEntries(Array.from({ length: 24 }, (_, i) => [String(i), hash])),
    bands: { recent: period('2024-03-01', '2026-11-13'), early: period('2020-01-02', '2022-10-31') },
    verdict: { ...verdict, early_direction: 0 },
  }))
}
afterEach(() => { vi.restoreAllMocks() })

it('checks both cutoffs, classification, random pool, account bridges and safety flags', () => {
  validate(fixture())
  const corrupt: ((p: Report['bands']['recent']) => unknown)[] = [
    p => p.events[0].prefix.push(.1), p => p.events[0].review.valid--,
    p => p.events[0].tight = true, p => p.events[0].floor = true, p => p.events[0].votes = 1,
    p => p.events[0].later.active = false, p => p.events[0].later.curve.push(.1),
    p => p.events[0].burst = 11, p => p.events[0].after = .125, p => p.events[0].big = false,
    p => p.test.miss--, p => p.test.recall = null, p => p.test.rate_interval.high = .3,
    p => p.test.profile[0].burst++, p => p.test.stages.fast.before_entry++, p => p.robustness.pop(),
    p => p.random.planned++, p => p.influence[0].downstream++, p => p.cases.delay.stats.C.seal = 'b'.repeat(64),
    p => p.cases.standard.attribution[0].total++, p => p.cases.adverse.breakdown.pop(),
    p => p.cases.lag_all.costs[0].edge++, p => p.verdict.stop = false,
  ]
  for (const damage of corrupt) {
    const report = fixture()
    damage(report.bands.recent)
    expect(() => validate(report), String(damage)).toThrow()
  }
})

it('censors the first-hit clock at a gap without erasing a known endpoint', () => {
  const p = fixture().bands.recent, e = p.events[0]
  e.curve[11] = e.later.curve[11] = e.bridge = e.tail = null
  e.later.active = null
  e.complete = false
  for (const x of [e, e.later]) {
    x.observed = 0
    x.recover = x.burst = x.reach = null
  }
  const days = p.cases.standard.daily.B.map(d => d.day)
  loader.validateEvent(e, days)
  e.later.active = false
  expect(() => loader.validateEvent(e, days)).toThrow()
})

it('shows only the available opening prefix, resets outcomes and removes stale results on a bad reimport', async () => {
  vi.spyOn(loader, 'openRebound').mockResolvedValueOnce(fixture()).mockRejectedValue(new Error('bad file'))
  const w = mount(ReboundStudy)
  try {
    const choose = async () => {
      const input = w.get('input[type=file]')
      Object.defineProperty(input.element, 'files', { configurable: true, value: [new File(['x'], 'x.gz')] })
      await input.trigger('change')
      await flushPromises()
    }
    const click = (name: string) => w.findAll('button').find(b => b.text() === name)!.trigger('click')
    expect(w.text()).toContain('无需解压')
    await choose()
    expect(w.text()).toContain('停止本版盈利候选')
    await click('蓄势与加速')
    await click('触及 10%')
    await click('逐次复查')
    expect(w.findAll('circle')).toHaveLength(11)
    expect(w.find('[data-testid=second]').exists()).toBe(false)
    await click('十五日确认')
    expect(w.findAll('circle')).toHaveLength(16)
    expect(w.find('[data-testid=reveal]').exists()).toBe(false)
    await click('到期揭晓')
    expect(w.findAll('circle')).toHaveLength(21)
    expect(w.get('[data-testid=reveal]').text()).toContain('12.50%')
    await click('早期反证')
    expect(w.findAll('circle')).toHaveLength(11)
    await click('资金归因')
    await w.get('.ls-jump').trigger('click')
    expect(w.find('[data-testid=reveal]').exists()).toBe(false)
    await click('账户比较')
    expect(w.findAll('[aria-label="九账户标准费用比较"] tbody tr')).toHaveLength(9)
    await click('开支与提款')
    await w.get('[aria-label=个人开支]').setValue(1)
    expect(w.text()).toContain('-1,200.00')
    await choose()
    expect(w.get('[role=alert]').text()).toContain('文件核验失败')
    expect(w.find('nav').exists()).toBe(false)
  } finally {
    w.unmount()
  }
})

it('opens embedded files without a picker', async () => {
  const open = vi.spyOn(loader, 'openRebound').mockResolvedValue(fixture())
  const embedded = new File(['x'], 'synthetic.gz')
  const w = mount(ReboundStudy, { props: { embedded } })
  try {
    await flushPromises()
    expect(open).toHaveBeenCalledWith(embedded)
    expect(w.find('input[type=file]').exists()).toBe(false)
    expect(w.text()).toContain('三项条件')
    expect(w.text()).toContain('识别结果')
  } finally {
    w.unmount()
  }
})
