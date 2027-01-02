import { afterEach, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { allocatedPortfolio, curveCsv, type AllocationReport } from './allocatedPortfolio'
import { researchRoutes } from './pages'
import ResearchLayout from './ResearchLayout.vue'
import { bands, base, catalog, models, portfolio, stages, study, type Catalog } from './resultLibrary'

const digest = '00'.repeat(32)
const signal = new AbortController().signal
function index(): Catalog {
  return {
    version: 1, combined: digest, conclusion: 'sample', assumptions: 'example', mechanics: 'example',
    highlights: bands.map(band => ({ band, start: '2025-01-02', end: '2025-01-03', net: 0, drop: 0, dd: 0, cashDrop: 0, fundNet: 0, covered: 1, windows: 1 })),
    stages: stages.map(slug => ({ slug, title: slug, sha256: digest, value: '1', metric: 'm', finding: 'f', action: 'note' })),
  }
}
function mockBody(data: unknown, status = 200) {
  const fetch = vi.fn(async () => new Response(JSON.stringify(data), { status }))
  vi.stubGlobal('fetch', fetch)
  return fetch
}
function mockPlan() {
  const period = () => ({
    dates: ['2025-01-02', '2025-01-03'], count: 1, gap: 0, covered: 1,
    scenarios: Object.keys(models).map(model => ({
      model, start: '2025-01-02', end: '2025-01-03', n: 2, net: 0, drop: 0, dd: 0, account_drop: 0, etf: 150000, stocks: 150000,
      reserve: 0, gross: 0, wealth: 300000, account_dd: 0, etf_gain: 0, stock_gain: 0,
      initial: 0, monthly: 0, months: 0, wins: 0, cagr: 0, med_month: 0, mean_invested: 0, due: 0,
      etf_comm: 0, etf_slip: 0, stock_commission: 0, stock_stamp: 0, stock_slippage: 0, stock_tax: 0, stock_transfer: 0, frictions: 0, overhead: 0, time_cost: 0, economic: 300000, curve: [300000, 300000],
    })),
  })
  vi.stubGlobal('crypto', { subtle: { digest: async () => new Uint8Array(32).buffer } })
  return { recent: period(), early: period() }
}
enableAutoUnmount(afterEach)
afterEach(() => vi.unstubAllGlobals())

it('requests only the selected study as a same-origin, noncached archive with its original digest', async () => {
  const fetch = mockBody(index())
  const data = await catalog(signal)
  const file = await study(data.stages[12], signal)
  expect(file.name).toBe('competition-' + digest + '.json.gz')
  expect(fetch).toHaveBeenCalledTimes(2)
  expect(fetch).toHaveBeenLastCalledWith(base + 'competition.json.gz',
    { signal, cache: 'no-store', credentials: 'same-origin', redirect: 'error' })
})
it('preserves unauthenticated responses for login and never issues arbitrary file requests', async () => {
  const fetch = mockBody({}, 401)
  await expect(catalog(signal)).rejects.toMatchObject({ status: 401 })
  await expect(study({ ...index().stages[0], slug: '../other' }, signal)).rejects.toThrow()
  expect(fetch).toHaveBeenCalledTimes(1)
})
it('refuses a misordered library and a truncated catalog', async () => {
  const data = index()
  data.stages.reverse()
  mockBody(data)
  await expect(catalog(signal)).rejects.toThrow()
  mockBody({ ...index(), stages: [] })
  await expect(catalog(signal)).rejects.toThrow()
})
it('accepts complete reconciled histories and rejects an untrusted digest', async () => {
  const data = mockPlan()
  mockBody(data)
  await expect(portfolio(index(), signal)).resolves.toEqual(data)
  await expect(portfolio({ ...index(), combined: '11'.repeat(32) }, signal)).rejects.toThrow()
})
it('rejects a cost discrepancy, missing days and a duplicate scenario', async () => {
  for (const problem of ['cost', 'path', 'scenario']) {
    const data = mockPlan()
    const s = data.early.scenarios[0]
    if (problem === 'cost') s.frictions = 1
    if (problem === 'path') s.curve.pop()
    if (problem === 'scenario') s.model = 'fund'
    mockBody(data)
    await expect(portfolio(index(), signal)).rejects.toThrow()
  }
})

it('identifies changed balances, fees, dates, drawdowns and impossible withdrawals', async () => {
  for (const [patch, field] of [
    [{ wealth: 300001 }, '期末余额'],
    [{ etf_comm: 1 }, '费用分项'],
    [{ stock_stamp: 2, stock_tax: -2 }, '期初资金或费用'],
    [{ time_cost: 1 }, '月度开支'],
    [{ curve: [298000, 300000] }, '最大回撤'],
  ] as const) {
    const data = mockPlan()
    Object.assign(data.recent.scenarios[1], patch)
    mockBody(data)
    await expect(portfolio(index(), signal)).rejects.toThrow(field)
  }
  for (const gap of [-1, 360001]) {
    const data = mockPlan()
    data.early.gap = gap
    mockBody(data)
    await expect(portfolio(index(), signal)).rejects.toThrow('年度提款缺口')
  }
  const data = mockPlan()
  data.early.dates[0] = data.early.dates[1]
  mockBody(data)
  await expect(portfolio(index(), signal)).rejects.toThrow('交易日期')
})

function allocation(): AllocationReport {
  const recent = {
    label: '全成本', curve: [310000, 300000, 314000], gross: 15100, frictions: 100, net: 14000,
    overhead: 600, time_cost: 400, dd: .03225806, drop: 10000,
    etf_gain: 10000, stock_gain: 5000, trades_etf: 3, trades_stock: 1,
  }
  const early = {
    ...recent, curve: [299000, 294000, 296000], gross: -2900, net: -4000, dd: .02, drop: 6000,
    etf_gain: 2000, stock_gain: -5000,
  }
  const withoutExpenses = { label: '仅交易费用', overhead: 0, time_cost: 0 }
  return {
    version: 1, capital: 300000, etf_limit: 210000, stock_limit: 90000,
    source: '合成样本', assumptions: '假设开支', limitations: '仅用于测试',
    periods: [
      { label: '近期', dates: ['2025-01-06', '2025-01-07', '2025-01-08'], scenarios: [
        recent, { ...recent, ...withoutExpenses, curve: [310000, 310000, 315000], net: 15000, dd: 0, drop: 0 },
      ] },
      { label: '早期', dates: ['2019-01-07', '2019-01-08', '2019-01-09'], scenarios: [
        early, { ...withoutExpenses, curve: [300000, 300000, 300000], net: 0, dd: 0, drop: 0,
          gross: 0, frictions: 0, etf_gain: 0, stock_gain: 0, trades_etf: 0, trades_stock: 0 },
      ] },
    ],
  }
}

it('refuses absent, unsigned, unauthenticated and unreconciled 21/9 histories', async () => {
  const fetch = mockBody(allocation())
  const read = (allocation = digest) => allocatedPortfolio({ ...index(), allocation }, signal)
  await expect(allocatedPortfolio(index(), signal)).rejects.toThrow('尚未发布')
  await expect(read('../other')).rejects.toThrow('组合摘要')
  expect(fetch).not.toHaveBeenCalled()
  vi.stubGlobal('crypto', { subtle: { digest: async () => new Uint8Array(32).buffer } })
  await expect(read('ff'.repeat(32))).rejects.toThrow()
  mockBody({}, 403)
  await expect(read()).rejects.toMatchObject({ status: 403 })
  for (const [patch, field] of [
    [{ trades_etf: -1 }, '交易笔数'],
    [{ stock_gain: 5000.01 }, '组合盈亏拆解'],
    [{ time_cost: 0 }, '组合盈亏拆解'],
    [{ frictions: -1 }, '盈亏和费用'],
    [{ curve: [310000, 314000] }, '逐日净值'],
    [{ curve: [310000, 300000, 314000.01] }, '逐日净值'],
    [{ dd: .03 }, '最大回撤'],
    [{ drop: 9999.99 }, '最大回撤'],
    [{ label: '仅交易费用' }, '测算情景'],
  ] as const) {
    const data = allocation()
    Object.assign(data.periods[0].scenarios[0], patch)
    mockBody(data)
    await expect(read()).rejects.toThrow(field)
  }
  const data = allocation()
  mockBody({ ...data, etf_limit: 300000 })
  await expect(read()).rejects.toThrow('资金上限')
  mockBody({ ...data, periods: [...data.periods].reverse() })
  await expect(read()).rejects.toThrow('历史区间顺序')
  data.periods[1].dates[0] = data.periods[1].dates[1]
  mockBody(data)
  await expect(read()).rejects.toThrow('交易日期')
})

it('compares net results in the authenticated report and keeps older scenarios on a separate link', async () => {
  const current = allocation()
  // Switching to a longer history must update the native range maximum before its value.
  const earlier = current.periods[1]
  earlier.dates.unshift('2019-01-04')
  for (const scenario of earlier.scenarios) scenario.curve.unshift(300000)
  const files: Record<string, unknown> = {
    [base + 'catalog.json']: { ...index(), allocation: digest },
    [base + 'allocation.json']: current, [base + 'combined.json']: mockPlan(),
  }
  const fetch = vi.fn(async (url: string) => new Response(JSON.stringify(files[url])))
  vi.stubGlobal('fetch', fetch)
  const navigation = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/research', component: ResearchLayout, children: researchRoutes },
  ] })
  await navigation.push('/research/combined')
  const w = mount(RouterView, { global: { plugins: [navigation] } })
  await flushPromises()
  expect(fetch).toHaveBeenCalledTimes(2)
  expect(fetch).toHaveBeenLastCalledWith(base + 'allocation.json', {
    signal: expect.any(AbortSignal), cache: 'no-store', credentials: 'same-origin', redirect: 'error',
  })
  expect(w.text()).toContain('仅用于测试')
  expect(w.get('.intervals').text()).toContain('+14,000.00')
  expect(w.get('.intervals').text()).toContain('−4,000.00')
  expect(w.text()).toContain('2025-01-06 到 2025-01-07')
  expect(w.text()).toContain('2025-01-08 回到前高')
  expect(w.find('a[download]').exists()).toBe(false)
  await w.get('input[type=range]').setValue(1)
  expect(w.get('.legend').text()).toContain('3.23%')
  await w.get('.intervals button:last-child').trigger('click')
  expect(w.get<HTMLInputElement>('input[type=range]').element.value).toBe('3')
  expect(w.get('.legend').text()).toContain('2019-01-09')
  expect(w.text()).toContain('期初 到 2019-01-08')
  expect(w.get('.legend').text()).toContain('296,000.00')
  await w.get('.pub-options button:last-child').trigger('click')
  expect(w.get('dl dd').text()).toBe('0.00')
  expect(w.get('.intervals button:last-child').text()).toContain('没有成交，仅计成本，无法评价策略表现')
  await w.get('.intervals button:first-child').trigger('click')
  expect(w.text()).toContain('均未低于前高')
  expect(fetch).toHaveBeenCalledTimes(2)
  const legacy = '/research/combined?plan=legacy'
  expect(w.get('a[href$="?plan=legacy"]').attributes('href')).toBe(legacy)
  await navigation.push(legacy)
  await flushPromises()
  expect(fetch.mock.calls[3][0]).toBe(base + 'combined.json')
  expect(w.get('h1').text()).toContain('旧版')
  expect(w.get('a[download]').text()).toContain('旧版')
  files[base + 'catalog.json'] = index()
  await navigation.push('/research/combined')
  await flushPromises()
  expect(w.get('[role=alert]').text()).toContain('尚未发布')
  expect(w.find('a[download]').exists()).toBe(false)
  expect(fetch).toHaveBeenCalledTimes(5)
})

it('exports the selected curve with pre-fee capital, signed net profit and drawdowns from the running peak', () => {
  const { dates, scenarios } = allocation().periods[1]
  expect(curveCsv(dates, scenarios[0].curve).split('\r\n').slice(1)).toEqual([
    '期初,300000.00,0.00,0.0000', '2019-01-07,299000.00,-1000.00,0.3333',
    '2019-01-08,294000.00,-6000.00,2.0000', '2019-01-09,296000.00,-4000.00,1.3333', '',
  ])
})

function comparisonFixture() {
  const report = allocation()
  report.version = 2
  for (const p of report.periods) {
    const base = p.scenarios[0]
    const labels = ['全成本', '每月千元成本', '预留期末卖出费', '限制成长']
    const pure = () => labels.map(label => ({ ...base, label, etf_gain: base.etf_gain + base.stock_gain, stock_gain: 0, trades_stock: 0 }))
    p.scenarios = [...labels, '除权核清假设'].map(label => ({ ...base, label }))
    p.comparison = {
      etf21: pure(), etf30: pure(),
      retry: { ...base, label: '仅跌停顺延' }, both: { ...base, label: '核清除权并顺延' },
      impact: { actions: 1, limits: 1, marked: -50, sold: 100, added: 1, added_net: -200, displaced: 1, displaced_net: -50 },
    }
  }
  return report
}

it('rechecks ETF-only budgets, common costs, exit attribution and data versions before display', async () => {
  vi.stubGlobal('crypto', { subtle: { digest: async () => new Uint8Array(32).buffer } })
  const data = comparisonFixture()
  const read = () => {
    mockBody(data)
    return allocatedPortfolio({ ...index(), allocation: digest }, signal)
  }
  await expect(read()).resolves.toEqual(data)
  const c = data.periods[0].comparison!
  c.etf21[0].trades_stock++
  await expect(read()).rejects.toThrow('纯 ETF 个股归因')
  c.etf21[0].trades_stock--
  c.both.overhead++
  c.both.time_cost--
  await expect(read()).rejects.toThrow('对照开支')
  c.both.overhead--
  c.both.time_cost++
  c.impact.displaced_net = 50
  await expect(read()).rejects.toThrow('退出盈亏归因')
  c.impact.displaced_net = -50
  c.etf30.reverse()
  await expect(read()).rejects.toThrow('纯 ETF 情景')
  c.etf30.reverse()
  data.version = 1
  await expect(read()).rejects.toThrow('对照版本')
  data.version = 2
  delete data.periods[1].comparison
  await expect(read()).rejects.toThrow('对照情景')
})

it('selects a comparison without mixing the cost controls, original account or prior period', async () => {
  const data = comparisonFixture()
  const c = data.periods[0].comparison!
  c.etf21[1] = { ...c.etf21[1], curve: [310000, 300000, 313900], overhead: 700, net: 13900 }
  const files: Record<string, unknown> = {
    [base + 'catalog.json']: { ...index(), allocation: digest },
    [base + 'allocation.json']: data,
  }
  data.periods[0].scenarios[1] = { ...data.periods[0].scenarios[1], curve: [310000, 300000, 313900], overhead: 700, net: 13900 }
  c.etf30[1] = { ...c.etf21[1] }
  const fetch = vi.fn(async (url: string) => new Response(JSON.stringify(files[url])))
  vi.stubGlobal('fetch', fetch)
  vi.stubGlobal('crypto', { subtle: { digest: async () => new Uint8Array(32).buffer } })
  const navigation = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/research', component: ResearchLayout, children: researchRoutes },
  ] })
  await navigation.push('/research/combined')
  const w = mount(RouterView, { global: { plugins: [navigation] } })
  await flushPromises()
  expect(w.findAll('.rows button')).toHaveLength(3)
  await w.get('.comparison select').setValue('1')
  await w.get('.rows button:nth-of-type(2)').trigger('click')
  expect(w.get('#period-detail').text()).toContain('只买 ETF · 21 万 · 每月千元成本')
  expect(w.get('.legend').text()).toContain('313,900.00')
  await w.get('.tabs button:nth-child(2)').trigger('click')
  expect(w.findAll('.rows button')).toHaveLength(4)
  expect(w.get('.finding').text()).toContain('+150.00')
  expect(w.get('.legend').text()).toContain('314,000.00')
  await w.get('.rows button:last-child').trigger('click')
  await w.get('.range button:last-child').trigger('click')
  expect(w.get('#period-detail').text()).toContain('早期 · 两项都处理')
  expect(w.get('.legend').text()).toContain('296,000.00')
  await w.get('.tabs button:first-child').trigger('click')
  expect(w.get('#period-detail').text()).toContain('现行组合 · 每月千元成本')
  expect(fetch).toHaveBeenCalledTimes(2)
})
