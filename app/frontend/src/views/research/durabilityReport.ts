import { driverReport, modes, months, type DriverReport, type Environment } from './driverReport'
import type { Book } from './etfReport'
import { checkedPlan, drawdown, ensure, ReportCheckError, validDay, type Catalog } from './resultLibrary'
import { bookKeys } from './seatReport'

export const variants = ['raw', 'month', 'trade', 'joint', 'winner', 'bothWinner', 'netMonth', 'netTrade', 'netJoint', 'skip', 'skipMonth'] as const
export type Variant = typeof variants[number]
export interface Snapshot { net: number; dd: number; drop: number; curve: number[] }
export interface Pair { base: Snapshot; plan: Snapshot }
export interface EventImpact { week: string; code: string; base: number; plan: number }
export interface StudyGroup {
  month: string; trade: EventImpact; winner: EventImpact; paths: Record<Variant, Pair>
}
export interface DurabilityReport {
  version: number; reference: string; dates: string[]; eligible: string
  books: Record<Book, Record<Environment, StudyGroup>>
}

function cents(n: number) {
  ensure(Number.isFinite(n) && Math.round(n * 100) / 100 === n, '金额精度')
  return Math.round(n * 100)
}

function checkCurve(v: Snapshot, dates: string[]) {
  ensure(Array.isArray(v?.curve) && v.curve.length === dates.length && v.curve.every(n => cents(n) > 0), '净值覆盖')
  const { dd, drop } = drawdown(v.curve, dates)
  ensure(cents(v.net) === cents(v.curve[dates.length - 1]) - 30000000 && Number.isFinite(v.dd)
    && Math.abs(v.dd - dd) < 1e-10 && cents(v.drop) === Math.round(drop * 100), '净收益与回撤')
}

function checkMasks({ month, trade, paths }: StudyGroup, side: keyof Pair, dates: string[]) {
  const original = paths.raw[side]
  ensure(cents(original.net) - cents(paths.netTrade[side].net) === cents(trade[side]), '交易净贡献')
  dates.forEach((day, i) => {
    const delta = (key: Variant) => {
      const values = paths[key][side].curve
      return cents(values[i]) - cents(values[i - 1] ?? 300000)
    }
    // Independently rounded daily marks may differ by up to two cents.
    const inside = day.slice(0, 7) === month
    ensure(Math.abs(delta('joint') - delta(inside ? 'month' : 'trade')) <= 2
      && Math.abs(delta('bothWinner') - delta(inside ? 'month' : 'winner')) <= 2
      && Math.abs(delta('netJoint') - delta(inside ? 'netMonth' : 'netTrade')) <= 2, '重叠损益去重')
    if (!inside) {
      ensure(Math.abs(delta('month') - delta('raw')) <= 2 && delta('netMonth') === delta('raw')
        && Math.abs(delta('skipMonth') - delta('skip')) <= 2, '剔除月份边界')
    } else {
      const end = i + 1 < dates.length && dates[i + 1].slice(0, 7) !== month
      const personal = (i === 0 ? 60000 : 0) + (end ? 30000 : 0)
      ensure(delta('netMonth') === -personal && delta('month') <= -personal && delta('skipMonth') <= -personal, '剔除后的成本')
    }
  })
}

export function validateDurability(doc: DurabilityReport, digest: string, source: DriverReport) {
  ensure(doc?.version === 1 && doc.reference === digest && doc.eligible === source.eligible
    && Array.isArray(doc.dates) && doc.dates.length === source.dates.length
    && doc.dates.every((d, i) => d === source.dates[i]) && doc.dates.includes(doc.eligible), '收益拆解来源')
  for (const book of bookKeys) {
    for (const mode of modes) {
      const g = doc.books?.[book]?.[mode], rows = source.books[book][mode]
      ensure(g?.month === months(doc.dates, rows[12].result, rows[0].result).largest.month, '最大贡献月')
      for (const e of [g.trade, g.winner]) {
        ensure(validDay(e?.week) && e.week < doc.dates[doc.dates.length - 1]
          && typeof e.code === 'string' && /^\d{6}$/.test(e.code), '来源事件')
        cents(e.base)
        cents(e.plan)
      }
      for (const side of ['base', 'plan'] as const) {
        for (const key of variants) checkCurve(g.paths?.[key]?.[side], doc.dates)
        const ref = rows[side === 'base' ? 0 : 12].result
        ensure(g.paths.raw[side].curve.every((v, i) => v === ref.curve[i]), '未剔除路径')
        checkMasks(g, side, doc.dates)
      }
    }
  }
  return doc
}

export async function durabilityReport(catalog: Catalog, signal: AbortSignal) {
  if (!catalog.durability || !catalog.drivers) throw new ReportCheckError('本站还没有发布 ETF 收益持续性研究。')
  const [doc, source] = await Promise.all([checkedPlan('durability', catalog.durability, signal), driverReport(catalog, signal)])
  return validateDurability(doc as DurabilityReport, catalog.drivers, source)
}
