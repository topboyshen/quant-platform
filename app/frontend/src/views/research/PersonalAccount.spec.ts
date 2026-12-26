import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import PersonalAccount from './PersonalAccount.vue'
import * as personal from './personal'

function report(): personal.Report {
  const sessions = Array.from({ length: 12 }, (_, i) => '2024-' + String(i+1).padStart(2, '0') + '-23')
  const data: personal.Report = {
    format: 'qp.personal.v1', initial: 300000, monthly_target: 30000, manifest: 'a'.repeat(64),
    broker: 'unverified', promotion_allowed: false, simulation_only: true,
    from: sessions[0], through: sessions[11], sessions, names: { '510300': '测试' }, starts: ['2024-01'], cases: {},
  }
  for (const start of ['full', '2024-01']) for (const basis of ['raw','legacy']) for (const cost of [1,2]) for (const mode of ['draw','hold']) {
    const rows = sessions.map((through, i): personal.Detailed => {
      const target = mode === 'draw' ? 30000 : 0
      const opening = Math.max(0, 300000 - i * target)
      const paid = Math.min(opening, target)
      const ending = opening - paid
      const dd = 1 - ending / 300000
      return {
        month: through.slice(0, 7), through, complete: true, opening, paid, ending,
        available: ending, cash: ending, net: 0, gross_ex_dividend: 0, invested: 0, deposit: 0, receivable: 0, gap: target - paid,
        commission: 0, slippage: 0, dividend: 0, rounding: 0, unit: 1,
        drawdown: 0, drawdown_amount: 0, drawdown_from: '', drawdown_to: '',
        asset_drawdown: dd, asset_drop: 300000 - ending, asset_from: 'initial', asset_to: through,
        paired_net: 0, paired_drawdown: 0, paired_ending: ending, paired_paid: paid, paired_commission: 0, paired_slippage: 0,
        issues: [], attribution: {}, positions: {},
        events: paid ? [{ kind: 'withdrawal', day: through, amount: paid, cash: ending }] : [],
      }
    })
    data.cases[[start, basis, cost, mode].join('/')] = { c13: rows, ew20: structuredClone(rows), ew60: structuredClone(rows) }
  }
  return data
}

afterEach(() => { vi.restoreAllMocks() })

it('distinguishes principal depletion from trading losses in a no-return account', () => {
  const d = personal.validateReport(report())
  const rows = personal.book(d, 'full', 'raw', 1, 'draw').c13
  expect(personal.balance(rows, d.initial)).toMatchObject({
    first: '2024-11', gap: 60000, net: 0, end: 0, paid: 300000, combined: 360000,
  })
  expect(personal.rolling(d, 'raw', 1)).toMatchObject({ kept: 0, paid: 0, medianGap: 60000, combined: 360000 })
  expect(personal.overhead('', '0')).toBeNull()
  expect(personal.overhead('1.555', '10')).toBeNull()
  expect(personal.overhead('1e2', '0')).toBeNull()
  expect(personal.overhead('5.25', '0')).toBe(5.25)
})

it('rejects wrong flags, cash equations, nonfinite data, bad timing and unmatched transfers', () => {
  for (const damage of [
    (d: personal.Report) => Object.assign(d, { promotion_allowed: true }),
    (d: personal.Report) => { d.sessions[2] = d.sessions[1] },
    (d: personal.Report) => { delete d.cases['full/legacy/1/draw'] },
    (d: personal.Report) => { d.cases['full/raw/1/hold'].c13[1].ending += 10 },
    (d: personal.Report) => { d.cases['full/raw/1/hold'].c13[1].net = NaN },
    (d: personal.Report) => { d.cases['full/raw/1/draw'].c13[1].events = [] },
    (d: personal.Report) => { d.cases['full/raw/1/draw'].c13[0].events[0].day = d.sessions[1] },
    (d: personal.Report) => { d.cases['full/raw/1/draw'].ew20[0].paired_paid -= 1 },
    (d: personal.Report) => { d.cases['full/raw/1/hold'].c13[0].attribution = { '510300': 6 } },
  ]) {
    const d = report()
    damage(d)
    expect(() => personal.validateReport(d)).toThrow()
  }
})

it('loads a local statement, switches modes, deducts overhead once and clears stale reports on failure', async () => {
  const open = vi.spyOn(personal, 'openStatement').mockResolvedValueOnce(personal.validateReport(report()))
    .mockRejectedValueOnce(new Error('private filename'))
  const request = vi.spyOn(window, 'fetch')
  const file = new File(['fixture'], 'fixture.gz')
  const page = mount(PersonalAccount, { props: { embedded: file } })
  await flushPromises()
  expect(page.get('#after-cost').text()).toBe('待核算')
  await page.get('#fixed').setValue('75.50')
  await page.get('#time').setValue('100')
  expect(page.get('#after-cost').text()).toBe('-175.50 元')
  expect(page.get('#ending').text()).toBe('300,000.00')
  await page.get('button.shortcut').trigger('click')
  expect(page.get('#ending').text()).toBe('0.00')
  expect(page.get('#dd').text()).toBe('0.00%')
  expect(page.text()).toContain('2024-11 首次未取足')
  await page.get('#month').setValue('0')
  await page.get('#basis').setValue('legacy')
  await page.get('#cost').setValue('2')
  expect(page.get('#ending').text()).toBe('270,000.00')
  const input = page.get('input[type=file]')
  Object.defineProperty(input.element, 'files', { value: [file] })
  await input.trigger('change')
  await flushPromises()
  expect(page.find('#net').exists()).toBe(false)
  expect(page.get('[role=alert]').text()).not.toContain('private filename')
  expect(open).toHaveBeenCalledTimes(2)
  expect(request).not.toHaveBeenCalled()
  page.unmount()
})
