import { enableAutoUnmount, flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useRoute, useRouter } from 'vue-router'
import { setAuthed } from '../../router'
import { api, ApiError } from '../../api/client'
import NextSession from './NextSession.vue'
import { briefCounts, briefSummary, verifyBrief, type Ready } from './nextSession'

vi.mock('../../api/client', () => ({ api: vi.fn(), ApiError: class extends Error {} }))
vi.mock('../../router', () => ({ setAuthed: vi.fn() }))
vi.mock('vue-router', () => ({ useRoute: vi.fn(), useRouter: vi.fn() }))
enableAutoUnmount(afterEach)

function sample(): Ready {
  return {
    state: 'ready', for_day: '2025-01-07', close_day: '2025-01-06', as_of: '2025-01-06T15:32:00+08:00',
    scanned: 4, blocked_count: 1, quality: 'pending', run_id: 1,
    watch: [
      { name: '甲', code: 'A', source: '2025-01-03', first: '2025-01-03', kind: 'weekly_macd_golden_cross' },
      { name: '乙', code: 'B', source: '2025-01-03', first: '2025-01-06', kind: 'weekly_macd_golden_cross' },
    ],
  }
}
it('shows new and repeated signals without using any profitability or outcome data', () => {
  const b = sample()
  expect(verifyBrief(b)).toEqual(b)
  expect(briefCounts(b)).toEqual({ fresh: 1, repeats: 1 })
  expect(briefSummary(briefCounts(b))).toBe('新增 1 条信号')
  expect(briefSummary(briefCounts({ ...b, watch: [b.watch[0]] }))).toBe('没有新信号，1 条重复提醒')
  expect(briefSummary(briefCounts({ ...b, watch: [] }))).toBe('本次没有可列出的信号')
})
it('refuses stale dates and events from the future', () => {
  const b = sample()
  expect(() => verifyBrief({ ...b, for_day: b.close_day })).toThrow()
  expect(() => verifyBrief({ ...b, as_of: '2025-01-08T12:00:00+08:00' })).toThrow()
  expect(() => verifyBrief({ ...b, watch: [{ ...b.watch[0], first: b.for_day }] })).toThrow()
})
it('does not allow candidates when the calendar, run or data are missing', () => {
  for (const state of ['calendar', 'waiting', 'unverified'] as const) {
    expect(verifyBrief({ ...sample(), state, watch: [] }).state).toBe(state)
    expect(() => verifyBrief({ ...sample(), state })).toThrow()
  }
})
it('expires old observations at the exchange close and checks the local timestamp', () => {
  const b = sample()
  expect(verifyBrief({ ...b, as_of: '2025-01-07T14:59:59+08:00' }).state).toBe('ready')
  for (const as_of of ['2025-01-07T15:00:00+08:00', '2025-01-06T14:59:59+08:00', '2025-01-07T02:00:00Z']) {
    expect(() => verifyBrief({ ...b, as_of })).toThrow()
  }
  expect(() => verifyBrief({ ...b, for_day: '2025-02-29' })).toThrow()
})
it('allows two distinct triggers on one ETF but rejects duplicates and inconsistent counts', () => {
  const b = sample(), s = b.watch[0]
  const daily = { ...s, kind: 'volume_breakout_ma60' }
  expect(() => verifyBrief({ ...b, watch: [{ ...daily, first: b.close_day }] })).toThrow()
  const two = { ...b, scanned: 2, watch: [s, { ...daily, first: b.close_day, source: b.close_day }] }
  expect(verifyBrief(two).state).toBe('ready')
  expect(() => verifyBrief({ ...two, watch: [s, s] })).toThrow()
  expect(() => verifyBrief({ ...two, blocked_count: 2 })).toThrow()
  expect(() => verifyBrief({ ...b, blocked_count: -1 })).toThrow()
  expect(() => verifyBrief({ ...b, run_id: 0 })).toThrow()
})

describe('visible next-session page', () => {
  function page() {
    return mount(NextSession, { attachTo: document.body, global: { stubs: { RouterLink: RouterLinkStub } } })
  }
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
    vi.mocked(api).mockReset()
  })
  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
  })
  it.each(['pending', 'warning', 'ok'])('shows the list even when the independent data check is %s', async quality => {
    vi.mocked(api).mockResolvedValue({ ...sample(), quality })
    const view = page()
    await flushPromises()
    expect(view.get('[data-testid="next-decision"]').text()).toBe('新增 1 条信号')
    expect(view.get('[data-testid="data-quality"]').text()).toContain(
      quality === 'pending' ? '17:50' : quality === 'warning' ? '有异常' : '正常')
    const rows = view.findAll('.watch-row')
    expect(rows[0].text()).toContain('乙')
    expect(rows[0].text()).toContain('本次新增')
    expect(rows[1].text()).toContain('重复 · 首次 2025-01-03')
    expect(view.getComponent(RouterLinkStub).props('to')).toEqual({ path: '/signals', query: { run: 1 } })
    expect(view.text()).not.toMatch(/验证进度|暂不开新仓|新增实盘投入|准入/)
    expect(view.get('.trade-costs').isVisible()).toBe(true)
  })
  it('explains a mismatched source without presenting it as a zero-signal day', async () => {
    vi.mocked(api).mockResolvedValue({ ...sample(), state: 'unverified', issue: 'signal_source', watch: [] })
    const view = page()
    await flushPromises()
    expect(view.text()).toContain('来源日期')
    expect(view.text()).toContain('日线必须对应 2025-01-06')
    expect(view.findAll('.watch-row')).toHaveLength(0)
    expect(view.text()).not.toContain('本次没有可列出的信号')
  })
  it('clears old candidates at the close and refreshes only while visible', async () => {
    const afterClose = {
      state: 'waiting', watch: [], run_id: null, close_day: '2025-01-07', for_day: '2025-01-08',
      as_of: '2025-01-07T15:00:00+08:00',
    }
    const calls = vi.mocked(api)
      .mockResolvedValueOnce({ ...sample(), as_of: '2025-01-07T14:59:59+08:00' })
      .mockResolvedValueOnce(afterClose)
      .mockResolvedValueOnce({ ...afterClose, state: 'unverified' })
      .mockResolvedValueOnce({ ...sample(), ...afterClose, state: 'ready', run_id: 2 })
    const view = page()
    await flushPromises()
    expect(view.findAll('.watch-row')).toHaveLength(2)
    await vi.advanceTimersByTimeAsync(1000)
    expect(view.text()).toContain('等待本次收盘信号')
    expect(view.findAll('.watch-row')).toHaveLength(0)
    await vi.advanceTimersByTimeAsync(60_000)
    expect(view.text()).toContain('记录不完整')
    expect(view.get('.trade-costs').isVisible()).toBe(false)
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
    document.dispatchEvent(new Event('visibilitychange'))
    await vi.advanceTimersByTimeAsync(60_000)
    expect(calls).toHaveBeenCalledTimes(3)
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()
    expect(view.text()).toContain('本次没有可列出的信号')
    expect(calls).toHaveBeenCalledTimes(4)
    await vi.advanceTimersByTimeAsync(300_000)
    expect(calls).toHaveBeenCalledTimes(5)
    expect(view.text()).toContain('暂时无法读取最新收盘记录')
    calls.mockResolvedValueOnce(sample())
    await vi.advanceTimersByTimeAsync(60_000)
    expect(view.findAll('.watch-row')).toHaveLength(2)
    expect(calls.mock.calls.every(([path]) => path === '/research-library/session.json')).toBe(true)
  })

  it('rejects a response already past its exchange close while in flight', async () => {
    let elapsed = 0
    vi.spyOn(performance, 'now').mockImplementation(() => elapsed)
    vi.mocked(api).mockImplementationOnce(async () => {
      elapsed = 1100
      return { ...sample(), as_of: '2025-01-07T14:59:59+08:00' }
    })
    const view = page()
    await flushPromises()
    expect(view.find('.watch-row').exists()).toBe(false)
    expect(view.get('[role=alert]').text()).toContain('暂时无法读取')
  })

  it.each([401, 403])('clears the list on HTTP %i and stops polling until authentication', async status => {
    const replace = vi.fn(), fullPath = '/research/next'
    vi.mocked(useRouter).mockReturnValue({ replace } as unknown as ReturnType<typeof useRouter>)
    vi.mocked(useRoute).mockReturnValue({ fullPath } as ReturnType<typeof useRoute>)
    const calls = vi.mocked(api).mockResolvedValueOnce(sample())
      .mockRejectedValueOnce(Object.assign(new ApiError(status, 'expired'), { status }))
    const view = page()
    await flushPromises()
    expect(view.findAll('.watch-row')).toHaveLength(2)
    await vi.advanceTimersByTimeAsync(300_000)
    expect(view.find('.watch-row').exists()).toBe(false)
    expect(setAuthed).toHaveBeenCalledWith(false)
    expect(replace).toHaveBeenCalledWith({ name: 'login', query: { redirect: fullPath } })
    await vi.advanceTimersByTimeAsync(300_000)
    expect(calls).toHaveBeenCalledTimes(2)
  })
})
