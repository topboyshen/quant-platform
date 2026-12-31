// Independent ETF round-trip illustration for one funded purchase and sale.
// Mirrors compute_ledger's default costs. It never affects research evidence or order sizes.
const k = 10000n
const scale = k ** 3n // four place price × slippage factor × commission factor
const lotSize = 100n, slip = 5n, rate = 3n, minimum = 5n * scale
// The lightweight ETF page uses the calculator's own terms without requesting an account.
export const trialFees = {
  lot_size: Number(lotSize), commission_rate: Number(rate) / Number(k), min_commission: Number(minimum / scale),
  slippage_rate: Number(slip) / Number(k), stamp_duty_rate: 0,
}
const max = (a: bigint, b: bigint) => a > b ? a : b
const min = (a: bigint, b: bigint) => a < b ? a : b
const fee = (value: bigint) => max(minimum, value * rate / k)
const yuan = (value: bigint) => Number(value) / Number(scale)

function parse(value: string, digits: number) {
  const s = value.trim()
  if (!/^\d{1,8}(?:\.\d{1,4})?$/.test(s)) return null
  const [whole, part = ''] = s.split('.')
  if (part.length > digits) return null
  return BigInt(whole + part.padEnd(digits, '0'))
}

export function roundTrip(budget: string, price: string, extra: string) {
  const cash = parse(budget, 2), quote = parse(price, 4), personal = parse(extra, 2)
  if (!cash || !quote || personal === null) return { state: 'input' } as const
  const capital = cash * scale / 100n
  const lot = quote * lotSize * (k + slip)
  // Respect the minimum and proportional fees simultaneously, even on an exact lot boundary.
  const lots = min((capital - minimum) / (lot * k), capital / (lot * (k + rate)))
  if (lots < 1n) return { state: 'unfunded' } as const
  const buy = lots * lot * k
  const debit = buy + fee(buy)
  const outlay = debit + personal * scale / 100n
  const flatSale = quote * lots * lotSize * (k - slip) * k
  const outcomes = [-1, 0, 1].map(move => {
    const sale = flatSale * BigInt(100 + move) / 100n
    return { move, net: yuan(sale - fee(sale) - outlay) }
  })
  // Require net proceeds after either fee to cover the purchase and the extra cost.
  // Round the required change UP by at most 0.0001 percentage points.
  const unit = 1000000n
  const ceilRatio = (n: bigint, d: bigint) => (unit * n + d - 1n) / d
  const threshold = max(ceilRatio(outlay + minimum, flatSale), ceilRatio(outlay * k, flatSale * (k - rate)))
  return {
    state: 'ready', outcomes, requiredPct: Number(threshold - unit) / 10000,
    shares: Number(lots * lotSize), tradingCost: yuan(debit - flatSale + fee(flatSale)),
    extra: Number(personal) / 100,
  } as const
}
