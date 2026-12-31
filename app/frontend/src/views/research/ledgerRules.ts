import type { Ledger } from './signalLedger'

export const wan = (amount: number) => amount / 10000 + ' 万元'
export const rateText = (rate: number) => Number((100 * rate).toFixed(5)) + '%'

type EtfFees = Pick<Ledger['rules'], 'lot_size' | 'commission_rate' | 'min_commission' | 'slippage_rate' | 'stamp_duty_rate'>

export function etfFees(rules: EtfFees) {
  return 'ETF 一手 ' + rules.lot_size + ' 份。买卖各计佣金 ' + rateText(rules.commission_rate)
    + '，单边最低 ' + rules.min_commission + ' 元，滑点各 ' + rateText(rules.slippage_rate)
    + '，卖出印花税 ' + rateText(rules.stamp_duty_rate) + '。'
}
