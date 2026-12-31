import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { fmt } from '../util'
import Overview from './Overview.vue'

const push = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({ useRouter: () => ({ push }) }))
vi.mock('../api/client', () => ({ api: vi.fn() }))

it('shows combined delivery and batch evidence even without historical report receipts', async () => {
  const evidence = { source: 'notify.outbox', business_date: '2026-12-31', daily_outbox_id: 91, etf_outbox_id: 91 }
  vi.mocked(api).mockResolvedValueOnce({
    business_date: evidence.business_date, generated_at: new Date().toISOString(),
    modules: { reports: {
      available: true, status: 'warning', deadline: '17:40', evidence,
      metrics: { combined: true, daily: { id: 91, mode: 'live', status: 'pending' }, etf: null, latest_archive_date: null },
    } },
    pending: [{ id: 'notice', scope: 'reports', evidence, summary: '日报尚未完成' }],
    same_day_failures: [], recent_quality: [],
  })
  const wrapper = mount(Overview)
  try {
    await flushPromises()
    expect(wrapper.text()).toContain('2026-12-31 发件箱 · #91')
    expect(wrapper.text()).toContain('#91 · 等待发送')
    expect(wrapper.text()).toContain('与日报合并投递 · 同一条记录 #91')
    expect(wrapper.text()).toContain('暂无历史报告归档')
    expect(wrapper.text()).not.toContain('无当日记录')
    expect(wrapper.text()).not.toContain('/api/reports/deliveries')
  } finally {
    wrapper.unmount()
  }
})

it('groups repeated failures by job and recovery run and keeps all run details available', async () => {
  const latest = Date.parse('2026-12-28T08:35:00+08:00')
  const repeated = Array.from({ length: 104 }, (_, index) => ({
    job_name: 'ops.healthcheck', run_id: 77029 - index, status: 'failed',
    started_at: new Date(latest - index * 300_000).toISOString(),
    recovered_by_run_id: 77037,
  }))
  const overview = {
    generated_at: new Date().toISOString(), modules: {}, recent_quality: [],
    pending: [{ id: 'disk', scope: 'ops', severity: 'warning', summary: '仍待处理' }],
    same_day_failures: [
      ...repeated,
      { ...repeated[0], run_id: 76000, recovered_by_run_id: 76001, status: 'blocked' },
      { ...repeated[0], job_name: 'research.compare', run_id: 75000, status: 'succeeded', result_failed: true },
    ],
  }
  vi.mocked(api).mockResolvedValueOnce(overview)
  const wrapper = mount(Overview)
  try {
    await flushPromises()
    expect(wrapper.findAll('.n-alert')).toHaveLength(1)
    expect(wrapper.text()).toMatch(/仍待处理.*当日已恢复的任务/)
    expect(wrapper.text().match(/ops\.healthcheck/g)).toHaveLength(2)
    expect(wrapper.text()).toContain(`最近一次异常 ${fmt(repeated[0].started_at)}`)
    expect(wrapper.text().match(/后续成功 run 77037/g)).toHaveLength(2)
    expect(wrapper.text()).toContain('后续成功 run 76001')
    expect(wrapper.text()).toContain('run 76000')
    expect(wrapper.text()).toContain('已阻断')
    expect(wrapper.text()).toContain('research.compare')
    expect(wrapper.text()).toContain('检查未通过')
    const details = wrapper.get('details')
    expect(details.element.open).toBe(false)
    expect(details.get('summary').text()).toContain('104 次异常')
    await details.get('summary').trigger('click')
    expect(details.element.open).toBe(true)
    expect(details.findAll('li').map(row => row.text())).toEqual(
      repeated.map(run => `run ${run.run_id} · ${fmt(run.started_at)} · 执行失败`),
    )
    vi.mocked(api).mockResolvedValueOnce({ ...overview, same_day_failures: [] })
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('当日已恢复的任务')
    expect(wrapper.text()).toContain('仍待处理')
  } finally { wrapper.unmount() }
})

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
