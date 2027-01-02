import { afterEach, expect, it, vi } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import type { AllocationPeriod, CostCase } from './allocatedPortfolio'
import { differences, etfReport, rules, validateEtf, type EtfBook, type EtfReport, type Trial } from './etfReport'
import EtfStudy from './EtfStudy.vue'
import type { Catalog } from './resultLibrary'

vi.mock('vue-router', () => ({ useRoute: () => ({ query: {} }) }))
enableAutoUnmount(afterEach)
afterEach(() => vi.unstubAllGlobals())

const reference = 'a'.repeat(64)
const dates = Array.from({ length: 39 }, (_, i) => new Date(2025, 2, 2 + i, 12).toISOString().slice(0, 10))
function cost(): CostCase {
  return { label: '全成本', trades_etf: 1, trades_stock: 0, curve: dates.map(() => 300100), gross: 120, frictions: 20,
    etf_gain: 100, stock_gain: 0, overhead: 0, time_cost: 0, net: 100, dd: 0, drop: 0 }
}
function trial(): Trial[] {
  return (Object.keys(rules) as (keyof typeof rules)[]).map(label => ({
    result: { ...cost(), label }, info: { buys: 1, signals: 0, extended: 0, reserve: 100, top: 100 },
    impact: { added: 0, added_net: 0, displaced: 0, displaced_net: 0, common: 0 },
  }))
}
function book(): EtfBook {
  const none = { n: 0, positive: 0, reversed: 0, peak: 0, back: 0, kept: 0, loss: 0, net: 0 }
  const filled = { ...none, n: 1, positive: 1, peak: 112, back: 12, kept: 100, net: 100 }
  return {
    trials: { standard: trial(), slip: trial(), delay: trial() },
    profits: { all: filled, open: 0, marked: 0, groups: { big: { ...filled }, other: { ...none }, faded: { ...none } },
      turn: { n: 1, better: 0, worse: 1, peak: 112, signal: 80, next: 90, final: 100, difference: -10 } },
    waves: [8, 10, 15].map(threshold => ({
      threshold,
      signals: { total: 2, mature: 1, big: 1, bought: 1, slots: 0, cash: 0, net: 100 },
      windows: Array.from({ length: 20 }, (_, i) => i === 19
        ? { total: 40, big: 0, full: 0, partial: 0, denied: 0, silent: 0, capture: null, neutral: null }
        : { total: 40, big: 2, full: 1, partial: 0, denied: 1, silent: 0, capture: .6, neutral: .04 }),
    })),
  }
}
function fixture(): EtfReport {
  return { version: 1, reference, dates, eligible: dates[0], books: { base: book(), etf21: book(), etf30: book() } }
}
const period: AllocationPeriod = {
  label: '近期', dates, scenarios: [cost()], comparison: {
    etf21: [cost()], etf30: [cost()], both: cost(), retry: cost(),
    impact: { actions: 0, limits: 0, marked: 0, sold: 0, added: 0, added_net: 0, displaced: 0, displaced_net: 0 },
  },
}
it('does not interpret an older catalog as having an ETF study and rejects an unauthenticated read', async () => {
  const signal = new AbortController().signal
  const fetch = vi.fn(async () => new Response(null, { status: 401 }))
  vi.stubGlobal('fetch', fetch)
  await expect(etfReport({ allocation: reference } as Catalog, signal)).rejects.toThrow('尚未发布')
  expect(fetch).not.toHaveBeenCalled()
  await expect(etfReport({ allocation: reference, etf: reference } as Catalog, signal)).rejects.toMatchObject({ status: 401 })
})
it('reconciles market windows, distinct signal attempts, the original ledger, costs, drawdowns and exit effects', () => {
  const doc = fixture()
  expect(validateEtf(doc, reference, period)).toBe(doc)
  expect(() => validateEtf(doc, 'b'.repeat(64), period)).toThrow()
  for (const mutate of [
    (x: EtfBook) => { x.waves[1].windows[19].capture = 0 },
    (x: EtfBook) => { x.waves[0].windows[0].silent++ },
    (x: EtfBook) => { x.waves[2].signals.mature++ },
    (x: EtfBook) => { x.waves[1].signals.net++ },
    (x: EtfBook) => { x.profits.all.peak++ },
    (x: EtfBook) => { x.profits.turn.next++ },
    (x: EtfBook) => { x.profits.open++ },
    (x: EtfBook) => { x.trials.standard[0].result.curve[0]-- },
    (x: EtfBook) => { x.trials.slip[1].result.frictions++ },
    (x: EtfBook) => { x.trials.standard[4].result.dd = .1 },
    (x: EtfBook) => { x.trials.standard[3].impact.added_net++ },
    (x: EtfBook) => { x.trials.delay[2].info.reserve++ },
    (x: EtfBook) => { x.trials.delay.reverse() },
  ]) {
    const bad = fixture()
    mutate(bad.books.etf21)
    expect(() => validateEtf(bad, reference, period)).toThrow()
  }
})
it('uses calendar contributions rather than adding cumulative daily differences', () => {
  expect(differences(['2025-12-30', '2025-12-31', '2026-01-01', '2026-02-15'],
    [301000.01, 301000.02, 301500, 303000], [300000, 300000, 303000, 303200])).toEqual({
    years: [{ year: '2025', value: 1000.02 }, { year: '2026', value: -1200.02 }],
    best: '2026-02', contribution: 1300, without: -1500,
  })
})
it('keeps incomplete windows separate, switches the comparison and shows the active reference curve', async () => {
  const report = fixture()
  report.books.etf30.waves[1].windows[0].capture = .7
  const view = mount(EtfStudy, { props: { report }, global: { stubs: { RouterLink: true } } })
  const find = (name: string) => view.findAll('button').find(b => b.text() === name)!
  expect(view.text()).toContain('60.00%')
  await view.get('input[type=range]').setValue('19')
  expect(view.text()).toContain('无法计算覆盖比例')
  await find('纯 ETF 30 万').trigger('click')
  expect(view.text()).toContain('70.00%')
  await find('利润回吐在哪').trigger('click')
  expect(view.text()).toContain('提前卖少赚 10.00 元')
  await find('从未涨到 10%').trigger('click')
  expect(view.text()).toContain('没有已平仓交易')
  await find('换个卖法会怎样').trigger('click')
  expect(view.findAll('svg path')).toHaveLength(3)
  await find('信号卖出晚一天').trigger('click')
  expect(view.text()).toContain('强势延长 · 信号卖出晚一天')
  await view.get('button.line').trigger('click')
  expect(view.findAll('svg path')).toHaveLength(2)
})
