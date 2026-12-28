export type Observation = {
  name: string; code: string; kind: string; source: string; first: string; due: string | null; state: string
}
type Base = {
  as_of: string; close_day: string | null; for_day: string | null; run_id: number | null
}
export type Checked = Base & {
  state: 'checked'; close_day: string; for_day: string; run_id: number
  scanned: number; watch: Observation[]; decisions: number; events: number; mature: number; required: number
  horizon: number; next_due: string | null; overdue: number; mean_excess: number | null
  median_excess: number | null; win_rate: number | null; gate: 'FAIL' | 'PASS'; blocked: string[]
}
export type Brief = Checked | (Base & { state: 'calendar' | 'waiting' | 'unverified' })
const day = (x: string) => /^\d{4}-\d{2}-\d{2}$/.test(x) && Number.isFinite(Date.parse(x))
  && new Date(x).toISOString().slice(0, 10) === x

export function verifyBrief(b: Brief) {
  if (!day(b.as_of.slice(0, 10)) || !/T\d{2}:\d{2}:\d{2}\+08:00$/.test(b.as_of)
    || !Number.isFinite(Date.parse(b.as_of))) throw new Error('缺少查询时间')
  if (b.state === 'calendar') return b
  const today = b.as_of.slice(0, 10), afterClose = b.as_of.slice(11, 19) >= '15:00:00'
  if (!b.close_day || !b.for_day || !day(b.close_day) || !day(b.for_day) || b.for_day <= b.close_day
    || b.close_day > today || b.for_day < today
    || (b.for_day === today && afterClose) || (b.close_day === today && !afterClose)) throw new Error('日期不一致')
  if (b.state === 'unverified' || b.state === 'waiting') return b
  if (b.state !== 'checked' || !['FAIL', 'PASS'].includes(b.gate) || !Number.isInteger(b.run_id) || b.run_id < 1
    || ![b.scanned, b.decisions, b.events, b.mature, b.required, b.overdue, b.horizon].every(n => Number.isInteger(n) && n >= 0)
    || !b.scanned || !b.horizon || !b.required || b.mature > b.events || b.overdue + b.mature > b.events
    // One decision can produce several distinct signal types for the same ETF.
    || (b.events > 0 && !b.decisions) || b.watch.length > b.events
    || new Set(b.watch.map(s => s.code)).size > b.scanned
    || new Set(b.watch.map(s => JSON.stringify([s.code, s.kind, s.source]))).size !== b.watch.length
    || (b.next_due !== null && !day(b.next_due))
    || (b.mature === 0 ? [b.mean_excess, b.median_excess, b.win_rate].some(x => x !== null)
      : ![b.mean_excess, b.median_excess, b.win_rate].every(Number.isFinite)
        || b.win_rate === null || b.win_rate < 0 || b.win_rate > 1)
    || (b.gate === 'PASS' && (b.blocked.length || b.mature < b.required || b.overdue))
    || b.watch.some(s => !s.name || !s.code || !s.kind || !day(s.first) || !day(s.source)
      || s.source > s.first || s.first > b.close_day || (s.due !== null && (!day(s.due) || s.due <= s.first)))) {
    throw new Error('观察记录不完整')
  }
  return b
}
export function briefCounts(b: Checked) {
  const count = b.watch.filter(s => s.first === b.close_day).length
  return { fresh: count, repeats: b.watch.length - count }
}
export function briefSummary(b: Checked) {
  if (b.gate === 'PASS') return '已达到复核条件，仍需人工判断'
  if (b.mature < b.required) return '样本还不够，先观察，暂不开新仓'
  return '盈利或数据检查未通过，暂不开新仓'
}
