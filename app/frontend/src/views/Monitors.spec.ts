import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { api } from '../api/client'
import Monitors from './Monitors.vue'

vi.mock('../api/client', () => ({ api: vi.fn() }))

const web = { name: 'qp-web', state: 'running', health: 'healthy', retired: false }
const worker = { ...web, name: 'qp-worker', health: 'unhealthy' }
const stopped = [
  { name: 'qp-batch', state: 'exited', health: '', retired: false },
  { name: 'qp-cache', state: 'paused', health: '', retired: false },
  { name: 'qp-sync', state: 'restarting', health: '', retired: false },
]
const retiredRunning = { ...web, name: 'radar-quantdinger-backend', retired: true }
const retiredExited = { ...stopped[0], name: 'radar-grafana', retired: true }

it.each([
  { name: 'mixed states', current: [web, worker, ...stopped], retired: [retiredExited, retiredRunning], running: 2 },
  { name: 'zero running', current: stopped, retired: [retiredExited], running: 0 },
  { name: 'all running', current: [web, worker, { ...web, name: 'qp-api' }], retired: [], running: 3 },
  { name: 'all retired', current: [], retired: [retiredRunning, retiredExited], running: 0 },
])('shows inventory counts and visible rows for $name', async ({ current, retired, running }) => {
  const inventory = [...current, ...retired]
  vi.mocked(api).mockResolvedValueOnce({ containers: { data: inventory } })
  const wrapper = mount(Monitors)
  try {
    await flushPromises()
    expect(api).toHaveBeenLastCalledWith('/ops/inventory')
    const toggle = wrapper.get('[role="switch"]')
    for (const showRetired of [false, true]) {
      if (showRetired) await toggle.trigger('click')
      expect(toggle.attributes('aria-checked')).toBe(String(showRetired))
      const badges = wrapper.findAll('.n-card-header .n-tag').map(tag => tag.text())
      expect(badges).toEqual([`${running} 个运行中`, `已退役 ${retired.length}`])

      const rows = wrapper.findAll('tbody tr').map(row => row.findAll('td').slice(0, 4).map(cell => cell.text()))
      const visible = showRetired ? inventory : current
      expect(rows).toHaveLength(visible.length)
      for (const container of visible) {
        expect(rows).toContainEqual([
          container.name, container.state, container.health || '-', container.retired ? '已退役' : '—',
        ])
      }
    }
  } finally {
    wrapper.unmount()
  }
})
