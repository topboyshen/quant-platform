import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { protocol as parent } from './horizon'
import * as loader from './capture'
import { books, protocol, tiers, validate, type Report } from './capture'
import CaptureStudy from './CaptureStudy.vue'

const hash = 'a'.repeat(64)
const wallet = { cash: 300000, invested: 0, nav: 300000, receivable: 0, drawdown: 0, seal: hash }
const byBook = (value: unknown) => Object.fromEntries(books.map(b => [b, value]))
const verdict = {
  status: 'stop', stop: true, direction: 0, matched: 0, profit: 0, exit: 0, retained: 0, promotion_allowed: false,
  sparse: true, above_random: false, above_simple: false, drawdown_flag: false,
}
const seed = 20261210

function fixture(): Report {
  function period(from: string, through: string) {
    const day = (n: number) => new Date(Date.parse(from) + n * 86400000).toISOString().slice(0, 10)
    const days = [...Array.from({ length: 40 }, (_, i) => day(i)), through]
    const moves = [.02, .06, -.03, .08, ...Array(16).fill(0)]
    const curve = moves.map((_, i) => moves.slice(0, i + 1).reduce((a, b) => a + b, 0))
    const codes = ['000002', '000001', '000003']
    function opportunity(i: number) {
      const complete = i === 0, blank = Array(20).fill(null)
      return {
        event: day(i) + '/515220', etf: '515220', group: '06', name: '合成行业',
        admission: i === 14 ? 'overlap' : 'admitted', signal: day(i), entry: days[i + 1],
        protocol, origin: hash, seal: hash, eligible: 8,
        codes, names: ['合成甲', '合成乙', '合成丙'],
        first: complete ? 5 : null, confirmed: complete ? 10 : null,
        reviews: [5, 10, 15].filter(t => i + t < days.length).map(offset => {
          const weak = complete && offset < 15
          return {
            offset, asof: days[i + offset], regime: weak ? 'fade' : 'continue', sector: weak ? -.01 : .03,
            trigger: weak && offset === 10, eligible: 5, valid: 5, needed: 5, universe: hash,
            up: weak ? 2 : 3, down: weak ? 3 : 2, flat: 0,
          }
        }),
        prior: hash, ready: complete, strength: complete ? [.02, .02, -.01] : [null, null, null],
        keep: complete ? { C: ['000001'], W: ['000003'], E: codes.slice(0, 2) } : { C: codes, W: codes, E: codes },
        dates: Array.from({ length: 21 }, (_, j) => days[i + 1 + j] ?? null),
        curve: complete ? curve : blank, moves: complete ? moves : blank,
        whole: complete ? .13 : null, big: complete ? true : null, complete, best: complete ? 4 : null,
        top3: complete ? .16 : null, residual: complete ? -.03 : null,
        tail: complete ? 0 : null, edge: complete ? .03 : null,
      }
    }
    const events = [opportunity(0), opportunity(14), opportunity(37)]
    const empty = { events: 0, n: 0, big: 0, pairs: 0, wins: 0, edge: null, sparse: true }
    const test = {
      events: 2, n: 1, big: 1, huge: 0, pairs: 1, wins: 1, edge: .03, sparse: true, months: 1,
      complete: 1, big_complete: 1, mean: .13, residual: -.03, big_mean: .13, big_residual: -.03,
      triggered: 1, ready: 1, draws: 10000, defined: 7500, low: null, high: null,
      profile: moves.map((v, i) => ({
        day: i + 1, n: 1, mean: v, median: v, big_mean: v, positive: Number(v > 0), peaks: Number(i === 3),
      })),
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
    stats.C = { ...stats.C as object, buys: 1, sells: 1 }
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
    const totals = (n: number) => ({
      n, winners: 0, positive: 0, negative: 0, net: 0, top1: 0, top3: 0, top5: 0,
      share: null, hhi: null, effective: null, without: 0, leaders: [],
    })
    const focus = byBook({
      events: totals(2), days: totals(days.length), big_net: 0, other_net: 0, unknown_net: 0,
      capture: null, kept: 0, missed: 0,
    })
    const skipped = [1, 3, 5].map(count => ({ count, excluded: [], static: 0, profit: 0, downstream: 0 }))
    const payouts = byBook({ full: 0, median_gap: 60000, preserve: 0 })
    const cases = Object.fromEntries(tiers.map(k => [k, {
      focus, costs, windows, months, stats, daily: k === 'standard' ? daily : {}, economics, equal, payouts,
      attribution: events.filter(e => e.admission === 'admitted').map((e, j) => ({
        ...byBook(0), total: 0, exit: 0, retained: 0, big: e.big, event: e.event, group: e.group,
        buys: Number(j === 0), exits: Number(j === 0),
      })),
    }]))
    return {
      from, through, sessions: days.length, events, admitted: 2, onsets: 3, cases, verdict,
      test, all_test: { ...test, events: 3 }, robustness, forecast_root: hash, impact: { C: skipped, K: skipped },
      random: {
        seed, paths: 999, unique: 3, median: 0, at_least: 999, target: 0, pool: 1, planned: 1,
        equal: 999, low: 0, high: 0, median_exposure: 0,
      },
    }
  }
  return JSON.parse(JSON.stringify({
    format: 'qp.capture.v1', protocol, historical: true, actual_expenses: false, promotion_allowed: false,
    forward_samples: 0, seed, initial: 300000, withdrawal: 30000, block: 4, draws: 10000, books,
    source: { horizon_digest: hash, horizon_protocol: parent, trades_digest: hash },
    bands: { recent: period('2024-03-01', '2026-11-13'), early: period('2020-01-02', '2022-10-31') },
    verdict: { ...verdict, early_direction: 0 },
  }))
}

afterEach(() => { vi.restoreAllMocks() })

it('checks retention, day ranking, capture, attribution, stress replays and account identities', () => {
  validate(fixture())
  const changes: ((r: Report) => unknown)[] = [
    r => r.protocol = parent,
    r => r.source.trades_digest = '',
    r => r.bands.recent.events[0].reviews[0].asof = '2024-03-07',
    r => r.bands.recent.events[0].reviews[0].down--,
    r => r.bands.recent.events[0].reviews[0].trigger = true,
    r => r.bands.early.events[0].reviews[1].trigger = false,
    r => r.bands.early.events[0].keep.C = ['000002'],
    r => r.bands.early.events[0].strength[1] = null,
    r => r.bands.early.events[0].keep.E.pop(),
    r => r.bands.early.events[0].keep.W = ['000001'],
    r => r.bands.early.events[0].confirmed = 15,
    r => r.bands.early.events[0].best = 1,
    r => r.bands.early.events[0].moves[2] = 0,
    r => r.bands.early.events[0].top3 = .13,
    r => r.bands.early.events[0].residual = .03,
    r => r.bands.early.events[1].big = false,
    r => r.bands.early.events[1].complete = true,
    r => r.bands.early.events[1].strength[0] = .01,
    r => r.bands.early.events[2].dates[5] = '2021-01-06',
    r => r.bands.recent.test.profile[2].positive++,
    r => r.bands.recent.test.profile[3].peaks--,
    r => r.bands.recent.test.defined = 9500,
    r => r.bands.recent.test.big_residual = 0,
    r => r.bands.recent.all_test.n++,
    r => r.bands.recent.robustness.pop(),
    r => r.bands.early.random.planned = 0,
    r => r.bands.early.cases.standard.daily.C[1].nav++,
    r => r.bands.early.cases.standard.attribution[0].big = false,
    r => r.bands.early.cases.standard.attribution[1].exits++,
    r => r.bands.recent.cases.double.attribution[0].retained = 20,
    r => r.bands.recent.cases.standard.focus.C.days.hhi = 0,
    r => r.bands.recent.cases.standard.focus.C.missed = 2,
    r => r.bands.recent.cases.standard.focus.D.days.without = 2,
    r => r.bands.recent.cases.standard.focus.K.days.share = .5,
    r => r.bands.recent.cases.adverse.focus.K.capture = 1,
    r => r.bands.recent.cases.adverse.focus.E.other_net = 1,
    r => r.bands.early.impact.C[0].profit++,
    r => r.bands.early.impact.K[1].excluded.push('missing'),
    r => r.bands.recent.cases.delay.equal.K.matched = 10,
    r => r.bands.recent.cases.lag_all.payouts.C.full++,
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

it('rebuilds positive concentration and capture even when net profit is zero', () => {
  const report = fixture()
  const p = report.bands.recent, z = p.cases.standard, [a, b] = z.attribution
  a.K = 120
  b.K = -120
  a.total = a.exit = -120
  b.total = b.exit = 120
  Object.assign(z.focus.K, { big_net: 120, unknown_net: -120, kept: 1 })
  for (const book of books) z.focus[book].capture = book === 'K' ? 1 : 0
  Object.assign(z.focus.K.events, {
    winners: 1, positive: 120, negative: -120, top1: 120, top3: 120, top5: 120, share: 1,
    hhi: 1, effective: 1, without: -120, leaders: [{ key: a.event, net: 120 }],
  })
  for (const row of p.impact.K) Object.assign(row, { excluded: [a.event], static: -120, profit: -120 })
  validate(report)
  z.focus.K.events.leaders[0].key = b.event
  expect(() => validate(report)).toThrow()
})

it('shows only the chosen close, resets outcomes and removes stale results on a bad reimport', async () => {
  vi.spyOn(loader, 'openCapture').mockResolvedValueOnce(fixture()).mockRejectedValue(new Error('bad file'))
  const w = mount(CaptureStudy)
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
    expect(w.get('[data-testid=concentration]').text()).toContain('占正贡献合计—')
    await click('按交易日')
    expect(w.text()).toContain('没有正贡献')
    await click('关键持有日')
    await click('仅大行情')
    expect(w.text()).toContain('-3.00%')
    await w.get('.days button:nth-child(4)').trigger('click')
    expect(w.get('[data-testid=day-detail]').text()).toContain('+8.00 个百分点')
    await click('大行情捕获')
    expect(w.text()).toContain('样本稀疏')
    expect(w.text()).toContain('+3.00 个百分点')
    await click('事件复查')
    hidden()
    expect(w.text()).toContain('2024-03-06')
    expect(w.text()).not.toContain('2024-03-11')
    expect(w.text()).not.toContain('净盈亏')
    expect(w.text()).not.toContain('2.00%')
    await click('第 10 日收盘')
    expect(w.text()).toContain('第 10 日首次连续退潮')
    expect(w.text()).toContain('2.00%')
    expect(w.text()).not.toContain('行业延续')
    expect(w.text()).not.toContain('13.00%')
    await reveal()
    expect(w.get('[data-testid=outcomes]').text()).toContain('20 日涨幅 13.00%')
    expect(w.text()).toContain('最大正贡献在第 4 日')
    await click('第 15 日收盘')
    hidden()
    expect(w.get('[data-testid=reviews]').text()).toContain('行业延续')
    await reveal()
    await click('下一次')
    hidden()
    expect(w.text()).toContain('历史区间未覆盖首次复查日期')
    await reveal()
    expect(w.get('[data-testid=outcomes]').text()).toContain('未到期')
    await click('全部机会')
    hidden()
    await click('下一次')
    expect(w.text()).toContain('2 / 3')
    expect(w.text()).toContain('行业重叠')
    await reveal()
    expect(w.text()).toContain('只作价格观察')
    await click('原分配')
    hidden()
    await reveal()
    await click('早期反证')
    hidden()
    await click('账户比较')
    await w.get('select[aria-label="对照账户"]').setValue('D')
    expect(w.get('.ls-plot').text()).toContain('C − D')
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

it('isolates the big moves with an actionable choice and hides differences for an empty cohort', async () => {
  const r = fixture(), recent = r.bands.recent
  Object.assign(recent.cases.standard.attribution[0], { C: 12.34, K: 18.9, D: 10 })
  Object.assign(recent.cases.standard.attribution[1], { big: true, C: 420 })
  Object.assign(recent.events[2], { big: true, confirmed: 10, ready: true })
  recent.test.big = 2
  r.bands.early.events[0].ready = false
  vi.spyOn(loader, 'openCapture').mockResolvedValue(r)
  const w = mount(CaptureStudy, { props: { embedded: new File(['x'], 'synthetic.gz') } })
  try {
    await flushPromises()
    const click = (name: string) => w.findAll('button').find(b => b.text() === name)!.trigger('click')
    const summary = () => w.get('[data-testid=retention-decisions]').text()
    await click('大行情捕获')
    expect(summary()).toContain('1 / 2 次')
    expect(summary()).toContain('C − K -6.56 元')
    expect(summary()).toContain('C − D +2.34 元')
    await click('早期反证')
    expect(summary()).toContain('0 / 1 次')
    expect(summary()).toContain('无可比较')
    expect(summary()).not.toContain('C − K')
  } finally {
    w.unmount()
  }
})

it('opens embedded files without a picker', async () => {
  const open = vi.spyOn(loader, 'openCapture').mockResolvedValue(fixture())
  const embedded = new File(['x'], 'synthetic.gz')
  const w = mount(CaptureStudy, { props: { embedded } })
  try {
    await flushPromises()
    expect(open).toHaveBeenCalledWith(embedded)
    expect(w.find('input[type=file]').exists()).toBe(false)
    expect(w.text()).toContain('保留名额')
    expect(w.text()).toContain('收益集中度')
  } finally {
    w.unmount()
  }
})
