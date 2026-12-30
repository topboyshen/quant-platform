import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { protocol as parent } from './relay'
import * as loader from './horizon'
import { books, protocol, tiers, validate, type Report } from './horizon'
import HorizonStudy from './HorizonStudy.vue'

const hash = 'a'.repeat(64)
const wallet = { cash: 300000, invested: 0, nav: 300000, receivable: 0, drawdown: 0, seal: hash }
const byBook = (value: unknown) => Object.fromEntries(books.map(b => [b, value]))
const delta = { total: 0, exit: 0, reuse: 0, ten: 0 }
const verdict = { status: 'stop', stop: true, direction: 0, matched: 0, profit: 0, exit: 0, reuse: 0, promotion_allowed: false }
const seed = 20261210

function fixture(): Report {
  function period(from: string, through: string) {
    const day = (n: number) => new Date(Date.parse(from) + n * 86400000).toISOString().slice(0, 10)
    const days = [...Array.from({ length: 40 }, (_, i) => day(i)), through]
    const segments = [.02, .01, -.03, 0], cumulative = [.02, .0302, -.000706, -.000706]
    function opportunity(i: number) {
      const complete = i === 0, blank = [null, null, null, null]
      return {
        event: day(i) + '/515220', etf: '515220', group: '06', name: '合成行业',
        admission: i === 14 ? 'overlap' : 'admitted', signal: day(i), entry: days[i + 1],
        protocol, origin: hash, seal: hash, eligible: 8,
        codes: ['000001', '000002', '000003'], names: ['合成甲', '合成乙', '合成丙'],
        first: complete ? 5 : null, confirmed: complete ? 10 : null,
        reviews: [5, 10, 15].filter(t => i + t < days.length).map(offset => {
          const weak = complete && offset < 15
          return {
            offset, asof: days[i + offset], regime: weak ? 'fade' : 'continue', sector: weak ? -.01 : .03,
            trigger: weak && offset === 10, eligible: 5, valid: 5, needed: 5, universe: hash,
            up: weak ? 2 : 3, down: weak ? 3 : 2, flat: 0,
          }
        }),
        dates: [1, 6, 11, 16, 21].map(t => days[i + t] ?? null),
        segments: complete ? segments : blank, cumulative: complete ? cumulative : blank,
        tail: complete ? -.03 : null, first_tail: complete ? -.0203 : null, sector_tail: complete ? -.015 : null,
      }
    }
    const events = [opportunity(0), opportunity(14), opportunity(37)]
    const interval = { draws: 10000, defined: 7500, low: null, high: null }
    const empty = { events: 0, triggered: 0, n: 0, wins: 0, mean: null, sparse: true }
    const one = { events: 1, triggered: 1, n: 1, wins: 1, mean: -.03, sparse: true }
    const test = {
      ...interval, ...one, events: 2, median: -.03, months: 1, first_n: 1, first_mean: -.0203, first_wins: 1,
      curve: segments.map((v, i) => ({
        ...interval, offset: (i + 1) * 5, n: 1, mean: v, median: v, wins: Number(v > 0), cumulative: cumulative[i],
      })),
    }
    const robustness = ['admitted', 'all'].flatMap(scope => [
      ['first', 'yes'], ['first', 'no'], ['exclude_group', '06'], ['exclude_year', from.slice(0, 4)],
    ].map(([by, value]) => ({
      scope, by, value,
      ...(value === 'yes' ? one : value === 'no' ? { ...empty, events: scope === 'all' ? 2 : 1 } : empty),
    })))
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
    stats.R = { ...stats.R as object, buys: 1, sells: 1 }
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
    const capacity = { ...delta, added: 1, filled: 0, lost: 0, freed: 1, new_net: 0, displaced: 0, common: 0 }
    const payouts = byBook({ full: 0, median_gap: 60000, preserve: 0 })
    const cases = Object.fromEntries(tiers.map(k => [k, {
      capacity, costs, windows, months, stats, daily: k === 'standard' ? daily : {}, economics, equal, payouts,
      attribution: events.map((e, j) => ({
        ...byBook(0), ...delta, event: e.event, group: e.group,
        original: j !== 1, selected: true, ten_selected: j !== 1,
        buys: Number(j === 0), exits: Number(j === 0),
        released: j === 0 ? day(k === 'delay' || k === 'lag_all' ? 13 : 12) : null,
      })),
    }]))
    return {
      from, through, sessions: days.length, events, admitted: 2, onsets: 3, cases, verdict,
      test, all_test: { ...test, events: 3 }, robustness,
      random: { seed, paths: 999, unique: 2, median: 0, at_least: 999, target: 0, pool: 2, planned: 1 },
    }
  }
  return JSON.parse(JSON.stringify({
    format: 'qp.horizon.v1', protocol, historical: true, actual_expenses: false, promotion_allowed: false,
    forward_samples: 0, seed, initial: 300000, withdrawal: 30000, block: 4, draws: 10000, books,
    source: { relay_digest: hash, relay_protocol: parent, trades_digest: hash },
    bands: { recent: period('2024-03-01', '2026-11-13'), early: period('2020-01-02', '2022-10-31') },
    verdict: { ...verdict, early_direction: 0 },
  }))
}

afterEach(() => { vi.restoreAllMocks() })

it('rebuilds consecutive fades, complete cohorts, release calendars, account and cost bridges', () => {
  validate(fixture())
  const changes: ((r: Report) => unknown)[] = [
    r => r.protocol = parent,
    r => r.source.trades_digest = '',
    r => r.bands.recent.events[0].reviews[0].asof = '2024-03-07',
    r => r.bands.recent.events[0].reviews[0].down--,
    r => r.bands.recent.events[0].reviews[0].sector = .01,
    r => r.bands.recent.events[0].reviews[0].needed--,
    r => r.bands.recent.events[0].reviews[0].trigger = true,
    r => r.bands.early.events[0].reviews[1].trigger = false,
    r => r.bands.early.events[0].first = 10,
    r => r.bands.early.events[0].confirmed = 15,
    r => r.bands.early.events[1].tail = 0,
    r => r.bands.early.events[2].dates[2] = '2021-01-06',
    r => r.bands.early.events[2].segments[2] = 0,
    r => r.bands.recent.test.curve[2].cumulative = 0,
    r => r.bands.recent.test.curve[2].wins++,
    r => r.bands.recent.test.curve[2].defined = 9500,
    r => r.bands.recent.test.first_mean = .02,
    r => r.bands.recent.all_test.n++,
    r => r.bands.recent.robustness.pop(),
    r => r.bands.early.random.planned = 0,
    r => r.bands.early.cases.standard.daily.R[1].nav++,
    r => r.bands.early.cases.standard.attribution[0].released = '2020-01-13',
    r => r.bands.early.cases.delay.attribution[0].released = '2020-01-14',
    r => r.bands.early.cases.lag_all.attribution[0].released = '2020-01-14',
    r => r.bands.early.cases.standard.attribution[0].released = '2020-01-18',
    r => r.bands.recent.cases.standard.attribution[0].exits = 0,
    r => r.bands.early.cases.standard.attribution[1].original = true,
    r => r.bands.recent.cases.double.attribution[0].reuse = 20,
    r => r.bands.recent.cases.adverse.capacity.new_net = 20,
    r => r.bands.early.cases.standard.capacity.filled++,
    r => r.bands.recent.cases.delay.equal.K.matched = 10,
    r => r.bands.recent.cases.lag_all.payouts.R.full++,
    r => r.bands.early.cases.adverse.costs[3].edge = NaN,
    r => r.bands.recent.cases.standard.windows[0].K_paid--,
    r => r.verdict.status = 'insufficient',
  ]
  for (const change of changes) {
    const r = fixture()
    change(r)
    expect(() => validate(r), String(change)).toThrow()
  }
})

it('shows only the chosen close, resets outcomes and removes stale results on a bad reimport', async () => {
  vi.spyOn(loader, 'openHorizon').mockResolvedValueOnce(fixture()).mockRejectedValue(new Error('bad file'))
  const w = mount(HorizonStudy)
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
    expect(w.text()).toContain('共同完整样本 1 / 2')
    await click('持有 5 日')
    expect(w.get('[data-testid=fixed]').text()).toContain('F · 净盈亏')
    await click('事件复查')
    hidden()
    expect(w.text()).toContain('2024-03-06')
    expect(w.text()).not.toContain('2024-03-11')
    expect(w.text()).not.toContain('净盈亏')
    expect(w.text()).not.toContain('行业延续')
    await click('第 10 日收盘')
    expect(w.text()).toContain('第 10 日首次连续退潮')
    expect(w.text()).not.toContain('行业延续')
    await reveal()
    expect(w.get('[data-testid=outcomes]').text()).toContain('原三席 -3.00%')
    expect(w.get('[data-testid=outcomes]').text()).toContain('2024-03-13 起可复用名额')
    await click('第 15 日收盘')
    hidden()
    expect(w.get('[data-testid=reviews]').text()).toContain('行业延续')
    await reveal()
    await click('下一次')
    hidden()
    expect(w.text()).toContain('历史区间未覆盖首次复查日期')
    await reveal()
    expect(w.get('[data-testid=outcomes]').text()).toContain('未到期')
    await click('资金复用')
    expect(w.text()).toContain('新增获配1 次')
    await click('2024-03-15 合成行业')
    hidden()
    expect(w.text()).toContain('2 / 3')
    expect(w.text()).toContain('行业重叠')
    await reveal()
    await click('原分配')
    hidden()
    await reveal()
    await click('早期反证')
    hidden()
    await click('账户比较')
    await w.get('select[aria-label="对照账户"]').setValue('D')
    expect(w.get('.ls-plot').text()).toContain('R − D')
    expect(w.get('[data-testid=fee-bridge]').text()).toContain('没有共同本金')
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

it('opens embedded files without a picker', async () => {
  const open = vi.spyOn(loader, 'openHorizon').mockResolvedValue(fixture())
  const embedded = new File(['x'], 'synthetic.gz')
  const w = mount(HorizonStudy, { props: { embedded } })
  try {
    await flushPromises()
    expect(open).toHaveBeenCalledWith(embedded)
    expect(w.find('input[type=file]').exists()).toBe(false)
    expect(w.text()).toContain('避跌 1 次')
    expect(w.text()).toContain('复用名额')
  } finally {
    w.unmount()
  }
})
