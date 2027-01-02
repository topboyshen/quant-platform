import { enableAutoUnmount, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { cashFall, compare, methodKeys, outcomes, seatCsv, seatReport, validateSeats, type SeatReport, type SeatTrial } from './seatReport'
import type { EtfReport } from './etfReport'
import type { Catalog } from './resultLibrary'
import SeatStudy from './SeatStudy.vue'

vi.mock('vue-router', () => ({ useRoute: () => ({ query: {} }) }))
enableAutoUnmount(afterEach)
afterEach(() => vi.unstubAllGlobals())
const hash = 'c'.repeat(64)
const dates = ['2025-12-31', '2026-01-05']

function group(): SeatTrial[] {
  const impact = { common: 0, added: 0, added_net: 0, displaced: 0, displaced_net: 0 }
  return methodKeys.map(label => ({
    result: { label, curve: [270000, 300100], gross: 100, frictions: 0, overhead: 0, time_cost: 0, net: 100,
      etf_gain: 100, stock_gain: 0, drop: 30000, dd: .1, trades_etf: 1, trades_stock: 0 },
    info: { first: 1, prior: 1, same: 1, cash: 0, mature: 2, big_first: 0, big_same: 1, big_cash: 0, big_prior: 0,
      big_late: 0, waits: 0, swaps: 0, wait_buys: 0, swap_buys: 0, pending: 0, failed: 0, reserve: 100,
      volume: 0, slippage: 0, commission: 0, stock_cost: 0, stock_locked: 0, stock_open: 0, locked_gain: 0 },
    impact: { ...impact }, ranked: { ...impact },
  }))
}
const fixture = (): SeatReport => {
  const book = () => ({ standard: group(), slip: group(), lag: group(), both: group() })
  return { version: 1, reference: hash, dates, eligible: dates[0], books: { base: book(), etf21: book(), etf30: book() },
    single: { count: 1, better: 1, lower: 0, both: 0, filled: 1, median: 20, worst: 20, best: 20,
      cases: [{ day: dates[1], filled: true, delta: 20, dd: .15, drop: 45000 }] } }
}
const anchor = (() => {
  const entry = { result: group()[0].result, info: { reserve: 100, buys: 1 } }
  const book = { trials: { standard: [entry], slip: [entry] },
    waves: [{}, { signals: { total: 3, mature: 2, big: 1, bought: 0, slots: 1, cash: 0 } }] }
  return { dates, eligible: dates[0], books: { base: book, etf21: book, etf30: book } } as unknown as EtfReport
})()

it('keeps old catalogs usable and rejects an absent seat report without fetching', async () => {
  vi.stubGlobal('fetch', vi.fn())
  await expect(seatReport({ etf: hash } as Catalog, new AbortController().signal)).rejects.toThrow('尚未发布')
  expect(fetch).not.toHaveBeenCalled()
})

it('rejects inconsistent costs, orders, labels, attributions, drawdowns and anchors', () => {
  const doc = fixture()
  expect(validateSeats(doc, hash, anchor)).toBe(doc)
  expect(() => validateSeats(doc, 'd'.repeat(64), anchor)).toThrow()
  const edits: ((x: SeatTrial[]) => void)[] = [
    rows => rows.reverse(), rows => rows.pop(), rows => rows[0].result.curve[0]--,
    rows => rows[1].info.cash++, rows => rows[1].info.reserve--, rows => rows[2].info.volume += 30,
    rows => rows[2].info.swaps++, rows => rows[3].info.stock_locked++, rows => rows[6].info.big_late++,
    rows => rows[4].result.dd += .1, rows => rows[5].ranked.common++, rows => rows[4].impact.added++,
    rows => rows[0].info.commission++, rows => rows[2].result.frictions++,
  ]
  for (const edit of edits) {
    const x = fixture()
    edit(x.books.etf21.both)
    expect(() => validateSeats(x, hash, anchor)).toThrow()
  }
  doc.single.both++
  expect(() => validateSeats(doc, hash, anchor)).toThrow()
})

it('separates the largest yuan loss from the loss during the worst percentage decline', () => {
  expect(cashFall([270000, 500000, 460000.01])).toEqual({ amount: 39999.99, peak: 1, low: 2 })
  expect(cashFall([270000, 300100])).toEqual({ amount: 30000, peak: -1, low: 0 })
  const ref = group()[1].result
  const higherPeak = { ...ref, curve: [285000, 500000, 460000], dd: .08, drop: 40000, net: 160000 }
  expect(compare(higherPeak, ref)).toMatchObject({ both: true, lessCashLoss: false })
})

it('requires both strict improvements and compares each trial to its own cost and capital case', () => {
  const report = fixture()
  const ref = report.books.base.standard[1].result
  expect(compare({ ...ref, net: 101 }, ref).both).toBe(false)
  expect(compare({ ...ref, dd: .09 }, ref).both).toBe(false)
  const r = report.books.etf21.slip[2].result
  Object.assign(r, { dd: .05, net: 120, drop: 15000, curve: [285000, 300120] })
  const tests = outcomes(report, 'wait', 'rank')
  expect(tests.length).toBe(12)
  expect(tests.filter(x => x.both)).toEqual([{ book: 'etf21', cost: 'slip', net: 20, dd: -5, drop: -15000, both: true, lessCashLoss: true }])
  const csv = seatCsv(dates, r, ref)
  expect(csv).toContain('对照·只排序')
  expect(csv).toContain('2025-12-31,285000.00,270000.00,15000.00,5.0000,10.0000,15000.00,30000.00')
  expect(csv).toContain('2026-01-05,300120.00,300100.00,20.00,0.0000,0.0000')
})

it('keeps the one-change sample fixed while switching account, counterfactual and curve', async () => {
  const report = fixture()
  const view = mount(SeatStudy, { props: { report }, global: { stubs: { RouterLink: true } } })
  expect(view.find('.seat-hero').text()).toContain('排序择弱换仓')
  await view.findAll('.accounts button')[1].trigger('click')
  await view.get('select[aria-label="查看方案"]').setValue('wait')
  await view.findAll('[aria-label="选择比较基准"] button')[1].trigger('click')
  await view.get('select[aria-label="执行情景"]').setValue('both')
  await view.findAll('.seat-tabs button')[1].trigger('click')
  expect(view.get('.solo').text()).toContain('固定对照实验')
  expect(view.get('#seat-detail').text()).toContain('排序等空位')
  await view.findAll('.seat-tabs button')[2].trigger('click')
  expect(view.get('.legend').text()).toContain('只排序')
  expect(view.get('#seat-detail').text()).toContain('0.10%')
  expect(view.findAll('svg path')).toHaveLength(3)
})
