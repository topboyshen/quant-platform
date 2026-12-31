import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import TradeCosts from './TradeCosts.vue'
import { roundTrip } from './tradeCosts'

function ready(...args: Parameters<typeof roundTrip>) {
  const entry = roundTrip(...args)
  if (entry.state !== 'ready') throw new Error(entry.state)
  return entry
}

describe('one simulated ETF trade', () => {
  it('defaults to the new 70,000 budget, allows old orders and resets to the new size', async () => {
    const view = mount(TradeCosts)
    expect(view.get('input').element.value).toBe('70000')
    expect(view.text()).toContain('69,900 份')
    expect(view.text()).toContain('亏 111.84 元')
    await view.get('input').setValue('100000')
    expect(view.text()).toContain('亏 159.84 元')
    await view.get('button').trigger('click')
    expect(view.get('input').element.value).toBe('70000')
    view.unmount()
  })
  it('uses the signal date across the budget transition and respects custom inputs during refresh', async () => {
    const view = mount(TradeCosts, { props: { day: '2026-12-30' } })
    expect(view.get('input').element.value).toBe('100000')
    expect(view.text()).toContain('单笔假设开支')
    expect(view.text()).toContain('佣金 0.03%，单边最低 5 元，滑点各 0.05%，卖出印花税 0%')
    await view.setProps({ day: '2026-12-31' })
    expect(view.get('input').element.value).toBe('70000')
    await view.get('input').setValue('12345.67')
    await view.setProps({ day: '2026-12-30' })
    expect(view.get('input').element.value).toBe('12345.67')
    await view.get('button').trigger('click')
    expect(view.get('input').element.value).toBe('100000')
    view.unmount()
  })

  it('matches the funded ledger including slippage, both commissions and cash left over', () => {
    const v = ready('100000', '1.000', '0')
    expect(v.shares).toBe(99900)
    expect(v.tradingCost).toBeCloseTo(159.84, 8)
    expect(v.outcomes.map(x => x.net)).toEqual([-1158.04094985, -159.84, 838.36094985])
    expect(v.requiredPct).toBe(0.1602)
  })
  it('checks the minimum fee and refuses an unfunded lot instead of reporting no loss', () => {
    expect(roundTrip('105.04', '1', '0').state).toBe('unfunded')
    expect(ready('105.05', '1', '0').shares).toBe(100)
    const v = ready('500', '1', '15')
    expect(v.shares).toBe(400)
    expect(v.outcomes.map(x => x.net)).toEqual([-29.398, -25.4, -21.402])
    expect(v.tradingCost).toBeCloseTo(10.4, 8)
    expect(v.requiredPct).toBe(6.3532)
  })
  it('allows the sell fee regime to change and charges personal costs once', () => {
    const v = ready('16500', '0.912', '125.50')
    expect(v.shares).toBe(18000)
    expect(v.outcomes.map(o => o.net)).toEqual([-315.99392, -151.916, 12.16192])
    const crossed = ready('16500', '0.912', '500')
    const proceeds = (pct: number) => {
      const sale = crossed.shares * 0.912 * (1 + pct / 100) * 0.9995
      return sale - Math.max(5, sale * 0.0003) - crossed.shares * 0.912 * 1.0005 - 5 - 500
    }
    expect(proceeds(crossed.requiredPct)).toBeGreaterThanOrEqual(0)
    expect(proceeds(crossed.requiredPct - 0.0001)).toBeLessThan(0)
  })
  it('leaves missing and malformed inputs unknown', () => {
    for (const x of ['', '-1', 'NaN', '0.00001', '1e3', '100000000']) {
      expect(roundTrip(x, '1', '0').state).toBe('input')
      expect(roundTrip('100000', x, '0').state).toBe('input')
      expect(roundTrip('100000', '1', x).state).toBe('input')
    }
    expect(roundTrip('100000', '0', '0').state).toBe('input')
    expect(roundTrip('100000', '1', '0.005').state).toBe('input')
  })
})
