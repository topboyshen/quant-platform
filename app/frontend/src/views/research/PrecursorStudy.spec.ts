import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { protocol as parent } from './restart'
import * as loader from './precursor'
import { books, protocol, tiers, validate, type Report } from './precursor'
import PrecursorStudy from './PrecursorStudy.vue'

const hash = 'a'.repeat(64)
const wallet = { cash: 300000, invested: 0, nav: 300000, receivable: 0, drawdown: 0, seal: hash }
const byBook = (value: unknown) => Object.fromEntries(books.map(b => [b, value]))
const verdict = { status: 'stop', stop: true, direction: 0, matched: 0, promotion_allowed: false }
const seed = 20261210

function fixture(): Report {
  function period(from: string, through: string) {
    const day = (n: number) => new Date(Date.parse(from) + n * 86400000).toISOString().slice(0, 10)
    const days = [...Array.from({ length: 28 }, (_, i) => day(i)), through]
    function opportunity(i: number, trigger: boolean, confirmed: boolean | null) {
      const bucket = confirmed === null ? 'unknown' : trigger ? (confirmed ? 'tp' : 'fp') : (confirmed ? 'fn' : 'tn')
      const pullOrders = books.filter(b => b === 'I' || b === 'R' || (b === 'S' ? confirmed : trigger))
      return {
        event: day(i) + '/515220', etf: '515220', group: '06', name: '合成行业',
        admission: 'admitted', signal: day(i), entry: day(i + 1), review: day(i + 5), check: day(i + 10),
        start: day(i + 6), late: day(i + 11), end: day(i + 21), protocol, origin: hash, seal: hash, regime: 'split',
        universe: hash, confirmation_seal: hash, peer_day: .01, up4: 2, up5: trigger ? 4 : 2, improving: trigger,
        second: confirmed === null ? 'unknown' : confirmed ? 'continue' : 'split', sector: .02, market: .01,
        amounts: [10, 10, 10, 10, 13], volume_ratio: 1.3, valid: 6, eligible: 7, needed: 6,
        pulls: 1, kind: 'partial', confirmed, candidate: true, trigger, bucket, relative: .04, whole_relative: .02,
        peer_return: .01, sector_return: .01, market_return: .01, whole_peer: -.01, whole_sector: .02, whole_market: .01,
        seats: ['000001', '000002', '000003'].map((code, j) => ({
          code, name: '合成股' + j, pullback: !j, first: j ? .01 : -.02,
          prices: [100, 99, 98, 96, j ? 101 : 95, j ? 101 : 98], day: j ? 0 : 98 / 95 - 1, leader: !j,
          orders: j ? [] : pullOrders, relative: .04, change: .05, whole: .01, whole_relative: .02,
          net: null, by_book: byBook(null),
        })),
      }
    }
    const events = [opportunity(0, true, true), opportunity(1, false, false), opportunity(2, true, null)]
    const breakdown = ['tp', 'fp', 'fn', 'tn', 'unknown'].map(bucket => ({
      bucket, events: events.filter(e => e.bucket === bucket).length,
      P: 0, I: 0, S: 0, selection: 0, timing: 0, total: 0,
    }))
    const group = {
      candidates: 3, unknown: 1, positive: 1, negative: 1, tp: 1, fp: 0, fn: 0, tn: 1,
      yes: 1, no: 0, precision: 1, recall: 1, base_rate: .5, gap: 1, paired_days: [], sparse: true,
    }
    const empty = {
      ...group, candidates: 0, unknown: 0, positive: 0, negative: 0, tp: 0, tn: 0,
      yes: null, no: null, precision: null, recall: null, base_rate: null, gap: null,
    }
    const test = { ...group, low: null, high: null, defined: 8500 }
    const robustness = ['admitted', 'all'].flatMap(scope => [
      ['regime', 'split'], ['regime', 'fade'], ['kind', 'partial'], ['kind', 'all'], ['kind', 'incomplete'],
      ['exclude_group', '06'], ['exclude_year', from.slice(0, 4)],
    ].map(([by, value]) => ({ scope, by, value, ...(['split', 'partial'].includes(value) ? group : empty) })))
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
    const attribution = events.map(e => ({ ...byBook(0), event: e.event, group: e.group, selection: 0, timing: 0, total: 0 }))
    const payouts = byBook({ full: 0, median_gap: 60000, preserve: 0 })
    const cases = Object.fromEntries(tiers.map(k => [k, {
      costs, windows, months, stats, daily: k === 'standard' ? daily : {}, economics, equal, payouts, attribution,
    }]))
    return {
      from, through, sessions: days.length, events, admitted: 3, onsets: 3, breakdown, cases, verdict,
      test, all_test: test, robustness,
      random: { seed, paths: 999, unique: 2, median: 0, at_least: 999, target: 0, pool: 3, planned: 2 },
    }
  }
  return JSON.parse(JSON.stringify({
    format: 'qp.precursor.v1', protocol, historical: true, actual_expenses: false, promotion_allowed: false,
    forward_samples: 0, seed, initial: 300000, withdrawal: 30000, block: 4, draws: 10000, books,
    source: { restart_digest: hash, restart_protocol: parent, trades_digest: hash },
    bands: { recent: period('2024-03-01', '2026-11-13'), early: period('2020-01-02', '2022-10-31') },
    verdict: { ...verdict, early_direction: 0 },
  }))
}

afterEach(() => { vi.restoreAllMocks() })

it('rejects date leaks, wrong breadth, hindsight orders and inconsistent cash flows', () => {
  validate(fixture())
  const changes: ((r: Report) => unknown)[] = [
    r => r.protocol = parent,
    r => r.source.trades_digest = '',
    r => r.bands.recent.events[0].start = '2024-03-11',
    r => r.bands.recent.events[0].seal = '',
    r => r.bands.recent.events[1].up5++,
    r => r.bands.early.events[0].confirmed = false,
    r => r.bands.early.events[0].seats[0].prices.pop(),
    r => r.bands.early.events[0].seats[0].prices[4] = 98,
    r => r.bands.early.events[0].amounts.pop(),
    r => r.bands.early.events[0].peer_day = .08,
    r => r.bands.early.events[0].seats[0].orders.pop(),
    r => r.bands.recent.events[1].seats[0].orders.push('P'),
    r => r.bands.recent.events[2].seats[0].orders.push('S'),
    r => r.bands.recent.events[0].seats[0].change = 0,
    r => r.bands.recent.events[0].seats[0].whole_relative = 0,
    r => r.bands.early.events[0].seats[0].net = Infinity,
    r => r.bands.recent.test.gap = -.08,
    r => r.bands.recent.test.fp++,
    r => r.bands.recent.test.recall = .2,
    r => r.bands.recent.test.unknown--,
    r => r.bands.recent.breakdown[2].selection++,
    r => r.bands.recent.robustness[0].positive++,
    r => r.bands.recent.random.planned++,
    r => r.bands.early.cases.standard.daily.P[1].nav++,
    r => r.bands.early.cases.adverse.attribution[0].selection = 1,
    r => r.bands.early.cases.delay.equal.I.matched = 10,
    r => r.bands.recent.cases.lag_all.payouts.P.full++,
    r => r.bands.recent.cases.double.costs[3].edge = NaN,
    r => r.bands.recent.cases.standard.windows[0].I_paid--,
    r => r.verdict.status = 'insufficient',
  ]
  for (const change of changes) {
    const r = fixture()
    change(r)
    expect(() => validate(r)).toThrow()
  }
})

it('hides outcomes on each change, switches cost scenarios and clears old data after rejection', async () => {
  vi.spyOn(loader, 'openPrecursor').mockResolvedValueOnce(fixture()).mockRejectedValue(new Error('bad file'))
  const w = mount(PrecursorStudy)
  try {
    const choose = async () => {
      const input = w.get('input[type=file]')
      Object.defineProperty(input.element, 'files', { configurable: true, value: [new File(['x'], 'x.gz')] })
      await input.trigger('change')
      await flushPromises()
    }
    const click = (name: string) => w.findAll('button').find(b => b.text() === name)!.trigger('click')
    const reveal = () => w.get('[data-testid=reveal]').trigger('click')
    const hidden = () => expect(w.find('[data-testid=outcomes]').exists()).toBe(false)
    expect(w.text()).toContain('无需解压')
    await choose()
    expect(w.text()).toContain('停止本版盈利候选')
    expect(w.text()).toContain('样本稀疏')
    await click('事件复查')
    hidden()
    expect(w.text()).toContain('合成股0')
    expect(w.text()).not.toContain('2024-03-11')
    expect(w.text()).not.toContain('净盈亏')
    expect(w.text()).not.toContain('命中')
    expect(w.text()).not.toContain('等修复')
    expect(w.text()).toContain('P 计划买入')
    await reveal()
    expect(w.get('[data-testid=outcomes]').text()).toContain('2024-03-11 · 第 10 日确认修复 · 命中')
    expect(w.get('[data-testid=outcomes]').text()).toContain('无计划')
    expect(w.get('[data-testid=outcomes]').text()).toContain('未买入')
    await click('下一次')
    hidden()
    await reveal()
    expect(w.get('[data-testid=outcomes]').text()).toContain('正确排除')
    await click('下一次')
    hidden()
    await reveal()
    expect(w.get('[data-testid=outcomes]').text()).toContain('状态未知')
    await click('全部机会')
    hidden()
    await reveal()
    await click('早期反证')
    hidden()
    await reveal()
    await click('账户比较')
    await w.get('select[aria-label="对照账户"]').setValue('S')
    expect(w.text()).toContain('P − S')
    expect(w.get('[data-testid=fee-bridge]').text()).toContain('没有共同本金')
    expect(w.get('[data-testid=fee-bridge]').text()).toContain('S 为 0.00 元')
    await w.get('input[type=range]').setValue('0')
    expect(w.get('input[type=range]').attributes('aria-valuetext')).toBe('2020-01-02')
    await click('开支与提款')
    await w.get('select[aria-label="账本情景"]').setValue('adverse')
    await w.get('select[aria-label="个人开支"]').setValue('7')
    expect(w.text()).toContain('-1,800.00 元')
    expect(w.text()).toContain('60,000.00 元')
    await click('事件复查')
    hidden()
    await choose()
    expect(w.get('[role=alert]').text()).toContain('核验失败')
    expect(w.find('.ls-banner').exists()).toBe(false)
  } finally {
    w.unmount()
  }
})

it('uses an embedded file without offering a file picker', async () => {
  const open = vi.spyOn(loader, 'openPrecursor').mockResolvedValue(fixture())
  const embedded = new File(['x'], 'synthetic.gz')
  const w = mount(PrecursorStudy, { props: { embedded } })
  try {
    await flushPromises()
    expect(open).toHaveBeenCalledWith(embedded)
    expect(w.find('input[type=file]').exists()).toBe(false)
    expect(w.text()).toContain('行业分歧')
    expect(w.text()).toContain('基础修复率 50.00%')
    expect(w.text()).toContain('1 次第 10 日状态未知')
  } finally {
    w.unmount()
  }
})
