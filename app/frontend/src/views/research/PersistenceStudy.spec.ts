import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { mapping } from './industry'
import { protocol as parent } from './leaders'
import PersistenceStudy from './PersistenceStudy.vue'
import * as loader from './persistence'
import { books, horizons, protocol, states, tiers, validate, type Report } from './persistence'

const hash = 'a'.repeat(64)
const wallet = { cash: 300000, invested: 0, nav: 300000, receivable: 0, drawdown: 0, seal: hash }
const byBook = (f: () => unknown) => Object.fromEntries(books.map(k => [k, f()]))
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
    const forecasts = [0, 5].flatMap(offset =>
      A.map((code, i) => ({
        event,
        offset,
        code,
        group: '06',
        asof: add(offset),
        signal,
        name: names[code],
        slot: i + 1,
        peer: M[i],
        origin: hash,
        universe: hash,
        protocol,
        eligible: 10,
        peers: 10,
        prices: Array(6).fill(1),
        amounts: Array(5).fill(1),
        median: 0,
        ret5: 0,
        mean5: 1,
        up: 0,
        down: 0,
        relative: false,
        below: false,
        heavy: false,
        score: 0,
        state: 'sustained',
        warn: false,
        previous: i || offset ? hash : null,
        seal: (offset * 3 + i + 1).toString(16).padStart(64, '0'),
      }))
    )
    forecasts.forEach((f, i) => {
      if (i) f.previous = forecasts[i - 1].seal
    })
    const outcomes = horizons.flatMap(h =>
      forecasts
        .filter(f => f.offset === (h === 15 ? 5 : 0))
        .map(x => ({
          ...x,
          forecast: x.seal,
          entry,
          first: x.state,
          admission: 'admitted',
          start: add(x.offset + 1),
          end: add(x.offset + h + 1),
          horizon: h,
          matched: 10,
          rank: 3 + x.slot,
          top: false,
          bottom: false,
          upper: false,
          lower: false,
          reason: '',
          change: 0,
          relative: 0,
          ew: 0,
          severe: false,
          closes: h,
          worst: 0,
          best: 0,
        }))
    )
    const empty = {
      planned: 0,
      observed: 0,
      missing: 0,
      paths: 0,
      top: 0,
      bottom: 0,
      lower: 0,
      upper: 0,
      severe: 0,
      mean: null,
      median: null,
      relative: null,
      loss_rate: null,
      severe_rate: null,
    }
    const all = {
      ...empty,
      planned: 3,
      observed: 3,
      paths: 3,
      mean: 0,
      median: 0,
      relative: 0,
      loss_rate: 0,
      severe_rate: 0,
    }
    const interval = {
      defined: 0,
      omitted: 10000,
      months: 12,
      counts: [0, 0, 0, 3],
      estimate: null,
      low: null,
      high: null,
    }
    const scopes = ['admitted', 'all']
    const index = scopes.flatMap(scope =>
      horizons.map(horizon => ({ scope, horizon, offset: horizon === 15 ? 5 : 0 }))
    )
    const diagnostics = index.map(x => ({
      ...x,
      warning: empty,
      keep: all,
      unknowns: empty,
      planned: 3,
      known: 3,
      unknown: 0,
      observed: 3,
      missing: 0,
      alerted: 0,
      retained: 3,
      caught: 0,
      missed: 0,
      lost_top: 0,
      kept_top: 0,
      false_alarms: 0,
      warnings: 0,
      coverage: 0,
      precision: null,
      rest_rate: 0,
      recall: null,
      retention: null,
      delta: null,
      mixed_events: 0,
      within: null,
      auc: null,
      interval: x.horizon === 20 && x.scope === 'admitted' ? interval : null,
    }))
    const grades = index.flatMap(x =>
      [0, 1, 2, 3, null].map(score => ({ ...x, score, ...(score === 0 ? all : empty) }))
    )
    const transitions = scopes.flatMap(scope =>
      Object.keys(states).flatMap(first =>
        Object.keys(states).map(state => ({
          scope,
          first,
          state,
          ...(state === 'sustained' && first === state ? all : empty),
        }))
      )
    )
    const dates = Array.from({ length: 12 }, (_, i) =>
      new Date(Date.UTC(+from.slice(0, 4), +from.slice(5, 7) - 1 + i, 26)).toISOString().slice(0, 10)
    )
    const months = dates.map(day => ({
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
    const costs = [4, 2, 6].flatMap(block =>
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
    const net = { edge: 0, A: 0, P: 0, D: 0, avoided: 0, forgone: 0, resize: 0, review_edge: 0 }
    const seats = A.map((code, i) => ({
      ...net,
      code,
      name: names[code],
      slot: i + 1,
      group: '06',
      event,
      skipped: false,
      score: 0,
      review_score: 0,
      tail: 'middle',
      P_reason: 'no_open',
      A_reason: 'no_open',
    }))
    const split = { ...net, planned: 3, skipped: 0, winners: 0, losers: 0, unfilled: 0 }
    const impact = {
      code: { keys: [A[0]], total: 0, removed: 0, remaining: 0 },
      event: { keys: [event], total: 0, removed: 0, remaining: 0 },
      group: { keys: ['06'], total: 0, removed: 0, remaining: 0 },
    }
    const attribution = Object.entries({ event: [event], code: A, group: ['06'], tail: ['middle'] }).flatMap(
      ([dimension, keys]) =>
        keys.map(key => ({ ...net, dimension, key, seats: dimension === 'code' ? 1 : 3, skipped: 0 }))
    )
    const windows = [
      {
        start: months[0].month,
        through: dates[11],
        spread: 0,
        factor: 12,
        initial_factor: 1,
        ...Object.fromEntries(
          books.flatMap(k => [
            [k + '_profit', 0],
            [k + '_paid', 300000],
            [k + '_gap', 60000],
            [k + '_nav', 0],
          ])
        ),
      },
    ]
    const cases = Object.fromEntries(
      tiers.map(k => [
        k,
        {
          split,
          impact,
          months,
          costs,
          windows,
          daily: k === 'standard' ? daily : {},
          seats: k === 'standard' ? seats : [],
          attribution: k === 'standard' ? attribution : [],
          stats: byBook(() => ({
            ...wallet,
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
          economics: { spread: 0, active: 0, reference: 0, months: 12, factor: 12, initial_factor: 1, break_even: 0 },
        },
      ])
    )
    const controls = Object.fromEntries(
      ['P', 'D'].map((book, i) => [
        book,
        {
          book,
          paths: 999,
          seed: 20261210 + i,
          target: 0,
          planned: 0,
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
      events,
      forecasts,
      outcomes,
      grades,
      transitions,
      diagnostics,
      admitted: 1,
      onsets: 1,
      forecast_root: forecasts[5].seal,
      parent: { events: hash, accounts: hash, signal_root: hash },
      cases,
      controls,
      verdict: {
        status: 'stop',
        stop: true,
        identification: 'uncertain',
        pause: [],
        not_ahead: books.slice(1),
        above_random: false,
        positive_lower: false,
        promotion_allowed: false,
        forward_samples: 0,
      },
    }
  }
  const recent = period('2024-03-01', '2026-11-13')
  return JSON.parse(
    JSON.stringify({
      format: 'qp.persistence.v1',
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
      source: {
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
      verdict: { ...recent.verdict, same_direction: true },
    })
  )
}

afterEach(() => {
  vi.restoreAllMocks()
})
it('ties forecasts to the correct clock, cohort, ranked outcomes and actual money', () => {
  validate(fixture())
  for (const change of [
    (r: Report) => (r.bands.recent.forecasts[2].score = 3),
    (r: Report) => (r.bands.recent.forecasts[4].asof = r.bands.recent.from),
    (r: Report) => (r.bands.early.forecasts[0].peer = '000002'),
    (r: Report) => (r.bands.early.outcomes[0].rank = 5),
    (r: Report) => (r.bands.early.outcomes[0].start = r.bands.early.from),
    (r: Report) => (r.bands.recent.outcomes[1].bottom = true),
    (r: Report) => (r.bands.recent.outcomes[2].forecast = hash),
    (r: Report) => (r.bands.recent.diagnostics[0].caught = 1),
    (r: Report) => r.bands.recent.grades.pop(),
    (r: Report) => r.bands.recent.transitions[0].planned++,
    (r: Report) => r.bands.recent.controls.P.planned++,
    (r: Report) => r.bands.recent.cases.standard.seats[1].P++,
    (r: Report) => r.bands.recent.cases.standard.daily.P[0].cash++,
    (r: Report) => r.bands.early.cases.late.stats.A.retries++,
    (r: Report) => r.bands.recent.cases.double.windows[0].P_paid++,
    (r: Report) => r.bands.early.cases.lag_all.costs[5].edge++,
    (r: Report) => (r.bands.recent.verdict.stop = false),
  ]) {
    const r = fixture()
    change(r)
    expect(() => validate(r)).toThrow()
  }
})

it('keeps subsequent outcomes hidden on clock changes and drops stale data on failure', async () => {
  vi.spyOn(loader, 'openPersistence').mockResolvedValueOnce(fixture()).mockRejectedValue(new Error('not valid'))
  const w = mount(PersistenceStudy)
  const click = (s: string) =>
    w
      .findAll('button')
      .find(b => b.text() === s)!
      .trigger('click')
  try {
    const file = w.get('input[type=file]')
    Object.defineProperty(file.element, 'files', { value: [new File(['data'], 'fixture.gz')] })
    await file.trigger('change')
    await flushPromises()
    expect(w.text()).toContain('不采用本版规则')
    await click('账户与成交')
    expect(w.find('input[type=range]').exists()).toBe(true)
    await w.get('select').setValue('lag_all')
    expect(w.find('input[type=range]').exists()).toBe(false)
    await click('逐席复查')
    expect(w.text()).toContain('合成0')
    expect(w.find('[data-testid="future"]').exists()).toBe(false)
    await click('揭示事后结果')
    expect(w.find('[data-testid="future"]').exists()).toBe(true)
    await click('复查后 15 日')
    expect(w.find('[data-testid="future"]').exists()).toBe(false)
    await click('早期反证')
    expect(w.text()).toContain('2020-01-02')
    await click('开支与提款')
    await w.get('[aria-label="开支假设"]').setValue('7')
    expect(w.text()).toContain('-1,800.00')
    await file.trigger('change')
    await flushPromises()
    expect(w.find('.ls-banner').exists()).toBe(false)
    expect(w.find('[role=alert]').exists()).toBe(true)
  } finally {
    w.unmount()
  }
})
