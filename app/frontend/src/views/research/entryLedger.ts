// The two fixed-expiry studies vary the entry clock, but share the account and cost protocol.
import { validateAccount, type Period, type Case as BaseCase, type Day } from './leaders'

type Num = number | null
type WindowMetric = 'profit' | 'paid' | 'nav' | 'gap'
type Values<B extends string> = Record<`${B}_${WindowMetric}`, number>
const metric = (w: Values<string>, book: string, key: WindowMetric) => w[`${book}_${key}`]
interface Matched {
  net: number
  A_net: number
  fees: number
  A_fees: number
  actual: number
  matched: number
  matched_net: number
  matched_A_net: number
  unmatched: number
  overlap: Num
  prior: number
  post: number
  A_prior: number
  A_post: number
  common_prior: number
  common_post: number
  scaled_overnight: number
  scaled_intraday: number
  scaled_A_overnight: number
  scaled_A_intraday: number
}

export type EntryCase<Book extends string, Active extends Book, Reference extends Exclude<Book, Active>> = Pick<BaseCase, 'costs' | 'economics' | 'months'> & {
  stats: Record<Book, BaseCase['stats']['A']>
  daily: Record<Book, Day[]>
  equal: Record<Exclude<Book, Active>, Matched> & Record<Reference, Matched & {
    intervals: { block: number; low: number; high: number; defined: number }[]
  }>
  payouts: Record<Book, BaseCase['payouts']['A']>
  windows: ({
    start: string
    through: string
    spread: number
    factor: number
    initial_factor: number
  } & Values<Book>)[]
}

function check(ok: boolean) {
  if (!ok) throw new Error('模拟账户或开支核验失败。')
}
const near = (a: number, b: number) => Number.isFinite(a) && Number.isFinite(b) && Math.abs(a - b) < 1e-6
const same = (a: Num, b: Num) => a === null || b === null ? a === b : near(a, b)
const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0)
const interval = (low: number, high: number) => Number.isFinite(low) && Number.isFinite(high) && low <= high

export function validateLedger<Book extends string, Active extends Book, Reference extends Exclude<Book, Active>>(
  period: Pick<Period, 'sessions' | 'from' | 'through'>,
  z: EntryCase<Book, Active, Reference>, tier: string, books: readonly Book[], active: Active, benchmark: Reference,
) {
  const primary = z.stats[active], control = z.stats[benchmark], e = z.economics
  const complete = z.months.filter(m => m.complete)
  check(
    Number.isSafeInteger(e.months) && e.months >= 12 && z.windows.length === e.months - 11 &&
    e.months === complete.length && near(e.factor, sum(complete.map(m => control.nav / m.reference_end))) &&
    near(e.active, primary.profit) && near(e.reference, control.profit) && near(e.spread, primary.nav - control.nav) &&
    near(e.initial_factor, control.nav / 300000) && Number.isFinite(e.factor) && e.factor > 0 &&
    near(e.break_even, e.spread / e.factor) && z.windows.every((w, i) =>
      w.start === complete[i].month && w.through === complete[i + 11].through &&
      near(w.spread, metric(w, active, 'profit') - metric(w, benchmark, 'profit')) && Number.isFinite(w.factor) && w.factor > 0 &&
      near(w.initial_factor, 1 + metric(w, benchmark, 'profit') / 300000))
  )
  for (const b of books) {
    const stats = z.stats[b], daily = tier === 'standard' ? z.daily[b] : undefined
    if (tier === 'standard') {
      check(Array.isArray(daily) && daily!.every((d, i) => d.day === z.daily[active][i].day))
    }
    validateAccount(period, stats, daily)
    check(
      Number.isFinite(stats.drop) && stats.drop >= 0 && Number.isFinite(stats.mean_exposure) &&
      stats.mean_exposure >= 0 && stats.costs >= 0 && (stats.drop > 0) === (stats.drawdown > 0)
    )
    if (daily && stats.drop > 0) {
      const high = stats.peak === 'initial' ? 300000 : daily.find(d => d.day === stats.peak)!.nav
      const low = daily.find(d => d.day === stats.trough)!.nav
      check(near(high - low, stats.drop) && near(1 - low / high, stats.drawdown))
    }
    const payout = z.payouts[b], gaps = z.windows.map(w => metric(w, b, 'gap')).sort((a, b) => a - b)
    check(
      z.windows.every(w => metric(w, b, 'gap') >= 0 && metric(w, b, 'paid') >= 0 && Number.isFinite(metric(w, b, 'nav')) &&
        near(metric(w, b, 'gap') + metric(w, b, 'paid'), 360000)) &&
      payout.full === gaps.filter(v => v === 0).length &&
      payout.preserve === z.windows.filter(w => metric(w, b, 'gap') === 0 && metric(w, b, 'nav') >= 300000).length &&
      near(payout.median_gap, (gaps[Math.floor(gaps.length / 2)] + gaps[Math.floor((gaps.length - 1) / 2)]) / 2)
    )
    if (b === active) continue
    const x = z.equal[b as Exclude<Book, Active>], size = Math.max(x.prior + x.post, x.A_prior + x.A_post)
    check(
      [x.prior, x.post, x.A_prior, x.A_post, x.common_prior, x.common_post].every(v => Number.isFinite(v) && v >= 0) &&
      x.common_prior <= Math.min(x.prior, x.A_prior) + 1e-6 &&
      x.common_post <= Math.min(x.post, x.A_post) + 1e-6 &&
      same(x.overlap, size ? (x.common_prior + x.common_post) / size : null) &&
      near(x.net, primary.profit) && near(x.A_net, stats.profit) &&
      near(x.fees, primary.costs) && near(x.A_fees, stats.costs) &&
      near(x.actual, x.net - x.A_net) && near(x.actual, x.matched + x.unmatched) &&
      near(x.matched, x.matched_net - x.matched_A_net) &&
      near(x.matched_net, x.scaled_overnight + x.scaled_intraday - x.fees) &&
      near(x.matched_A_net, x.scaled_A_overnight + x.scaled_A_intraday - x.A_fees)
    )
  }
  const blocks = [4, 2, 6]
  check(z.equal[benchmark].intervals.length === 3 && z.equal[benchmark].intervals.every((x, i) =>
    x.block === blocks[i] && x.defined === 10000 && interval(x.low, x.high)))
  check(z.costs.length === 24)
  for (const [i, c] of z.costs.entries()) {
    check(
      c.block === blocks[Math.floor(i / 8)] && c.upfront === (i % 8 === 7 ? 600 : 0) &&
      c.monthly === [0, 100, 200, 300, 500, 1000, 2000, 100][i % 8] &&
      near(c.future, c.monthly * e.factor + c.upfront * e.initial_factor) &&
      near(c.edge, e.spread - c.future) && near(c.nominal, c.monthly * e.months + c.upfront) &&
      near(c.profit, primary.profit - c.nominal) && interval(c.low, c.high) &&
      c.wins === z.windows.filter(w => w.spread > w.factor * c.monthly + w.initial_factor * c.upfront).length
    )
  }
}
