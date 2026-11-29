import { flushPromises, mount } from '@vue/test-utils'
import { NCard } from 'naive-ui'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../../api/client'
import EChart from '../../components/EChart.vue'
import Calendar from './Calendar.vue'

vi.mock('../../api/client', () => ({ api: vi.fn() }))
afterEach(() => vi.useRealTimers())

const nov11 = '2026-11-11', nov12 = '2026-11-12', nov13 = '2026-11-13', nov14 = '2026-11-14'
const nov15 = '2026-11-15', nov16 = '2026-11-16'
const jan4 = '2027-01-04', jan5 = '2027-01-05'

function source(open: string[], closed: string[] = []) {
  return {
    open, closed,
    meta: { first: open[0] ?? null, last: open[open.length - 1] ?? null, open_days: open.length, updated_at: null },
  }
}

it.each([
  {
    name: 'CORE: both old sources open on the same explicit closure',
    year: 2026, qp: source([nov12], [nov13, nov14, nov15]),
    legacy: source([nov12, nov13, nov16]), qlib: source([nov12, nov13, nov16]),
    legacyOnly: nov13, qpOnly: '无', qlibOnly: nov13, markers: [[nov13, 0]],
  },
  {
    name: 'CLOSED_ONLY: a year with only a closure and no later coverage',
    year: 2027, qp: source([], [jan4]),
    legacy: source([jan4, jan5]), qlib: source([jan4, jan5]),
    legacyOnly: jan4, qpOnly: '无', qlibOnly: jan4, markers: [[jan4, 0]],
  },
  {
    name: 'NORMAL: only the new platform opens within shared coverage',
    year: 2026, qp: source([nov12, nov13]),
    legacy: source([nov12, nov16]), qlib: source([nov12, nov13]),
    legacyOnly: '无', qpOnly: nov13, qlibOnly: '无', markers: [[nov13, 1]],
  },
  {
    name: 'ALL_SAME: the old sources agree and end before the closure',
    year: 2026, qp: source([nov12], [nov13]),
    legacy: source([nov12]), qlib: source([nov12]),
    legacyOnly: '无', qpOnly: '无', qlibOnly: '无', markers: [],
  },
  {
    name: 'SPARSE: skip an unrecorded day between the last open day and a closure',
    year: 2026, qp: source([nov12], [nov14]),
    legacy: source([nov12, nov13, nov14]), qlib: source([nov12, nov13, nov14]),
    legacyOnly: nov14, qpOnly: '无', qlibOnly: nov14, markers: [[nov14, 0]],
  },
  {
    name: 'shared open coverage keeps missing dates and each old source has its own tail',
    year: 2026, qp: source([nov11, nov13], [nov14, nov16]),
    legacy: source([nov11, nov12, nov13, nov14]), qlib: source([nov11, nov13, nov16]),
    legacyOnly: [nov12, nov14].join('、'), qpOnly: '无', qlibOnly: nov16,
    markers: [[nov12, 0], [nov14, 0], [nov16, 0]],
  },
])('$name', async ({ year, qp, legacy, qlib, legacyOnly, qpOnly, qlibOnly, markers }) => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date(year, 0, 1))
  vi.mocked(api).mockResolvedValueOnce({ year, qp, legacy, qlib })
  const wrapper = mount(Calendar, { global: { stubs: { EChart: true } } })
  try {
    await flushPromises()
    expect(api).toHaveBeenLastCalledWith(`/market/calendar?year=${year}`)
    const card = wrapper.findAllComponents(NCard).find(card => card.props('title') === '差异')
    expect.soft(card?.text()).toBe([
      '差异', `仅旧日历开市：${legacyOnly}`, `仅新平台开市：${qpOnly}`, `旧 Qlib 有而新平台无：${qlibOnly}`,
    ].join(''))
    const option = wrapper.getComponent(EChart).props('option')
    expect(option).toHaveProperty('series.1.data', markers)
  } finally {
    wrapper.unmount()
  }
})
