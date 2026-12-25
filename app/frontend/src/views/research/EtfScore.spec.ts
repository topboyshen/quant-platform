import { flushPromises, mount } from '@vue/test-utils'
import { NRadioGroup } from 'naive-ui'
import { expect, it, vi } from 'vitest'
import { api } from '../../api/client'
import EtfScore from './EtfScore.vue'

vi.mock('../../api/client', () => ({ api: vi.fn() }))

function snapshot(horizon: number) {
  return { horizon, run: { model_version: `model-${horizon}d`, model_sha256: 'abc',
    label_horizon: horizon, data_cutoff: '2026-12-24' }, scores: [], history: [] }
}

it.each([5, 20])('only renders the selected %i-day model when responses arrive out of order', async (target) => {
  let resolve!: (value: unknown) => void
  const delayed = new Promise(r => { resolve = r })
  const request = vi.mocked(api).mockReset()
  if (target === 20) request.mockResolvedValueOnce(snapshot(20))
  request.mockReturnValueOnce(delayed).mockResolvedValueOnce(snapshot(target))
  const wrapper = mount(EtfScore)
  try {
    await flushPromises()
    const group = wrapper.getComponent(NRadioGroup)
    group.vm.$emit('update:value', 5)
    if (target === 20) group.vm.$emit('update:value', 20)
    await flushPromises()
    expect(request).toHaveBeenLastCalledWith(`/research/etf-score?horizon=${target}`)
    expect(wrapper.text()).toContain(`model-${target}d`)
    resolve(snapshot(25 - target))
    await flushPromises()
    expect(wrapper.text()).toContain(`model-${target}d`)
    expect(wrapper.text()).not.toContain(`model-${25 - target}d`)
  } finally { wrapper.unmount() }
})

it('keeps the current failure even if a previous request succeeds late', async () => {
  let resolve!: (value: unknown) => void
  vi.mocked(api).mockReset().mockReturnValueOnce(new Promise(r => { resolve = r }))
    .mockRejectedValueOnce(new Error('5 日快照读取失败'))
  const wrapper = mount(EtfScore)
  try {
    wrapper.getComponent(NRadioGroup).vm.$emit('update:value', 5)
    await flushPromises()
    resolve(snapshot(20))
    await flushPromises()
    expect(wrapper.text()).toContain('5 日快照读取失败')
    expect(wrapper.text()).not.toContain('model-20d')
  } finally { wrapper.unmount() }
})

it('rejects a response with a mismatched horizon', async () => {
  vi.mocked(api).mockReset().mockResolvedValueOnce(snapshot(5))
  const wrapper = mount(EtfScore)
  try {
    await flushPromises()
    expect(wrapper.text()).toContain('评分周期不符')
    expect(wrapper.text()).not.toContain('model-5d')
  } finally { wrapper.unmount() }
})

it('does not substitute a newer model when the selected snapshot was missing', async () => {
  vi.mocked(api).mockReset()
  const wrapper = mount(EtfScore, { props: { initialHorizon: 5, missingFor: '2026-12-25' } })
  try {
    await flushPromises()
    expect(api).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('2026-12-25 缺少 5 日评分快照')
  } finally { wrapper.unmount() }
})
