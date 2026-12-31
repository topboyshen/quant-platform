import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { api } from '../api/client'
import Ops from './Ops.vue'

vi.mock('../api/client', () => ({ api: vi.fn() }))

it('distinguishes the actual next timer in Beijing time from unavailable and inactive schedules', async () => {
  vi.mocked(api)
    .mockResolvedValueOnce([])
    .mockResolvedValueOnce([
      {
        name: 'research.etf_score_import', last_started_at: '2026-12-31T08:55:00Z', last_status: 'succeeded',
        next_scheduled_at: '2026-12-31T09:25:00Z', schedule_source: 'systemd', schedule_hint: '周一至周五 16:55、17:25',
      },
      { name: 'research.import_ledger', schedule_source: 'reference', schedule_hint: 'Mon-Fri 09:40, 16:40 CST' },
      { name: 'research.import_phase2', schedule_source: 'inactive', schedule_hint: '周一至周五 16:45' },
    ])
    .mockResolvedValueOnce({ checks: [], outbox: {} })
    .mockResolvedValueOnce({ rows: [], counts: {} })
  const wrapper = mount(Ops)
  try {
    await flushPromises()
    const text = wrapper.text()
    expect(text).toContain('定时 1')
    expect(text).toContain('上次开始')
    expect(text).toContain('下次计划')
    expect(text).toContain('16:55:00')
    expect(text).toContain('17:25:00')
    expect(text).toContain('周一至周五 16:55、17:25')
    expect(text).toContain('参考 · Mon-Fri 09:40, 16:40 CST')
    expect(text).toContain('未运行 · 周一至周五 16:45')
  } finally {
    wrapper.unmount()
  }
})
