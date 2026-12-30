import { day, type Ledger, type LedgerRow } from './signalLedger'

// Match the de-identified buy/sell fields in qp.research.personal.receipts.
// Split fills and off-schedule trades can name their event explicitly.
export const fields = 'id,day,kind,code,quantity,price,fee,amount,settled_on'
export const byteLimit = 2_000_000

type Fill = {
  date: string; side: string; quantity: number; price: number; fee: number; amount: number
  settled: string
}
type Position = { signal: LedgerRow; fills: Fill[]; balance: number; net: number | null; pending: boolean }
const columns = (line: string) => line.split(',').map(s => s.replace(/^"([^"]*)"$/, '$1'))
const session = (date: string) => day(date) && ![0, 6].includes(new Date(date).getUTCDay())
const amountPattern = /^\d{1,10}(?:\.\d{1,4})?$/

export function receipts(csv: string, ledger: Ledger) {
  const lines = csv.replace(/^\uFEFF/, '').trimEnd().split(/\r?\n/)
  const header = columns(lines[0]).join(',')
  const tagged = header === fields + ',event_id'
  if (!tagged && header !== fields) throw new Error('请按下方表头脱敏，删除多余列。')
  if (lines.length < 2) throw new Error('没有买卖明细。')
  const ids = new Set<string>(), positions = new Map<string, Position>()
  const events = new Map<string, LedgerRow>(), matches = new Map<string, LedgerRow | null>()
  for (const signal of ledger.rows) {
    if (signal.state === 'repeat') continue
    events.set(signal.event_id, signal)
    for (const side of ['buy', 'sell'] as const) {
      if (!signal[side]) continue
      const key = [signal.code, side, side === 'buy' ? signal.entry_date : signal.exit_date].join(':')
      matches.set(key, matches.has(key) ? null : signal)
    }
  }
  const afterCutoff = (date: string) => date + 'T09:30:00' > ledger.as_of
  for (let i = 1; i < lines.length; ++i) {
    const cells = columns(lines[i])
    const [id, date, side, code, qty, quote, cost, cash, settled, event] = cells
    const row = '第 ' + (i + 1) + ' 行'
    if (cells.length !== (tagged ? 10 : 9) || !/^[a-zA-Z0-9_-]{1,48}$/.test(id) || ids.has(id)) {
      throw new Error(row + '列数不对、编号重复或格式有误。')
    }
    ids.add(id)
    if (!session(date) || afterCutoff(date) || (settled && (!session(settled) || settled < date))
      || !['buy', 'sell'].includes(side) || !/^\d{6}$/.test(code)) throw new Error(row + '请核对日期、买卖方向和代码。')
    const price = Number(quote), quantity = Number(qty), fee = Number(cost), amount = Number(cash)
    if (!/^[1-9]\d{0,9}$/.test(qty) || !/^\d{1,10}(?:\.\d{1,8})?$/.test(quote) || price <= 0
      || ![cost, cash].every(x => amountPattern.test(x)) || amount <= 0
      || Math.abs(price * quantity + (side === 'buy' ? fee : -fee) - amount) > .010001) {
      throw new Error(row + '请核对数量、价格、费用和含费金额。')
    }
    const signal = tagged ? events.get(event) : matches.get([code, side, date].join(':'))
    if (!signal || signal.code !== code || date <= signal.first || (signal.entry_date && date < signal.entry_date)) {
      throw new Error(row + '无法唯一关联，请核对交易日期并补齐 event_id 列。')
    }
    const pos: Position = positions.get(signal.event_id) ?? { signal, fills: [], pending: false, balance: 0, net: null }
    const prev = pos.fills[pos.fills.length - 1]
    pos.balance += side === 'buy' ? quantity : -quantity
    if ((prev && date < prev.date) || pos.balance < 0) throw new Error(row + '请按成交先后排序，卖出数量不能超过持仓。')
    pos.pending ||= !settled || afterCutoff(settled) || (side === 'sell' && settled === date)
    pos.fills.push({ date, side, quantity, price, fee, amount, settled })
    positions.set(signal.event_id, pos)
  }
  let closed = 0, units = 0
  for (const pos of positions.values()) {
    if (pos.balance || pos.pending) continue
    // Broker amounts already include all fees. Retain four decimal places until presentation.
    let pnl = 0
    for (const f of pos.fills) {
      pnl += (f.side === 'buy' ? -1 : 1) * Math.round(f.amount * 10000)
      if (!Number.isSafeInteger(pnl)) throw new Error('交易金额过大。')
    }
    units += pnl
    if (!Number.isSafeInteger(units)) throw new Error('交易金额过大。')
    pos.net = pnl / 10000
    ++closed
  }
  return { closed, net: closed ? units / 10000 : null, positions: [...positions.values()], inferred: !tagged }
}
