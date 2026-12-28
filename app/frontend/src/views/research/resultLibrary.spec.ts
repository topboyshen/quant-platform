import { afterEach, expect, it, vi } from 'vitest'
import { bands, base, catalog, models, portfolio, stages, study, type Catalog } from './resultLibrary'

const digest = '00'.repeat(32)
const signal = new AbortController().signal
function index(): Catalog {
  return {
    version: 1, combined: digest, conclusion: 'sample', assumptions: 'example', mechanics: 'example',
    highlights: bands.map(band => ({ band, start: 'a', end: 'b', net: 0, drop: 0, dd: 0, cashDrop: 0, fundNet: 0, covered: 1, windows: 1 })),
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
    dates: ['a', 'b'], count: 1, gap: 0, covered: 1,
    scenarios: Object.keys(models).map(model => ({
      model, start: 'a', end: 'b', n: 2, net: 0, drop: 0, dd: 0, account_drop: 0, etf: 150000, stocks: 150000,
      reserve: 0, gross: 0, frictions: 0, overhead: 0, time_cost: 0, economic: 300000, curve: [300000, 300000],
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
