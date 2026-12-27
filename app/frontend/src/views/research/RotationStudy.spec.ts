import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { mapping } from './industry'
import { protocol as parent } from './leaders'
import RotationStudy from './RotationStudy.vue'
import * as loader from './rotation'
import { books, regimes, protocol, tiers, validate, type Report } from './rotation'

import { protocol as persistence } from './persistence'
const hash = 'a'.repeat(64)
const wallet = { cash: 300000, invested: 0, nav: 300000, receivable: 0, drawdown: 0, seal: hash }
const byBook = (f: () => unknown) => Object.fromEntries(books.map((k) => [k, f()]))
function fixture(): Report {
  function period(from: string, through: string) {
    const add = (n: number) => new Date(Date.parse(from) + n * 86400000).toISOString().slice(0, 10)
    const signal = from,
      entry = add(1),
      event = signal + '/515220'
    const A = ['000001', '000002', '000003'],
      M = ['600001', '600002', '600003']
    const names = Object.fromEntries([...A, ...M].map((c, i) => [c, '合成' + i]))
    const events = [
      {
        signal,
        entry,
        event,
        group: '06',
        etf: '515220',
        eligible: 10,
        members: 11,
        common: 5,
        seal: hash,
        admission: 'admitted',
        picks: { A, M, L: M, R: A, F: ['515220'] },
        names,
      },
    ]

    const forecasts = A.map((code, i) => ({
      event,
      signal,
      asof: add(5),
      name: names[code],
      code,
      slot: i + 1,
      peer: M[i],
      offset: 5,
      group: '06',
      etf: '515220',
      origin: hash,
      universe: hash,
      protocol,
      eligible: 7,
      needed: 6,
      valid: 6,
      down: 4,
      up: 1,
      flat: 1,
      regime: 'fade',
      lag: true,
      pullback: true,
      sector: -0.1,
      market: 0,
      ret5: -0.2,
      prices: [10, 10, 10, 10, 10, 8],
      sector_prices: [10, 10, 10, 10, 10, 9],
      market_prices: [10, 10, 10, 10, 10, 10],
      warn: false,
      orders: ['R', 'G', 'B', 'H', 'E'],
      seal: String(i + 1).repeat(64),
      parent: String(i + 4).repeat(64),
      previous: i ? String(i).repeat(64) : null,
    }))
    const metrics = {
      change: 0,
      peer_return: 0,
      sector_return: 0,
      market_return: 0,
      sector_excess: 0,
      peer_excess: 0,
      relative: 0,
    }
    const outcomes = forecasts.map((f) => ({
      ...f,
      ...metrics,
      entry,
      start: add(6),
      end: add(21),
      admission: 'admitted',
      forecast: f.seal,
      planned: true,
      peers: 7,
      required: 6,
      ahead: false,
      rank: f.slot,
      top: true,
      bottom: false,
      loss: false,
      reached: false,
      recovered: false,
      severe: false,
      worst: 0,
    }))
    const full = { ...metrics, ahead: 0, top: 1, bottom: 0, loss: 0, reached: 0, recovered: 0, severe: 0 }
    const cell = (yes: boolean) => ({
      ...(yes ? full : Object.fromEntries(Object.keys(full).map((k) => [k, null]))),
      seats: yes ? 3 : 0,
      events: +yes,
      observed: +yes,
      valid: yes ? 3 : 0,
      sectors: +yes,
      months: +yes,
      dates: +yes,
      sparse: true,
    })
    const comparison = {
      gap: null,
      low: null,
      high: null,
      defined: 0,
      draws: 10000,
      block: 4,
      continuing: 0,
      fading: 1,
      sparse: true,
      cells: Object.fromEntries(regimes.map((k) => [k, cell(k === 'fade')])),
    }
    const diagnostics = ['admitted', 'all'].flatMap((scope) =>
      regimes.flatMap((regime) =>
        [true, false, null, 'all'].map((pullback) => ({
          scope,
          regime,
          pullback,
          condition: 'all',
          flag: null,
          ...cell(regime === 'fade' && (pullback === true || pullback === 'all')),
        }))
      )
    )
    const dates = Array.from({ length: 12 }, (_, i) =>
      new Date(Date.UTC(+from.slice(0, 4), +from.slice(5, 7) - 1 + i, 26)).toISOString().slice(0, 10)
    )
    const months = dates.map((day) => ({
      month: day.slice(0, 7),
      through: day,
      complete: true,
      active_end: 300000,
      reference_end: 300000,
    }))
    const sessions = [...Array.from({ length: 22 }, (_, i) => add(i)), ...dates, through]
    const daily = byBook(() =>
      sessions.map((day, i) => ({
        ...wallet,
        day,
        opening: 300000,
        previous: i ? hash : null,
        exposure: 0,
        paid: 0,
        positions: {},
      }))
    )
    const costs = [4, 2, 6].flatMap((block) =>
      [0, 100, 200, 300, 500, 1000, 2000, 100].map((monthly, i) => {
        const upfront = i === 7 ? 600 : 0,
          nominal = upfront + monthly * 12
        return {
          block,
          monthly,
          upfront,
          nominal,
          future: nominal,
          profit: -nominal,
          edge: -nominal,
          low: -nominal,
          high: -nominal,
          wins: 0,
        }
      })
    )

    const zero = { active: 0, reference: 0, edge: 0, avoided: 0, forgone: 0, other: 0 }
    const exits = ['R', 'G', 'B', 'H', 'D', 'E']
    const seats = exits.flatMap((book) =>
      forecasts.map((f) => ({
        ...zero,
        ...f,
        book,
        decision: book !== 'D',
        due: book === 'D' ? null : add(6),
        early: false,
        active_exit: null,
        reference_exit: null,
        maturity: add(21),
        active_reason: 'no_open',
        same_size: true,
      }))
    )
    const split = Object.fromEntries(
      exits.map((book) => [
        book,
        {
          ...zero,
          seats: 3,
          planned: book === 'D' ? 0 : 3,
          due: book === 'D' ? 0 : 3,
          sold: 0,
          saved: 0,
          missed: 0,
          no_entry: book === 'D' ? 0 : 3,
          resized: 0,
        },
      ])
    )
    const attribution = exits.map((book) => ({ ...split[book], book, key: event, dimension: 'event' }))
    const equal = byBook(() => ({
      prior: 0,
      post: 0,
      A_prior: 0,
      A_post: 0,
      common_prior: 0,
      common_post: 0,
      overlap: null,
      net: 0,
      A_net: 0,
      fees: 0,
      A_fees: 0,
      scaled_overnight: 0,
      scaled_A_overnight: 0,
      scaled_intraday: 0,
      scaled_A_intraday: 0,
      actual: 0,
      matched: 0,
      unmatched: 0,
      matched_net: 0,
      matched_A_net: 0,
      normalized: null,
      months: Array(12).fill(0),
      intervals: [4, 2, 6].map((block) => ({ block, low: 0, high: 0, defined: 10000 })),
    }))
    const windows = [
      {
        start: months[0].month,
        through: dates[11],
        spread: 0,
        factor: 12,
        initial_factor: 1,
        ...Object.fromEntries(
          books.flatMap((k) => [
            [k + '_profit', 0],
            [k + '_paid', 300000],
            [k + '_gap', 60000],
            [k + '_nav', 0],
          ])
        ),
      },
    ]
    const cases = Object.fromEntries(
      tiers.map((k) => [
        k,
        {
          split,
          equal,
          months,
          costs,
          windows,
          daily: k === 'standard' ? daily : {},
          seats: k === 'standard' ? seats : [],
          attribution: k === 'standard' ? attribution : [],
          stats: byBook(() => ({
            ...wallet,
            peak: '',
            trough: '',
            drop: 0,
            profit: 0,
            days: sessions.length,
            gross_cash: 0,
            tax: 0,
            costs: 0,
            mean_exposure: 0,
            commission: 0,
            slippage: 0,
            transfer: 0,
            stamp: 0,
            buys: 0,
            sells: 0,
            open_lots: 0,
            blocked: 3,
            retries: 0,
            paid: 0,
            gap: 0,
          })),
          payouts: byBook(() => ({ full: 0, preserve: 0, median_gap: 60000 })),
          economics: {
            spread: 0,
            active: 0,
            reference: 0,
            months: 12,
            factor: 12,
            initial_factor: 1,
            break_even: 0,
          },
        },
      ])
    )
    const controls = Object.fromEntries(
      ['within', 'pullbacks'].map((book, i) => [
        book,
        {
          control: book,
          unique: 1,
          pool: 3,
          paths: 999,
          seed: 20261210 + i,
          target: 0,
          planned: 3,
          median: 0,
          equal: 999,
          at_least: 999,
          low: 0,
          high: 0,
          median_exposure: 0,
        },
      ])
    )

    return {
      from,
      through,
      sessions: sessions.length,
      onsets: 1,
      admitted: 1,
      parent: { events: hash },
      events,
      forecasts,
      forecast_root: forecasts[2].seal,
      outcomes,
      tests: { admitted: comparison, all: comparison },
      diagnostics,
      cases,
      controls,
      verdict: {
        status: 'stop',
        stop: true,
        promotion_allowed: false,
        forward_samples: 0,
        identification: 'insufficient',
        direction: 'unknown',
        not_ahead: books.filter((b) => b !== 'R'),
        above_random: { within: false, pullbacks: false },
      },
    }
  }
  const recent = period('2024-03-01', '2026-11-13')
  return JSON.parse(
    JSON.stringify({
      format: 'qp.rotation.v1',
      protocol,
      historical: true,
      promotion_allowed: false,
      actual_expenses: false,
      forward_samples: 0,
      initial: 300000,
      withdrawal: 30000,
      block: 4,
      draws: 10000,
      seed: 20261210,
      books,
      table_roots: Object.fromEntries(Array.from({ length: 23 }, (_, j) => [j, hash])),
      source: {
        persistence_protocol: persistence,
        persistence_digest: hash,
        trades_digest: hash,
        point_in_time: false,
        weight_proxy: '000985.SH',
        stock_digest: hash,
        etf_digest: hash,
        execution_digest: hash,
        industry_root: hash,
        companies: 9,
        leaders_digest: hash,
        leaders_protocol: parent,
      },
      groups: Object.fromEntries(Object.entries(mapping).map(([code, g]) => [g, [code, '示例']])),
      bands: { recent, early: period('2020-01-02', '2022-10-31') },
      verdict: {
        ...recent.verdict,
        same_direction: true,
        same_matched_direction: true,
        early_direction: 'unknown',
      },
    })
  )
}

afterEach(() => {
  vi.restoreAllMocks()
})

it('rejects invalid breadth, forward dates, reserve flows and matched capital', () => {
  validate(fixture())
  for (const alter of [
    (a: Report) => (a.bands.recent.cases.double.stats.G.drop = Number.NaN),
    (a: Report) => a.bands.recent.forecasts[0].down--,
    (a: Report) => a.bands.recent.forecasts[0].orders.pop(),
    (a: Report) => (a.bands.early.forecasts[0].peer = '999999'),
    (a: Report) => (a.bands.recent.outcomes[1].end = '2026-11-13'),
    (a: Report) => (a.bands.recent.tests.admitted.gap = 0),
    (a: Report) => (a.bands.early.cases.standard.equal.R.matched = 1),
    (a: Report) => (a.bands.recent.cases.double.costs[2].wins = 1),
    (a: Report) => (a.bands.recent.cases.delay.windows[0].G_paid = 360000),
    (a: Report) => (a.bands.recent.cases.standard.seats[0].early = true),
    (a: Report) => a.bands.recent.controls.pullbacks.seed++,
    (a: Report) => (a.bands.recent.verdict.stop = false),
    (a: Report) => (a.verdict.forward_samples = 1),
    (a: Report) => (a.protocol = parent),
  ]) {
    const r = fixture()
    alter(r)
    expect(() => validate(r)).toThrow()
  }
})
it('resets the outcome reveal on period change and clears stale evidence on rejection', async () => {
  vi.spyOn(loader, 'openRotation').mockResolvedValueOnce(fixture()).mockRejectedValue(new Error('bad input'))
  const w = mount(RotationStudy)
  try {
    const choose = async () => {
      const input = w.get('input[type="file"]')
      Object.defineProperty(input.element, 'files', { configurable: true, value: [new File(['x'], 'x.gz')] })
      await input.trigger('change')
      await flushPromises()
    }
    const click = async (name: string) =>
      w
        .findAll('button')
        .find((b) => b.text() === name)!
        .trigger('click')
    await choose()
    expect(w.text()).toContain('停止本版盈利候选')
    await click('复查记录')
    expect(w.text()).toContain('合成0')
    expect(w.find('[data-testid="outcomes"]').exists()).toBe(false)
    await click('查看后续 15 日与实际模拟成交')
    expect(w.text()).toContain('未买入')
    await click('早期反证')
    expect(w.find('[data-testid="outcomes"]').exists()).toBe(false)
    for (const name of ['账户比较', '等额核算', '开支与提款', '证据边界']) await click(name)
    await choose()
    expect(w.get('[role="alert"]').text()).toContain('核验失败')
    expect(w.find('.ls-banner').exists()).toBe(false)
  } finally {
    w.unmount()
  }
})
