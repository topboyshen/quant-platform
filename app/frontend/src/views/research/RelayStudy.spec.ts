import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { protocol as parent } from './precursor'
import * as loader from './relay'
import { books, protocol, tiers, validate, type Report } from './relay'
import RelayStudy from './RelayStudy.vue'

const hash = 'a'.repeat(64)
const wallet = { cash: 300000, invested: 0, nav: 300000, receivable: 0, drawdown: 0, seal: hash }
const byBook = (value: unknown) => Object.fromEntries(books.map(b => [b, value]))
const verdict = { status: 'stop', stop: true, direction: 0, matched: 0, switch: 0, promotion_allowed: false }
const seed = 20261210

function fixture(): Report {
  function period(from: string, through: string) {
    const day = (n: number) => new Date(Date.parse(from) + n * 86400000).toISOString().slice(0, 10)
    const days = [...Array.from({ length: 40 }, (_, i) => day(i)), through]
    function opportunity(i: number, trigger: boolean) {
      const ready = i + 5 < days.length
      const regime = ready ? 'split' : 'unknown'
      const codes = Array.from({ length: 8 }, (_, j) => '00000' + (j + 1))
      const origin = codes.slice(0, 3), top = ready ? codes.slice(5).reverse() : origin
      const seats = codes.map((code, j) => {
        const factor = trigger ? [.5, 1, 1, 1, 1, 1.5, 1, 1][j] : 1
        return {
          name: '合成股票' + (j + 1), code, rank: j + 1, role: j < 3 ? 'old' : j === 3 ? 'new' : 'lag',
          valid: ready, before: ready ? 1000000 : null, after: ready ? 1000000 * factor : null,
          pre: ready ? 1 / 8 : null, post: ready ? factor / 8 : null, place: ready ? 8 - j : null,
          rise: ready ? [-.04, .02, .03, .06, .08, .12, .14, .16][j] : null,
          change: ready ? [-.01, .01, .03, .05, .03, .04, .02, .07][j] : null,
          whole: ready ? [-.02, .01, .04, .05, .03, .07, .08, .06][j] : null,
          by_book: byBook(null),
        }
      })
      return {
        event: day(i) + '/515220', etf: '515220', group: '06', name: '合成行业',
        admission: 'admitted', signal: day(i), entry: days[i + 1], review: days[i + 5] ?? null,
        start: days[i + 6] ?? null, late: days[i + 11] ?? null, end: days[i + 21] ?? null, protocol, origin: hash, seal: hash,
        eligible: 8, valid: ready ? 8 : 0, needed: 8, ready, candidate: ready, regime, trigger,
        orders: {
          O: origin, D: origin, K: origin, M: top, N: top, L: top, I: ready ? [codes[0]] : [],
          H: trigger ? [codes[5], codes[1], codes[2]] : origin,
        },
        pairs: trigger ? [{ out: codes[0], into: codes[5] }] : [], seats, exits: 0, swaps: 0,
        gap: trigger ? .09 : null, short: trigger ? .05 : null, winner: ready ? codes[6] : null, runner: ready ? .04 : null,
        sector: ready ? .015 : null, market: ready ? .005 : null,
      }
    }
    const events = [opportunity(0, true), opportunity(1, false), opportunity(37, false)]
    const empty = { events: 0, triggered: 0, pairs: 0, n: 0, wins: 0, gap: null, short: null, sparse: true }
    const group = { events: 2, triggered: 1, pairs: 1, n: 1, wins: 1, gap: .09, short: .05, sparse: true }
    const test = {
      ...group, events: 3, ready: 2, short_n: 1, months: 1, median: .09, win_rate: 1,
      low: null, high: null, defined: 8300, block: 4, draws: 10000,
      winners: 2, old_share: 0, new_share: 0, lag_share: 1,
      roles: ['old', 'new', 'lag'].map((role, j) => ({
        role, n: 2, short_n: 2, mean: [.01, .05, .06][j], relative: [-.03, .01, .02][j],
        short: [.01, .05, .04][j], short_relative: [-.02, .02, .01][j], positive: 2, winners: j === 2 ? 2 : 0,
        count: [6, 2, 8][j], base: [3, 1, 4][j] / 8,
      })),
    }
    const robustness = ['admitted', 'all'].flatMap(scope => [
      ['regime', 'split'], ['regime', 'fade'], ['regime', 'continue'], ['regime', 'unknown'],
      ['candidate', 'yes'], ['candidate', 'no'], ['exclude_group', '06'], ['exclude_year', from.slice(0, 4)],
    ].map(([by, value]) => ({
      scope, by, value,
      ...(['split', 'yes'].includes(value) ? group : ['unknown', 'no'].includes(value) ? { ...empty, events: 1 } : empty),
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
    const attribution = events.map(e => ({ ...byBook(0), event: e.event, group: e.group, selection: 0, price: 0, share: 0, switch: 0 }))
    const payouts = byBook({ full: 0, median_gap: 60000, preserve: 0 })
    const cases = Object.fromEntries(tiers.map(k => [k, {
      switches: [{
        event: events[0].event, out: '000001', into: '000006', sale: day(k === 'lag_all' ? 7 : 6),
        bid: day(k === 'lag_all' ? 8 : 7), status: 'no_position', funding: null, paid: null,
      }],
      costs, windows, months, stats, daily: k === 'standard' ? daily : {}, economics, equal, switch_equal: equal.K, payouts, attribution,
    }]))
    return {
      from, through, sessions: days.length, events, admitted: 3, onsets: 3, cases, verdict,
      test, all_test: test, robustness,
      random: { seed, paths: 999, unique: 2, median: 0, at_least: 999, target: 0, pool: 10, planned: 1 },
    }
  }
  return JSON.parse(JSON.stringify({
    format: 'qp.relay.v1', protocol, historical: true, actual_expenses: false, promotion_allowed: false,
    forward_samples: 0, seed, initial: 300000, withdrawal: 30000, block: 4, draws: 10000, books,
    source: { precursor_digest: hash, precursor_protocol: parent, trades_digest: hash },
    bands: { recent: period('2024-03-01', '2026-11-13'), early: period('2020-01-02', '2022-10-31') },
    verdict: { ...verdict, early_direction: 0 },
  }))
}

afterEach(() => { vi.restoreAllMocks() })


it('rebuilds fifth-day rankings and rejects hindsight substitutions, incorrect coverage, outcomes and ledger drift', () => {
  validate(fixture())
  const changes: ((r: Report) => unknown)[] = [
    r => r.protocol = parent,
    r => r.source.trades_digest = '',
    r => r.bands.recent.events[0].start = '2024-03-11',
    r => r.bands.recent.events[0].seal = '',
    r => r.bands.recent.events[0].orders.H[0] = '000007',
    r => r.bands.recent.events[0].orders.I = [],
    r => r.bands.recent.events[1].orders.O.reverse(),
    r => r.bands.recent.events[2].orders.M[2] = '000006',
    r => r.bands.early.events[0].orders.N.shift(),
    r => r.bands.early.events[0].pairs[0].into = '000007',
    r => r.bands.early.events[0].pairs[0].out = '000002',
    r => r.bands.early.events[0].seats[1].name = '',
    r => r.bands.early.events[0].seats[0].rise = .04,
    r => r.bands.early.events[0].seats[0].role = 'lag',
    r => r.bands.early.events[0].seats[3].place = 1,
    r => r.bands.early.events[0].seats[7].rank = 1,
    r => r.bands.early.events[0].seats[5].before = 0,
    r => r.bands.early.events[0].seats[2].pre = .2,
    r => r.bands.recent.events[1].seats[2].post = .1,
    r => r.bands.recent.events[2].seats[0].whole = .03,
    r => r.bands.recent.events[2].valid++,
    r => r.bands.recent.events[2].ready = true,
    r => r.bands.recent.events[0].winner = '000006',
    r => r.bands.recent.events[0].gap = .06,
    r => r.bands.recent.events[0].swaps++,
    r => r.bands.recent.events[0].seats[5].by_book.D = 0,
    r => r.bands.recent.test.gap = -.08,
    r => r.bands.recent.test.wins++,
    r => r.bands.recent.test.short_n--,
    r => r.bands.recent.test.defined = 9500,
    r => r.bands.recent.all_test.roles[1].count++,
    r => r.bands.recent.test.roles[1].base = .6,
    r => r.bands.recent.test.roles[1].short_relative = .03,
    r => r.bands.recent.robustness[0].n++,
    r => r.bands.recent.random.pool++,
    r => r.bands.early.cases.standard.daily.H[1].nav++,
    r => r.bands.early.cases.lag_all.switches[0].sale = '2020-01-08',
    r => r.bands.early.cases.standard.switches[0].status = 'filled',
    r => r.bands.recent.cases.adverse.switches[0].funding = 9000,
    r => r.bands.recent.cases.delay.switches[0].into = '000007',
    r => r.bands.early.cases.adverse.attribution[0].price = 1,
    r => r.bands.recent.cases.delay.equal.O.matched = 10,
    r => r.bands.recent.cases.lag_all.switch_equal.actual = 30,
    r => r.bands.recent.cases.lag_all.payouts.H.full++,
    r => r.bands.recent.cases.double.costs[3].edge = NaN,
    r => r.bands.recent.cases.standard.windows[0].O_paid--,
    r => r.verdict.status = 'insufficient',
  ]
  for (const change of changes) {
    const r = fixture()
    change(r)
    expect(() => validate(r), String(change)).toThrow()
  }
})

it('rejects a switch paid with more than that seat raised', () => {
  const r = fixture(), p = r.bands.recent, e = p.events[0], z = p.cases.standard
  e.exits = e.swaps = 1
  e.seats[0].by_book.D = e.seats[5].by_book.D = 0
  Object.assign(z.switches[0], { status: 'filled', funding: 12000, paid: 12000 })
  validate(r)
  z.switches[0].paid = 12000.01
  expect(() => validate(r)).toThrow()
})

it('hides all later outcomes on every selection, compares both ledgers and clears the view if reimport fails', async () => {
  vi.spyOn(loader, 'openRelay').mockResolvedValueOnce(fixture()).mockRejectedValue(new Error('bad file'))
  const w = mount(RelayStudy)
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
    expect(w.text()).toContain('第一名占比 100.00%')
    await click('事件复查')
    hidden()
    expect(w.text()).toContain('合成股票1 → 合成股票6')
    expect(w.text()).not.toContain('2024-03-07')
    expect(w.text()).not.toContain('净盈亏')
    expect(w.text()).not.toContain('换入失败')
    await reveal()
    expect(w.get('[data-testid=outcomes]').text()).toContain('第 7 日（2024-03-08）')
    expect(w.get('[data-testid=outcomes]').text()).toContain('第一名 · 合成股票7')
    expect(w.get('[data-testid=outcomes]').text()).toContain('未换入')
    expect(w.get('[data-testid=outcomes]').text()).toContain('原席未买入')
    await click('下一次')
    hidden()
    expect(w.text()).toContain('没有配对')
    await reveal()
    await click('下一次')
    hidden()
    expect(w.text()).toContain('沿用原三席')
    await reveal()
    expect(w.text()).toContain('第一名无法判定')
    await w.get('input[type=checkbox]').setValue(true)
    hidden()
    expect(w.text()).toContain('1 / 1')
    await reveal()
    await click('全部机会')
    hidden()
    await reveal()
    await click('早期反证')
    hidden()
    await reveal()
    await click('账户比较')
    await w.get('select[aria-label="对照账户"]').setValue('switch')
    expect(w.get('.ls-plot').text()).toContain('D − K')
    expect(w.get('[data-testid=fee-bridge]').text()).toContain('没有共同本金')
    expect(w.get('[data-testid=fee-bridge]').text()).toContain('K 为 0.00 元')
    await w.get('input[type=range]').setValue('0')
    expect(w.get('input[type=range]').attributes('aria-valuetext')).toBe('2020-01-02')
    await w.get('select[aria-label="对照账户"]').setValue('M')
    expect(w.get('.ls-plot').text()).toContain('H − M')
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

it('accepts an embedded file without asking for a local path', async () => {
  const open = vi.spyOn(loader, 'openRelay').mockResolvedValue(fixture())
  const embedded = new File(['x'], 'synthetic.gz')
  const w = mount(RelayStudy, { props: { embedded } })
  try {
    await flushPromises()
    expect(open).toHaveBeenCalledWith(embedded)
    expect(w.find('input[type=file]').exists()).toBe(false)
    expect(w.text()).toContain('成交额份额仅反映相对交易活跃度')
    expect(w.text()).toContain('+9.00 个百分点')
  } finally {
    w.unmount()
  }
})
