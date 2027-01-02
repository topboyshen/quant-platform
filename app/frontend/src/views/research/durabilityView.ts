import { variants, type DurabilityReport, type Pair, type Snapshot, type Variant } from './durabilityReport'
import { environments, modes } from './driverReport'
import { books } from './etfReport'
import { bookKeys, cashFall } from './seatReport'

export const labels: Record<Variant, string> = {
  raw: '未剔除',
  month: '只去最大贡献月',
  trade: '只去最大贡献交易',
  joint: '同时去掉贡献月和交易',
  winner: '只去方案最赚钱的一笔',
  bothWinner: '去贡献月和最赚钱的一笔',
  netMonth: '去贡献月及相关费用',
  netTrade: '去贡献交易及相关费用',
  netJoint: '去月、交易及相关费用',
  skip: '跳过关键信号，重排资金',
  skipMonth: '重排资金后再去贡献月',
}

export const rollingLength = 120
const cents = (n: number) => Math.sign(n) * Math.round(Math.abs(n) * 100)
export const minus = (a: number, b: number) => (cents(a) - cents(b)) / 100

type Result = Pick<Snapshot, 'net' | 'dd'>

export function compare({ plan, base }: { plan: Result; base: Result }) {
  const net = minus(plan.net, base.net)
  const dd = plan.dd - base.dd
  return { net, dd, both: net > 0 && dd < 0 }
}

export function conditions(doc: DurabilityReport, id: Variant) {
  return bookKeys.flatMap(book => modes.map(mode => ({
    book, mode, ...compare(doc.books[book][mode].paths[id]),
  })))
}

// Include the move from the prior close, but no earlier high-water mark.
function period(curve: number[], first: number, end: number) {
  const opening = first ? cents(curve[first - 1]) : 30000000
  let high = opening, dd = 0
  for (let i = first; i < end; i++) {
    const close = cents(curve[i])
    high = Math.max(high, close)
    dd = Math.max(dd, (high - close) / high)
  }
  return { net: (cents(curve[end - 1]) - opening) / 100, dd }
}

export function periods({ dates, eligible }: DurabilityReport, pair: Pair) {
  const years = Array.from(new Set(dates.map(day => day.slice(0, 4)))).filter(y => y >= eligible.slice(0, 4))
  return years.map(year => {
    const first = dates.findIndex(day => day.startsWith(year))
    const next = dates.findIndex(day => day.slice(0, 4) > year)
    const end = next < 0 ? dates.length : next
    const base = period(pair.base.curve, first, end)
    const plan = period(pair.plan.curve, first, end)
    return { year, start: dates[first], end: dates[end - 1], base, plan, ...compare({ base, plan }) }
  })
}

export function rolling({ dates, eligible }: DurabilityReport, pair: Pair) {
  let both = 0, total = 0
  for (let i = dates.indexOf(eligible); i + rollingLength <= dates.length; i++) {
    const base = period(pair.base.curve, i, i + rollingLength)
    const plan = period(pair.plan.curve, i, i + rollingLength)
    if (compare({ base, plan }).both) both++
    total++
  }
  return { both, total, rate: total ? both / total : null }
}

const percent = (x: number) => (100 * x).toFixed(6)
const number = (x: number) => x.toFixed(2)

export function durabilityCsv(doc: DurabilityReport) {
  const columns = ['账户', '执行情景', '口径', 'book', 'mode', 'variant', '样本开始', '样本结束', '原规则净盈亏（元）', '方案净盈亏（元）',
    '盈亏差（元）', '原规则最大回撤率（%）', '方案最大回撤率（%）', '回撤变化（百分点）', '同时改善',
    '原规则最大回撤率对应跌幅（元）', '方案最大回撤率对应跌幅（元）', '原规则最大回撤金额（元）', '方案最大回撤金额（元）',
    '最大贡献月', '最大贡献ETF来源周', '最大贡献ETF代码', '最大贡献交易原规则净额（元）', '最大贡献交易方案净额（元）',
    '最高盈利ETF来源周', '最高盈利ETF代码', '最高盈利交易原规则净额（元）', '最高盈利交易方案净额（元）',
    '滚动起点', '窗口交易日数', '窗口数', '窗口同时改善数', '窗口同时改善占比（%）']
  const lines: string[] = []
  for (const book of bookKeys) {
    for (const mode of modes) {
      const { paths, month, trade, winner } = doc.books[book][mode]
      for (const id of variants) {
        const pair = paths[id]
        const { base, plan } = pair
        const diff = compare(pair)
        const windows = rolling(doc, pair)
        const years = periods(doc, pair)
        if (!lines.length) {
          for (const { year } of years) columns.push(year + '原规则净盈亏（元）', year + '方案净盈亏（元）', year + '盈亏差（元）',
            year + '原规则最大回撤率（%）', year + '方案最大回撤率（%）', year + '回撤变化（百分点）', year + '同时改善')
          lines.push(columns.join(','))
        }
        lines.push([books[book], environments[mode], labels[id], book, mode, id, doc.dates[0], doc.dates[doc.dates.length - 1],
          number(base.net), number(plan.net), number(diff.net), percent(base.dd), percent(plan.dd), percent(diff.dd),
          diff.both ? '是' : '否', number(base.drop), number(plan.drop), number(cashFall(base.curve).amount),
          number(cashFall(plan.curve).amount), month, trade.week, trade.code, number(trade.base), number(trade.plan),
          winner.week, winner.code, number(winner.base), number(winner.plan), doc.eligible, rollingLength, windows.total,
          windows.both, windows.rate === null ? '' : percent(windows.rate),
          ...years.flatMap(y => [number(y.base.net), number(y.plan.net), number(y.net),
            percent(y.base.dd), percent(y.plan.dd), percent(y.dd), y.both ? '是' : '否'])].join(','))
      }
    }
  }
  return '\uFEFF' + lines.join('\r\n') + '\r\n'
}
