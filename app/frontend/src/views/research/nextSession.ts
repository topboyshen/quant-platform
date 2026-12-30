export const kinds: Record<string, string> = {
  weekly_macd_golden_cross: '周线 MACD 金叉', volume_breakout_ma60: '日线放量突破 60 日均线',
}

export type Observation = { name: string; code: string; kind: string; source: string; first: string }
type Base = {
  as_of: string; close_day: string | null; for_day: string | null; run_id: number | null
  watch: Observation[]
}
export type Ready = Base & {
  state: 'ready'; close_day: string; for_day: string; run_id: number
  scanned: number; blocked_count: number; quality: 'pending' | 'ok' | 'warning'
}
export type Brief = Ready | (Base & { state: 'calendar' | 'waiting' | 'unverified'; issue?: 'signal_source' })

const day = (x: string) => /^\d{4}-\d{2}-\d{2}$/.test(x) && Number.isFinite(Date.parse(x))
  && new Date(x).toISOString().slice(0, 10) === x

export function verifyBrief(b: Brief) {
  if (!day(b.as_of.slice(0, 10)) || !/T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d\+08:00$/.test(b.as_of)
    || !Number.isFinite(Date.parse(b.as_of))) throw new Error('缺少查询时间')
  if (!Array.isArray(b.watch) || (b.state !== 'ready' && b.watch.length)) throw new Error('信号状态不一致')
  if (b.state === 'calendar') return b
  const today = b.as_of.slice(0, 10), afterClose = b.as_of.slice(11, 19) >= '15:00:00'
  if (!b.close_day || !b.for_day || !day(b.close_day) || !day(b.for_day) || b.for_day <= b.close_day
    || b.close_day > today || b.for_day < today
    || (b.for_day === today && afterClose) || (b.close_day === today && !afterClose)) throw new Error('日期不一致')
  if (b.state === 'unverified' || b.state === 'waiting') return b
  if (b.state !== 'ready' || !Number.isSafeInteger(b.run_id) || b.run_id < 1
    || !Number.isSafeInteger(b.scanned) || b.scanned < 1
    || !Number.isSafeInteger(b.blocked_count) || b.blocked_count < 0
    || !['pending', 'ok', 'warning'].includes(b.quality)
    || new Set(b.watch.map(s => s.code)).size + b.blocked_count > b.scanned
    || new Set(b.watch.map(s => JSON.stringify([s.code, s.kind, s.source]))).size !== b.watch.length
    || b.watch.some(s => ![s.name, s.code, s.kind].every(x => typeof x === 'string' && x.trim())
      || !day(s.first) || !day(s.source) || s.source > s.first || s.first > b.close_day
      || (s.kind.trim() === 'volume_breakout_ma60' && s.source !== b.close_day))) {
    throw new Error('收盘信号不完整')
  }
  return b
}

export function briefCounts(b: Ready) {
  const fresh = b.watch.filter(s => s.first === b.close_day).length
  return { fresh, repeats: b.watch.length - fresh }
}

export function briefSummary({ fresh, repeats }: ReturnType<typeof briefCounts>) {
  if (fresh) return `新增 ${fresh} 条信号`
  if (repeats) return `没有新信号，${repeats} 条重复提醒`
  return '本次没有可列出的信号'
}
