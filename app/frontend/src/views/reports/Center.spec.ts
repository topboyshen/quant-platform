import { flushPromises, mount } from '@vue/test-utils'
import { NPagination, NSelect } from 'naive-ui'
import { expect, it, vi } from 'vitest'
import { api } from '../../api/client'
import Center from './Center.vue'
import Deliveries from './Deliveries.vue'

vi.mock('../../api/client', () => ({ api: vi.fn() }))

function report(id: number) {
  return {
    id,
    kind: 'daily',
    business_date: '2026-12-07',
    version: 1,
    status: 'frozen',
    content_sha256: 'a'.repeat(64),
    frozen_at: null,
  }
}

function page(ids: number[], total = 201) {
  return { total, first_day: total ? '2026-10-11' : null, last_day: total ? '2026-12-07' : null, counts: { daily: total }, rows: ids.map(report) }
}

it('pages the report list instead of silently truncating at 200', async () => {
  vi.mocked(api)
    .mockResolvedValueOnce(page(Array.from({ length: 50 }, (_, i) => i + 1)))
    .mockResolvedValueOnce(page(Array.from({ length: 50 }, (_, i) => i + 51)))
    .mockResolvedValueOnce(page([201]))
  const wrapper = mount(Center)
  try {
    await flushPromises()
    expect(api).toHaveBeenLastCalledWith('/reports?limit=50&offset=0')
    expect(wrapper.text()).toContain('共 201 份')
    expect(wrapper.text()).toContain('历史业务日 2026-10-11 至 2026-12-07')

    const page2 = wrapper.findAll('.n-pagination-item').find((item) => item.text() === '2')
    expect(page2).toBeTruthy()
    await page2!.trigger('click')
    await flushPromises()
    expect(api).toHaveBeenLastCalledWith('/reports?limit=50&offset=50')
    expect(wrapper.text()).toContain('daily')

    const page5 = wrapper.findAll('.n-pagination-item').find((item) => item.text() === '5')
    expect(page5).toBeTruthy()
    await page5!.trigger('click')
    await flushPromises()
    expect(api).toHaveBeenLastCalledWith('/reports?limit=50&offset=200')
    expect(wrapper.find('tbody').text()).toContain('2026-12-07')
  } finally {
    wrapper.unmount()
  }
})

it('resets to the first page when the kind filter or page size changes', async () => {
  vi.mocked(api)
    .mockResolvedValueOnce(page(Array.from({ length: 50 }, (_, i) => i + 1)))
    .mockResolvedValueOnce(page(Array.from({ length: 50 }, (_, i) => i + 51)))
    .mockResolvedValueOnce(page(Array.from({ length: 50 }, (_, i) => i + 1)))
    .mockResolvedValueOnce(page(Array.from({ length: 100 }, (_, i) => i + 1)))
  const wrapper = mount(Center)
  try {
    await flushPromises()
    const page2 = wrapper.findAll('.n-pagination-item').find((item) => item.text() === '2')
    await page2!.trigger('click')
    await flushPromises()
    expect(api).toHaveBeenLastCalledWith('/reports?limit=50&offset=50')

    wrapper.findComponent(NSelect).vm.$emit('update:value', 'daily')
    await flushPromises()
    expect(api).toHaveBeenLastCalledWith('/reports?limit=50&offset=0&kind=daily')

    wrapper.findComponent(NPagination).vm.$emit('update:page-size', 100)
    await flushPromises()
    expect(api).toHaveBeenLastCalledWith('/reports?limit=100&offset=0&kind=daily')
  } finally {
    wrapper.unmount()
  }
})

it('keeps an exact 200-row result on four full pages', async () => {
  vi.mocked(api)
    .mockResolvedValueOnce(page(Array.from({ length: 50 }, (_, i) => i + 1), 200))
    .mockResolvedValueOnce(page(Array.from({ length: 50 }, (_, i) => i + 151), 200))
  const wrapper = mount(Center)
  try {
    await flushPromises()
    const items = wrapper.findAll('.n-pagination-item').map((item) => item.text())
    expect(items).toContain('4')
    expect(items).not.toContain('5')
    const page4 = wrapper.findAll('.n-pagination-item').find((item) => item.text() === '4')
    await page4!.trigger('click')
    await flushPromises()
    expect(api).toHaveBeenLastCalledWith('/reports?limit=50&offset=150')
  } finally {
    wrapper.unmount()
  }
})

it('shows an empty state for zero reports', async () => {
  vi.mocked(api).mockResolvedValueOnce(page([], 0))
  const wrapper = mount(Center)
  try {
    await flushPromises()
    expect(api).toHaveBeenLastCalledWith('/reports?limit=50&offset=0')
    expect(wrapper.text()).toContain('暂无历史报告')
  } finally {
    wrapper.unmount()
  }
})

it('shows the delivery archive period without suggesting that today failed', async () => {
  vi.mocked(api)
    .mockResolvedValueOnce({ ...page([1], 1), first_day: '2026-12-07' })
    .mockResolvedValueOnce(page([], 0))
  for (const text of ['历史业务日 2026-12-07 · 共 1 次历史投递', '暂无历史投递记录']) {
    const wrapper = mount(Deliveries)
    try {
      await flushPromises()
      expect(api).toHaveBeenLastCalledWith('/reports/deliveries?limit=200')
      expect(wrapper.text()).toContain(text)
      expect(wrapper.text()).not.toContain('未发送')
    } finally {
      wrapper.unmount()
    }
  }
})
