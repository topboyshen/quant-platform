import { enableAutoUnmount, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { comparisons, contributions, difference, driverCsv, driverReport, efficiency, months, validateDrivers, type DriverReport, type Path } from './driverReport'
import type { Catalog } from './resultLibrary'
import type { SeatReport } from './seatReport'
import DriverStudy from './DriverStudy.vue'

vi.mock('vue-router', () => ({ useRoute: () => ({ query: {} }) }))
enableAutoUnmount(afterEach)
afterEach(() => vi.unstubAllGlobals())

const sha = '3'.repeat(64)
const dates = ['2025-12-31', '2026-01-05', '2026-01-06', '2026-02-10']
function paths(): Path[] {
  return Array.from({ length: 16 }, (_, n) => ({
    result: {
      label: 'd' + String(n).padStart(2, '0'), curve: [299400, 299400, 299400, 289800],
      gross: 0, frictions: 0, overhead: 5400, time_cost: 4800, net: -10200, etf_gain: 0, stock_gain: 0,
      trades_etf: 0, trades_stock: 0, dd: .034, drop: 10200,
    },
    info: {
      attempts: 135, expired: 0, pending: 0, deferred: 0, buys: 0, retries: 0,
      retry_buys: 0, retry_pending: 0, protected: 0, capital_days: 0, volume: 0, commission: 0,
      slippage: 0, stock_cost: 0, stock_open: 0, stock_locked: 0, locked_gain: 0, reserve: -10200,
    },
  }))
}
function fixture(): DriverReport {
  const create = () => ({ standard: paths(), slip: paths(), late: paths(), both: paths() })
  return { version: 1, signals: 135, reference: sha, dates, eligible: dates[0],
    books: { base: create(), etf21: create(), etf30: create() } }
}
const anchor = fixture() as unknown as SeatReport

it('works with older catalogs without requesting an unpublished aggregate', async () => {
  vi.stubGlobal('fetch', vi.fn())
  await expect(driverReport({ seats: sha } as Catalog, new AbortController().signal)).rejects.toThrow('还没有发布')
  expect(fetch).not.toHaveBeenCalled()
})
it('links all execution groups to the same data, costs, schedule and prior accounts', () => {
  expect(validateDrivers(fixture(), sha, anchor)).toBeTruthy()
  const edits: ((ps: Path[]) => void)[] = [
    ps => ps.pop(),
    ps => { ps[15].info.capital_days = 1 },
    ps => { ps[4].info.protected = 1 },
    ps => { ps[0].info.reserve-- },
    ps => { ps[3].info.deferred++ },
    ps => { ps[8].info.retry_pending++ },
    ps => { ps[10].result.curve[1]-- },
    ps => { ps[13].info.slippage++ },
    ps => { ps[7].info.stock_open = 1 },
    ps => { ps[5].result.label = 'd12' },
  ]
  for (const edit of edits) {
    const doc = fixture()
    edit(doc.books.etf30.slip)
    expect(() => validateDrivers(doc, sha, anchor)).toThrow()
  }
})
it('uses cents for month-on-month relative changes, including a partial final month', () => {
  const [base, path] = paths()
  path.result.curve = [299390, 299590, 299500.61, 289830.02]
  const m = months(dates, path.result, base.result)
  expect(m.values.map(v => v.value)).toEqual([-10, 110.61, -70.59])
  expect(m.largest.month).toBe('2026-01')
  expect(m.excluding).toBe(-80.59)
  expect([m.a, m.b, m.behind]).toEqual([-10, 40.02, 2])
})
it('divides a joint benefit equally and never counts a tie as an improvement', () => {
  const doc = fixture(), rows = doc.books.base.standard
  rows.forEach(({ result: r }, i) => {
    if ((i & 12) === 12) { r.net += 1200; r.etf_gain += 1500; r.stock_gain -= 300; r.dd -= .02 }
  })
  const parts = contributions(rows)
  expect(parts.map(p => p.paired)).toEqual([0, 0, 4, 4])
  expect(parts.map(p => Math.round(p.net))).toEqual([0, 0, 600, 600])
  expect(parts[2].stock).toBeCloseTo(-150)
  expect(parts[3].etf).toBeCloseTo(750)
  expect(parts.reduce((s, p) => s + p.net, 0)).toBeCloseTo(difference(rows[15], rows[0]).net)
  expect(comparisons(doc, 12).filter(p => p.both)).toHaveLength(1)
  expect(efficiency(rows[0])).toBeNull()
  rows[12].info.capital_days = 600000
  expect(efficiency(rows[12])).toBe(500)
})
it('compares the amounts printed on the two accounts to the cent', () => {
  const [base, path] = paths()
  base.result.etf_gain = 30.114
  path.result.etf_gain = 25.116
  expect(difference(path, base).etf).toBe(-4.99)
})

it('exports each budget, execution and rule exactly once', () => {
  const csv = driverCsv(fixture()).trim().split('\r\n')
  expect(csv).toHaveLength(193)
  expect(new Set(csv.map(row => row.split(',').slice(0, 3).join(','))).size).toBe(193)
  expect(csv.every(line => line.split(',').length === 22)).toBe(true)
})
it('changes presets, switches, budgets and evidence without mutating the report', async () => {
  const report = fixture()
  const page = mount(DriverStudy, { props: { report }, global: { stubs: { RouterLink: true } } })
  expect(page.get('.pub-banner').text()).toContain('等空位＋保护利润')
  await page.get('button[aria-label="等突破"]').trigger('click')
  expect(page.get('.pub-banner').text()).toContain('等突破')
  await page.findAll('.presets button')[1].trigger('click')
  expect(page.get('.pub-banner').text()).toContain('四项全开')
  await page.get('select[aria-label="模拟资金分配"]').setValue('etf21')
  await page.get('select[aria-label="执行情景"]').setValue('both')
  const views = page.findAll('.views button')
  await views[2].trigger('click')
  expect(page.findAll('tr.chosen')[0].text()).toContain('滑点加倍')
  await views[1].trigger('click')
  expect(page.findAll('tbody tr')).toHaveLength(16)
  await page.findAll('tbody button')[0].trigger('click')
  expect(page.get('.pub-banner').text()).toContain('原顺序买入')
  await views[4].trigger('click')
  expect(page.text()).toContain('无持仓')
  expect(report).toEqual(fixture())
})
