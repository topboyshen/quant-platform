import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { api } from '../../api/client'
import Shadow from './Shadow.vue'

vi.mock('../../api/client', () => ({ api: vi.fn() }))

it('shows the reported 20-day excess independently of the simulated net return', async () => {
  const filled = {
    net_return: 0.031, excess_return: -0.012, fill_status: 'filled', return_role: 'counterfactual_ungated',
  }
  const rows = [
    { id: 1, outcomes: { '20': filled } },
    { id: 2, outcomes: { '20': { ...filled, excess_return: null } } },
    { id: 3, outcomes: {}, missing_horizons: [20] },
    { id: 4, outcomes: { '20': { ...filled, explanation: { reason_class: 'price_basis_conflict' } } } },
  ]
  vi.mocked(api).mockResolvedValue({ total: rows.length, rows })
  const wrapper = mount(Shadow)
  try {
    await flushPromises()
    expect(wrapper.text()).toContain('仅用于验证策略')
    expect(wrapper.findAll('thead th').slice(-2).map(th => th.text())).toEqual(['20日', '20 日相对基准'])
    expect(wrapper.findAll('tbody tr').map(tr => tr.findAll('td').slice(-2).map(td => td.text()))).toEqual([
      ['反事实 3.10%', '反事实 -1.20%'],
      ['反事实 3.10%', '反事实 —'],
      ['到期待采', '到期待采'],
      ['价格口径冲突', '价格口径冲突'],
    ])
  } finally { wrapper.unmount() }
})
