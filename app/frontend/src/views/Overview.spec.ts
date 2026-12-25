import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { api } from '../api/client'
import Overview from './Overview.vue'

vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))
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
