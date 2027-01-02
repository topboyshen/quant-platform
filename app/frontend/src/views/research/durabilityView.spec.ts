import { enableAutoUnmount, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import DurabilityStudy from './DurabilityStudy.vue'
import { variants, type DurabilityReport, type Pair, type Snapshot, type StudyGroup } from './durabilityReport'
import { compare, conditions, durabilityCsv, periods, rolling } from './durabilityView'
import { drawdown } from './resultLibrary'

const route = vi.hoisted(() => ({ query: {} as Record<string, string> }))
vi.mock('vue-router', () => ({ useRoute: () => route }))
enableAutoUnmount(afterEach)
afterEach(() => {
  route.query = {}
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

function snapshot(curve: number[]): Snapshot {
  const { dd, drop } = drawdown(curve, [])
  return { curve, dd, drop, net: curve[curve.length - 1] - 300000 }
}
const equal = snapshot([300000, 280000, 290000, 270000, 330000])
const success = { base: equal, plan: snapshot([300000, 290000, 300000, 280000, 331000.01]) }
const loss = { base: equal, plan: snapshot([300000, 280000, 290000, 260000, 320000]) }
function group(): StudyGroup {
  const paths = Object.fromEntries(variants.map(k => [k, k === 'raw' ? success : loss])) as StudyGroup['paths']
  return {
    month: '2026-02', paths,
    trade: { week: '2025-12-22', code: '510300', base: -1000, plan: 0 },
    winner: { week: '2026-01-05', code: '510500', base: 1500, plan: 2000 },
  }
}
function fixture(): DurabilityReport {
  const create = () => ({ standard: group(), slip: group(), late: group(), both: group() })
  const books = { base: create(), etf21: create(), etf30: create() }
  books.etf21.both.paths.joint = success
  return { version: 1, reference: '0'.repeat(64), books,
    dates: ['2024-12-31', '2025-01-02', '2025-12-31', '2026-01-05', '2026-02-02'], eligible: '2025-01-02' }
}
function view() {
  return mount(DurabilityStudy, { props: { report: fixture() }, global: { stubs: { RouterLink: true } } })
}

it('compares cent amounts and requires strict improvement in net profit and drawdown', () => {
  expect(compare(success)).toMatchObject({ net: 1000.01, both: true })
  expect(compare({ base: equal, plan: { ...success.plan, net: equal.net } }).both).toBe(false)
  expect(compare({ base: equal, plan: { ...success.plan, dd: equal.dd } }).both).toBe(false)
  expect(conditions(fixture(), 'joint').filter(row => row.both)).toHaveLength(1)
})

it('counts the first new year session against the last prior close and discards older peaks', () => {
  const [first, later] = periods(fixture(), success)
  expect(first.year).toBe('2025')
  expect(first.base.dd).toBeCloseTo(20000 / 300000)
  expect(later).toMatchObject({ year: '2026', start: '2026-01-05', end: '2026-02-02', net: -8999.99, both: false })
  expect(later.base.dd).toBeCloseTo(20000 / 290000)
  expect(later.plan.dd).toBeCloseTo(20000 / 300000)
})

it('starts rolling at eligibility, includes the last full window and excludes a partial window', () => {
  const report = fixture()
  report.dates = Array.from({ length: 122 }, (_, i) => new Date(Date.UTC(2025, 0, i + 1)).toISOString().slice(0, 10))
  report.eligible = report.dates[1]
  const pair: Pair = {
    base: snapshot([300000, ...Array(120).fill(290000), 300000]),
    plan: snapshot(Array(122).fill(300000)),
  }
  expect(rolling(report, pair)).toEqual({ total: 2, both: 1, rate: 0.5 })
  report.eligible = report.dates[3]
  expect(rolling(report, pair)).toEqual({ total: 0, both: 0, rate: null })
})

it('defaults to the joint exclusion and updates all panels from controls and table rows', async () => {
  const page = view()
  const banner = page.get('[aria-label="所选结果"]')
  expect(banner.text()).toContain('同时去掉贡献月和交易')
  expect(banner.text()).toContain('−10,000.00')
  expect(banner.text()).toContain('1 / 12')
  await page.get('[aria-label="模拟资金分配"]').setValue('etf21')
  await page.get('[aria-label="执行情景"]').setValue('both')
  expect(banner.text()).toContain('+1,000.01')
  await page.get('[aria-label="剔除口径"]').setValue('winner')
  expect(page.text()).toContain('510500')
  await page.get('[aria-label="剔除前后对比"] button').trigger('click')
  expect(banner.text()).toContain('12 / 12')
  expect(page.text()).toContain('510300')
  expect(page.text()).toContain('模拟账户沿用原规则')
  expect(page.text()).toContain('暂无完整区间')
})

it('honors shared URLs, allows switching conditions in the comparison and rejects unknown keys', async () => {
  route.query = { book: 'etf21', cost: 'both', case: 'joint' }
  const page = view()
  expect(page.get('.pub-banner').text()).toContain('+1,000.01')
  await page.get('[aria-label="执行情景对比"] button').trigger('click')
  expect(page.get('.pub-banner').text()).toContain('−10,000.00')
  route.query = { book: 'constructor', cost: 'toString', case: 'skipMonth' }
  expect(view().get('.pub-banner').text()).toContain('重排资金后再去贡献月')
})

it('downloads a full CSV including scenario pairs, years and rolling counts', async () => {
  const csv = durabilityCsv(fixture())
  const [header, ...rows] = csv.trim().split('\r\n')
  expect(csv.charCodeAt(0)).toBe(0xfeff)
  expect(rows).toHaveLength(132)
  expect(new Set(header.split(',')).size).toBe(header.split(',').length)
  expect(rows.every(row => row.split(',').length === header.split(',').length)).toBe(true)
  expect(header).toContain('2026盈亏差（元）')
  expect(header).toContain('窗口同时改善数')
  expect(rows[0]).toContain('30000.00,31000.01,1000.01')
  vi.useFakeTimers()
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined)
  const createObjectURL = vi.fn(() => 'blob:local')
  const revokeObjectURL = vi.fn()
  vi.stubGlobal('URL', { createObjectURL, revokeObjectURL })
  const page = view()
  await page.get('footer button').trigger('click')
  expect(click).toHaveBeenCalledOnce()
  expect(createObjectURL).toHaveBeenCalledOnce()
  vi.runOnlyPendingTimers()
  expect(revokeObjectURL).toHaveBeenCalledWith('blob:local')
})
