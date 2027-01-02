import { enableAutoUnmount, flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../../api/client'
import { setAuthed } from '../../router'
import DecisionCenter from './DecisionCenter.vue'
import { allocation, decisionTitle, eventState, marketContext, type Daily } from './decision'
import { bands, stages } from './resultLibrary'
import type { Ledger } from './signalLedger'

vi.mock(import('../../api/client'), async original => ({ ...await original(), api: vi.fn() }))
vi.mock('../../router', () => ({ setAuthed: vi.fn() }))
vi.mock('vue-router', () => ({ useRouter: vi.fn(), useRoute: vi.fn() }))
enableAutoUnmount(afterEach)
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.resetAllMocks() })

const close = '2025-03-06', target = '2025-03-07'
function sample(): Daily {
  return {
    state: 'ready', close_day: close, for_day: target, as_of: close + 'T16:00:00+08:00', quality: 'pending',
    run_id: 23, scanned: 40, blocked_count: 0, risk: 'growth_blocked',
    watch: ['A','B'].map(code => ({ code, name: code, kind: 'daily', source: close, first: close })),
    market: { day: close, breadth: null, stocks: null, prices: { gap: .02, ret: .06,
      sectors: Array.from({ length: 9 }, (_, i) => ({
        code: String(500000+i), name: '行业样本' + i, gap: .04, ret: -.01 * (i + 1), strong: false, days: 2,
      })),
    } },
  }
}
function pending(d: Daily) {
  return {
    account: { complete: true, cash: 135000 }, coverage: { last_day: close }, as_of: d.as_of,
    rules: { notional: 100000 },
    rows: d.watch.map((s, i) => ({ ...s, run_id: d.run_id, decision_id: i, state: 'pending',
      trade_date: close, entry_date: target })),
  } as Ledger
}
it('merges triggers and limits full budgets to existing cash, without promising an execution', () => {
  const d = sample(), ledger = pending(d)
  expect(allocation(d, ledger)).toContain('待开盘 2 笔')
  expect(allocation(d, ledger)).toContain('覆盖 1 笔')
  ledger.rows[1].decision_id = 0
  expect(allocation(d, ledger)).toContain('待开盘 1 笔')
  ledger.account.cash = 99999
  expect(allocation(d, ledger)).toContain('覆盖 0 笔')
  d.as_of = target + 'T09:30:00+08:00'
  expect(allocation(d, ledger)).toContain('等待模拟成交')
})
it('never budgets repeated, mismatched, pending evidence or stale attempts as new orders', () => {
  const d = sample(), ledger = pending(d)
  ledger.rows[1].run_id++
  expect(allocation(d, ledger)).toContain('待核对')
  expect(eventState(d, d.watch[1], ledger)).toBe('账本待核对')
  ledger.rows[1].run_id--
  ledger.account.complete = false
  expect(allocation(d, ledger)).toContain('待核对')
  d.watch.forEach(s => { s.first = s.source = '2025-03-04' })
  expect(allocation(d)).toContain('无需为本批次')
  expect(decisionTitle(d)).toContain('重复提醒')
  d.quality = 'warning'
  expect(decisionTitle(d)).toContain('检查有异常')
})
it('never combines an old account with a new signal or proposes budgets against a risk warning', () => {
  const d = sample(), l = pending(d)
  l.rows[1].entry_date = '2025-03-10'
  expect(allocation(d, l)).toContain('待核对')
  l.rows[1].entry_date = target
  l.coverage.last_day = '2025-03-05'
  expect(allocation(d, l)).toContain('待核对')
  l.coverage.last_day = close
  for (const risk of ['warning', 'critical', 'unavailable', undefined]) {
    expect(allocation({ ...d, risk }, l)).toContain('暂停展示')
  }
  expect(allocation({ ...d, quality: 'warning' }, l)).toContain('暂停展示')
  expect(allocation({ ...d, macro_incomplete: true }, l)).toContain('暂停展示')
})
it('rejects stale snapshots, missing proxies, unordered and duplicate industry prices', () => {
  const d = sample(), m = d.market!, rows = m.prices!.sectors
  expect(marketContext(d)).toBe(m)
  expect(marketContext({ ...d, market: { ...m, day: target } })).toBeUndefined()
  rows.reverse()
  expect(marketContext(d)).toBeUndefined()
  rows.reverse()
  rows[0] = rows[1]
  expect(marketContext(d)).toBeUndefined()
  rows.pop()
  expect(marketContext(d)).toBeUndefined()
})
function show(d: Daily, ok = true) {
  vi.mocked(api).mockImplementation(async path => {
    if (path.endsWith('?center=1')) return d
    throw new Error('no ledger')
  })
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({
    version: 1, combined: 'a'.repeat(64), conclusion: '两段历史模拟', assumptions: '费用', mechanics: '规则',
    stages: stages.map(slug => ({ slug, title: slug, sha256: 'a'.repeat(64), metric:'参考', value:'1', action: '查看' })),
    highlights: bands.map(band => ({ band, start: close, end: target, net: 0, dd: 0, drop: 0, fundNet: 0, cashDrop: 0, windows: 1, covered: 0 })),
  }), { status: ok ? 200 : 503 })))
  return mount(DecisionCenter, { global: { stubs: { RouterLink: RouterLinkStub } } })
}
async function openHistory(w: ReturnType<typeof show>) {
  const details = w.get<HTMLDetailsElement>('details.history')
  details.element.open = true
  await details.trigger('toggle')
  await flushPromises()
}
it('keeps signals and warnings visible while loading all thirteen stages only on demand', async () => {
  const d = sample()
  d.watch[0] = { ...d.watch[0], kind: 'weekly_macd_golden_cross', source: '2025-02-28' }
  const w = show(d)
  await flushPromises()
  expect(fetch).not.toHaveBeenCalled()
  expect(w.findAllComponents(RouterLinkStub).find(link => link.props('to') === '/research/combined')?.text())
    .toContain('ETF 21 万与个股 9 万')
  expect(w.get<HTMLDetailsElement>('details.history').element.open).toBe(false)
  expect(w.get<HTMLDetailsElement>('details.industry').element.open).toBe(false)
  expect(w.get('.market > [role="status"]').text()).toContain('未列出个股排名')
  expect(w.get('.signal').text()).toContain('数据日 2025-02-28')
  expect(w.text()).toContain('成长类信号受限')
  expect(w.text()).toContain('账本待核对')
  await w.get('.industry > summary').trigger('click')
  expect(w.text()).toContain('行业样本2')
  expect(w.text()).not.toContain('行业样本3')
  expect(w.text()).toContain('未确认强势')
  await openHistory(w)
  expect(w.text()).not.toContain('两段历史模拟')
  const links = w.findAllComponents(RouterLinkStub).map(l => l.props('to'))
  expect(links).toContain('/research/next')
  expect(links).toContain('/research/combined')
  expect(links).not.toContain('/research/combined?plan=legacy')
  expect(links).toContain('/research/results')
  for (const slug of stages) expect(links.filter(l => l === '/research/' + slug)).toHaveLength(1)
  await w.get('.history > summary').trigger('click')
  await openHistory(w)
  expect(fetch).toHaveBeenCalledTimes(1)
  await w.get('.ranks button').trigger('click')
  expect(w.text()).toContain('行业样本8')
})
it('estimates ETF costs inline without extra market or catalog reads', async () => {
  const w = show(sample())
  await flushPromises()
  expect(w.get<HTMLDetailsElement>('details.trial').element.open).toBe(false)
  await w.get('.trial > summary').trigger('click')
  await w.get('.trial input').setValue('100000')
  expect(w.get('.trade-costs').text()).toContain('99,900 份')
  expect(fetch).not.toHaveBeenCalled()
  expect(api).toHaveBeenCalledTimes(2)
})
it('retries a failed catalog independently from the signal and ledger feeds', async () => {
  const w = show(sample())
  vi.mocked(fetch).mockResolvedValueOnce(new Response('', { status: 503 }))
  await openHistory(w)
  expect(w.get('.history [role="alert"]').text()).toContain('历史研究未能核对')
  await w.get('.history button').trigger('click')
  await flushPromises()
  expect(w.findAll('.history .notes a')).toHaveLength(13)
  expect(fetch).toHaveBeenCalledTimes(2)
  expect(api).toHaveBeenCalledTimes(2)
})
it.each([401, 403])('redirects an expired history session on HTTP %i', async status => {
  const replace = vi.fn(), fullPath = '/research/decision'
  vi.mocked(useRouter).mockReturnValue({ replace } as unknown as ReturnType<typeof useRouter>)
  vi.mocked(useRoute).mockReturnValue({ fullPath } as ReturnType<typeof useRoute>)
  const w = show(sample())
  vi.mocked(fetch).mockResolvedValueOnce(new Response('', { status }))
  await openHistory(w)
  expect(setAuthed).toHaveBeenCalledWith(false)
  expect(replace).toHaveBeenCalledWith({ name: 'login', query: { redirect: fullPath } })
})
it('cancels a pending history request on navigation, ignoring late auth failures', async () => {
  const w = show(sample())
  let finish!: (res: Response) => void
  vi.mocked(fetch).mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
  await openHistory(w)
  await openHistory(w)
  expect(fetch).toHaveBeenCalledTimes(1)
  const signal = vi.mocked(fetch).mock.calls[0][1]?.signal
  w.unmount()
  expect(signal?.aborted).toBe(true)
  finish(new Response('', { status: 401 }))
  await flushPromises()
  expect(setAuthed).not.toHaveBeenCalled()
})
it('clears both lists at the exchange close even when historical files fail', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout','clearTimeout'] })
  const d = sample()
  d.as_of = target + 'T14:59:59+08:00'
  const w = show(d, false)
  await flushPromises()
  await openHistory(w)
  expect(w.text()).toContain('历史研究未能核对')
  expect(w.text()).toContain('行业样本0')
  vi.mocked(api).mockResolvedValue({ state: 'waiting', watch: [], run_id: null, close_day: target, for_day:'2025-03-10', as_of:target+'T15:00:01+08:00' })
  await vi.advanceTimersByTimeAsync(1100)
  expect(w.text()).toContain('等待 2025-03-07')
  expect(w.text()).not.toContain('行业样本0')
  expect(w.text()).not.toContain('成长类信号受限')
})
