import { expect, it, vi } from 'vitest'
import type { DriverReport } from './driverReport'
import { durabilityReport, validateDurability, variants, type DurabilityReport, type StudyGroup } from './durabilityReport'
import { drawdown, type Catalog } from './resultLibrary'

const digest = '1'.repeat(64)
const dates = ['2025-01-31', '2025-02-03', '2025-02-28', '2025-03-03']
const snapshot = (curve: number[]) => ({
  curve, net: curve[3] - 300000, dd: drawdown(curve, dates).dd, drop: Math.round(drawdown(curve, dates).drop),
})
function fixture() {
  const base = snapshot([299100, 299100, 298800, 298800])
  const plan = snapshot([299100, 299140, 298840, 298860])
  const month = snapshot([299100, 299090, 298790, 298810])
  const noFee = snapshot([299100, 299100, 298800, 298820])
  const gross = snapshot([299100, 299090, 298790, 298790])
  const event = { week: '2025-01-31', code: '510001', base: 0, plan: 60 }
  const paths = Object.fromEntries(variants.map(k => [k, { base, plan: gross }])) as StudyGroup['paths']
  paths.raw.plan = plan
  paths.month.plan = month
  paths.netMonth.plan = noFee
  for (const k of ['netTrade', 'netJoint', 'skip', 'skipMonth'] as const) paths[k].plan = base
  const group = { month: '2025-02', trade: event, winner: event, paths }
  function books<T>(value: T) {
    const modes = { standard: value, slip: value, late: value, both: value }
    return { base: modes, etf21: modes, etf30: modes }
  }
  const calendar = { dates, eligible: dates[0], version: 1, reference: digest }
  const doc: DurabilityReport = { ...calendar, books: books(group) }
  const source = { ...calendar, books: books(Array.from({ length: 16 }, (_, i) => ({ result: i === 12 ? plan : base }))) } as unknown as DriverReport
  return { doc, group, check: () => validateDurability(doc, digest, source) }
}

it('keeps older catalogs usable without fetching study files', async () => {
  const read = vi.spyOn(globalThis, 'fetch')
  try {
    await expect(durabilityReport({ drivers: digest } as Catalog, new AbortController().signal)).rejects.toThrow('还没有发布')
    expect(read).not.toHaveBeenCalled()
  } finally { read.mockRestore() }
})

it('links both original paths and the largest incremental month to the prior report', () => {
  const f = fixture()
  expect(f.check()).toBe(f.doc)
  f.group.month = '2025-03'
  expect(f.check).toThrow('最大贡献月')
  const other = fixture()
  other.group.paths.raw.plan = snapshot([299100, 299120, 298840, 298860])
  expect(other.check).toThrow('未剔除路径')
})

it('rejects double subtraction even with a correctly recomputed drawdown and endpoint', () => {
  const f = fixture()
  f.group.paths.joint.plan = snapshot([299100, 299040, 298740, 298740])
  expect(f.check).toThrow('去重')
})

it('rejects a stale source, forged loss or missed contribution', () => {
  const f = fixture()
  f.doc.reference = '2'.repeat(64)
  expect(f.check).toThrow('来源')
  const bad = fixture()
  bad.group.paths.trade.plan.drop++
  expect(bad.check).toThrow('回撤')
  const wrong = fixture()
  wrong.group.trade.plan++
  expect(wrong.check).toThrow('净贡献')
})
