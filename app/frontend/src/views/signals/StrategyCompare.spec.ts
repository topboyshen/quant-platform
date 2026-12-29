import { flushPromises, mount } from '@vue/test-utils'
import { NDataTable, NSwitch } from 'naive-ui'
import { expect, it, vi } from 'vitest'
import { api } from '../../api/client'
import StrategyCompare from './StrategyCompare.vue'

vi.mock('../../api/client', () => ({ api: vi.fn() }))

it('keeps attribution totals and warnings visible when the filters hide all the groups', async () => {
  const baseline = {
    n: 355,
    eligible_n: 0,
    avg_net_return: -0.0706,
    avg_excess_return: -0.0109,
    sample_status: 'baseline_only',
  }
  vi.mocked(api).mockResolvedValue({
    as_of: '2026-12-21',
    threshold: 30,
    group_by: ['eligibility'],
    overall: { ...baseline, n: 360 },
    sample: { matured_filled: 360, eligible_matured: 1 },
    groups: { eligibility: [{ ...baseline, bucket: 'no_trigger' }] },
    warnings: [
      { code: 'outcome_stale', message: '数据截至 2026-11-13' },
      { code: 'eligible_sample_below_threshold', message: '合格样本 1 < 30' },
    ],
  })
  const wrapper = mount(StrategyCompare)
  try {
    await flushPromises()
    expect(wrapper.text()).toContain('没有符合筛选条件的非基线分组')
    expect(wrapper.text()).toContain('总体含研究样本 n=360')
    expect(wrapper.text()).toContain('数据截至 2026-11-13')
    expect(wrapper.findComponent(NDataTable).exists()).toBe(false)

    expect(wrapper.text()).toContain('统计值容易波动')
    expect(wrapper.text()).not.toMatch(/门槛|1 < 30|1\/30|阈值/)
    const baselineSwitch = wrapper.findAllComponents(NSwitch)[1]
    await baselineSwitch.trigger('click')
    expect(wrapper.get('tbody').text()).toContain('no_trigger')
    expect(wrapper.text()).not.toContain('没有符合筛选条件的非基线分组')
    await baselineSwitch.trigger('click')
    expect(wrapper.findComponent(NDataTable).exists()).toBe(false)
    expect(wrapper.text()).toContain('总体超额 -1.09%')
    expect(wrapper.text()).toContain('数据截至 2026-11-13')
  } finally {
    wrapper.unmount()
  }
})
