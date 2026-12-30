import { afterEach, expect, it, vi } from 'vitest'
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
