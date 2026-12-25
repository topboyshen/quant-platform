import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { api } from '../api/client'
import Overview from './Overview.vue'

const push = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({ useRouter: () => ({ push }) }))
vi.mock('../api/client', () => ({ api: vi.fn() }))

it.each([
  { status: 'failed', gap: 'research_compare_fail', show: true },
  { status: 'warning', gap: 'research_compare_stale', show: false },
  { status: 'pending', gap: '', show: false },
])('separates current research and R10 results for $status', async ({ status, gap, show }) => {
  const metrics = { business_overall: 'PASS', notification_overall: 'FAIL' }
  vi.mocked(api).mockResolvedValueOnce({
    generated_at: new Date().toISOString(),
    modules: { research: { available: true, status, metrics, gaps: gap ? [gap] : [] } },
    same_day_failures: [], pending: [], recent_quality: [],
  })
  const wrapper = mount(Overview)
  try {
    await flushPromises()
    expect(wrapper.text().includes('业务比对 PASS')).toBe(show)
    expect(wrapper.text().includes('通知检查（R10） FAIL')).toBe(show)
    if (show) expect(wrapper.text()).toContain('研究比对未通过')
  } finally {
    wrapper.unmount()
  }
})

it('describes a missing scheduled comparison and incomplete score details', async () => {
  vi.mocked(api).mockResolvedValueOnce({
    generated_at: new Date().toISOString(),
    modules: { research: {
      available: true, status: 'warning', gaps: ['research_compare_missing', 'score_5d_incomplete', 'score_20d_incomplete'],
    } },
    same_day_failures: [], pending: [], recent_quality: [],
  })
  const wrapper = mount(Overview)
  try {
    await flushPromises()
    expect(wrapper.text()).toContain('缺少当日定时研究比对记录')
    expect(wrapper.text()).toContain('5 日评分明细未通过完整性检查')
    expect(wrapper.text()).toContain('20 日评分明细未通过完整性检查')
  } finally {
    wrapper.unmount()
  }
})

it('links the three evidence buttons to named pages and selects the relevant model', async () => {
  push.mockClear()
  vi.mocked(api).mockResolvedValueOnce({
    generated_at: new Date().toISOString(),
    modules: {
      market: { available: true, evidence: { api: '/api/market/health', job_run_id: 19 } },
      signals: { available: true, evidence: { api: '/api/signals/runs' }, metrics: { run_id: 20 } },
      research: { available: true, evidence: { api: '/api/research/etf-score', compare_job_run_id: 21 },
        gaps: ['score_5d_stale'], metrics: { feeds: { '5d': { run_id: 32 } } } },
    },
    same_day_failures: [], pending: [], recent_quality: [],
  })
  const wrapper = mount(Overview)
  try {
    await flushPromises()
    const buttons = wrapper.findAll('button').filter(b => b.text() === '查看证据')
    expect(buttons).toHaveLength(3)
    for (const button of buttons) await button.trigger('click')
    expect(push.mock.calls.map(c => c[0])).toEqual([
      { name: 'market', query: { job: 19 } },
      { name: 'signals-runs', query: { run: 20 } },
      { name: 'research-etf-score', query: { job: 21, horizon: 5, snapshot: 32 } },
    ])
  } finally { wrapper.unmount() }
})

it('labels missing evidence with its date and never links to unrelated history', async () => {
  vi.mocked(api).mockResolvedValueOnce({
    generated_at: new Date().toISOString(), today: '2026-12-26', business_date: '2026-12-25',
    modules: Object.fromEntries(['market', 'signals', 'research'].map(key => [
      key, { available: true, evidence: { api: '/api/' + key } },
    ])),
    same_day_failures: [], pending: [], recent_quality: [],
  })
  const wrapper = mount(Overview)
  try {
    await flushPromises()
    expect(wrapper.text()).not.toContain('查看证据')
    expect(wrapper.text()).toContain('2026-12-25 · 缺少 EOD 运行记录')
    expect(wrapper.text()).toContain('2026-12-25 · 缺少行情检查记录')
    expect(wrapper.text()).toContain('2026-12-26 · 缺少研究比对记录和评分快照')
  } finally { wrapper.unmount() }
})
