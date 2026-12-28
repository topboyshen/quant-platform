import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { mapping } from './industry'
import { protocol as entryReview } from './rebound'
import { protocol as prior } from './patience'
import * as loader from './competition'
import { books, protocol, tiers, validate, type Book, type Period, type Report } from './competition'
import CompetitionStudy from './CompetitionStudy.vue'

const hash = 'a'.repeat(64)
const roots = (keys: string) => Object.fromEntries(keys.split(' ').map(k => [k, hash]))
const groups = Object.fromEntries(Object.entries(mapping).map(([etf, group]) => [group, [etf, '合成' + group]]))
const byBook = (make: (b: Book) => unknown) => Object.fromEntries(books.map(b => [b, make(b)]))
const moves = { total: 0, skip: 0, refill: 0, order: 0 }
const verdict = {
  ...moves, status: 'stop', stop: true, direction: 0, profit: 0, matched: 0, sparse: true,
  above_random: false, above_simple: false, drawdown_flag: false, promotion_allowed: false,
}
const seed = 20261210

// Five industries request three slots. Only the third industry's order fills.
// A second batch tests a full book, a held sector and the P restriction.
function fixture(): Report {
  function period(from: string, through: string) {
    const day = (n: number) => new Date(Date.parse(from) + n * 86400000).toISOString().slice(0, 10)
    const days: string[] = []
    for (let n = 0; day(n) <= through; n++) if (n < 25 || day(n).endsWith('-09') || day(n) === through) days.push(day(n))
    const field = Object.keys(groups).sort().map((group, i) => ({
      group, etf: groups[group][0], prior_share: .01, share: (.8 + .25 * i) * .01, strength: .8 + .25 * i,
      active: i !== 0, leader: true, common: true, source: hash,
    }))
    const curve = [...Array(10).fill(0), ...Array(6).fill(-.03125), 0, ...Array(4).fill(.125)]
    const second = { peak: 0, pace: 0, burst: null, recover: null, reach: null, observed: 5 }
    const events = [0, 1, 2, 3, 4, 2, 5].map((k, i) => {
      const x = field[k], signal = days[Number(i >= 5)], event = signal + '/' + x.etf
      const dates = days.slice(1 + Number(i >= 5), 22 + Number(i >= 5))
      return {
        ...x, event, signal, entry: dates[0], name: groups[x.group][1], field, field_root: hash,
        protocol: entryReview, entry_protocol: protocol, evidence: hash, origin: hash, seal: hash,
        order: i % 5 + 1, priority: i < 5 ? 5 - i : 7 - i, qualifies: true,
        admission: i < 3 ? 'admitted' : i === 5 ? 'overlap' : 'capacity',
        codes: ['000002', '000001', '000003'], names: ['合成甲', '合成乙', '合成丙'],
        review: { eligible: 5, valid: 5, needed: 5, up: 2, down: 3, flat: 0, universe: hash, regime: 'fade',
          sector: -.01, sector_prices: [100, 99, 100, 99, 100, 99] },
        dates, asof: dates[10], peer_asof: dates[9], left: { low: 0, high: 0, width: 0 },
        right: { low: -.03125, high: 0, width: .03125 }, tight: false, floor: false, breadth: false,
        votes: 0, state: 'weak', ten: curve[10], losing: true, eligible: true, prefix: curve.slice(0, 11),
        later: { ...second, event, asof: dates[15], prior: hash, seal: hash, curve: curve.slice(0, 16), active: false },
        ...second, recover: 16, burst: 17, reach: 17, observed: 10, curve, complete: true, whole: .125, big: true,
        tail: 1.125 / .96875 - 1, bridge: 0, after: .125, waiting: 1 / .96875 - 1, red: true, clock: 'open',
      }
    })
    const months = days.filter((d, i) => days[i + 1]?.slice(0, 7) !== d.slice(0, 7)).map(end => ({
      month: end.slice(0, 7), through: end, complete: end !== '2026-11-13', reference_end: 300000, active_end: 300000,
    }))
    const n = months.filter(m => m.complete).length
    const economics = { active: 0, reference: 0, spread: 0, months: n, factor: n, initial_factor: 1, break_even: 0 }
    const windows = Array.from({ length: n - 11 }, (_, i) => ({
      ...economics, start: months[i].month, through: months[i + 11].through, factor: 12, months: 12, standalone: i % 12 === 0,
      ...Object.fromEntries(books.flatMap(b => [
        [b + '_profit', 0], [b + '_paid', 300000], [b + '_gap', 60000], [b + '_nav', 0],
      ])),
    }))
    const blocks = [4, 2, 6]
    const costs = blocks.flatMap(block => [0, 100, 200, 300, 500, 1000, 2000, 100].map((monthly, i) => {
      const upfront = i === 7 ? 600 : 0, nominal = upfront + n * monthly
      return {
        block, monthly, upfront, nominal, future: nominal, edge: -nominal, profit: -nominal, low: -nominal, high: -nominal,
        wins: 0, both: false, cash_profit: -upfront - n * monthly / 2, matched_edge: -nominal, solo_wins: 0,
        solo_total: windows.filter(w => w.standalone).length, both_wins: 0,
      }
    }))
    const benchmark = { months, economics, costs, windows }
    const wallet = { cash: 300000, invested: 0, nav: 300000, receivable: 0, drawdown: 0, seal: hash }
    const cases = Object.fromEntries(tiers.map(tier => {
      const lag = Number(tier === 'lag_all'), sold = (b: Book) => b === 'K' ? 21 : 17 + lag
      const capital = (b: Book) => b === 'N' ? 0 : (sold(b) - 1 - lag - Number(b === 'C' && tier === 'delay')) * 1000
      const stats = byBook(b => ({
        ...wallet, profit: 0, costs: 0, blocked: 0, retries: 0, open_lots: 0, issues: {}, gross_cash: 0, tax: 0, drop: 0,
        buys: Number(b !== 'N'), sells: Number(b !== 'N'), commission: 0, slippage: 0, stamp: 0, transfer: 0,
        days: days.length, paid: 0, gap: 0, mean_exposure: capital(b) / days.length / 300000,
      }))
      const daily = byBook(b => days.map((day, i) => {
        const invested = b !== 'N' && i > 0 && i < sold(b) ? 1000 : 0
        return { ...wallet, day, opening: 300000, previous: i ? hash : null, paid: 0, exposure: invested / 300000,
          invested, cash: 300000 - invested, positions: invested ? { '000002': [100, 10] } : {} }
      }))
      const equal = Object.fromEntries(books.slice(1).map(b => {
        const prior = capital('C'), other = capital(b), common = Math.min(prior, other)
        return [b, {
          net: 0, A_net: 0, fees: 0, A_fees: 0, actual: 0, matched: 0, unmatched: 0, matched_net: 0, matched_A_net: 0,
          prior, post: prior, A_prior: other, A_post: other, common_prior: common, common_post: common,
          overlap: common / Math.max(prior, other),
          scaled_overnight: 0, scaled_intraday: 0, scaled_A_overnight: 0, scaled_A_intraday: 0,
          intervals: blocks.map(block => ({ block, low: 0, high: 0, defined: 10000 })),
        }]
      }))
      const wins = { C: [4, 3, 2], R: [0, 1, 2], P: [1, 2], F: [1, 2, 3], D: [4, 3, 2], N: [0], K: [0, 1, 2], V: [0, 1, 2] }
      const counts = { C: 4, R: 5, P: 2, F: 4, D: 5, N: 1, K: 5, V: 5 }
      const attribution = events.map((e, i) => ({
        ...moves, ...byBook(() => 0), event: e.event, group: e.group, choices: byBook(b => {
          const sorted = b === 'C' || b === 'D', held = i < 5 ? [] : wins[b]
          const earlier = i >= 5 ? [] : wins[b].filter(j => sorted ? j > i : j < i)
          const overlap = i === 5 && b !== 'N', release = i === 2 && b !== 'N' && b !== 'K'
          const reason = b === 'N' && i ? 'growth' : i === 0 && ['C', 'F', 'P'].includes(b) ? 'inactive'
            : b === 'P' && i > 2 ? 'shadow' : overlap ? 'overlap' : wins[b].includes(i) ? 'admitted' : 'capacity'
          return {
            reason, admitted: reason === 'admitted', eligible: ['admitted', 'overlap', 'capacity'].includes(reason),
            held: held.map(j => events[j].event), earlier: earlier.map(j => events[j].event), same: overlap, free: 3 - held.length,
            contenders: i < 5 ? counts[b] : Number(!['N', 'P'].includes(b)), contest: i < 5 && counts[b] > 3,
            rank: sorted ? e.priority : e.order, buys: Number(i === 2 && b !== 'N'),
            released: release ? days[sold(b) + 1] : null, slot_days: release ? 20 - sold(b) : 0,
          }
        }),
      }))
      return [tier, {
        ...benchmark, benchmarks: { R: benchmark, K: benchmark, V: benchmark }, stats, equal, daily: tier === 'standard' ? daily : {},
        efficiency: byBook(b => ({ capital_days: capital(b), efficiency: b === 'N' ? null : 0 })),
        payouts: byBook(() => ({ full: 0, preserve: 0, median_gap: 60000 })), attribution,
        capacity: { ...moves, priority: 0, filter: 0, inverse: 0, hold: 0, universal: 0, new_net: 0, displaced: 0, common: 0,
          added: 2, lost: 2, filled: 0, contests: 1, competing: 1, changed: 1, reordered: 1, priority_changed: 1,
          sparse: true, change_sparse: true, order_sparse: true },
      }]
    }))
    const omissions = [...new Set(events.map(e => e.group)), from.slice(0, 4)].map(value => ({
      value, by: value.length === 4 ? 'exclude_year' : 'exclude_group', C: 0, R: 0, K: 0, V: 0, hold: 0, spread: 0, universal: 0,
    }))
    const influence = ['C', 'R'].flatMap(book => events.slice(0, book === 'C' ? 7 : 3).map((e, i) => ({
      book, event: e.event, before: book === 'C' ? i >= 2 && i < 5 : true, after: false,
      profit: 0, difference: 0, direct: 0, downstream: 0, versus: 0,
    })))
    return {
      from, through, sessions: days.length, onsets: 7, admitted: 3, events, cases, verdict, influence, omissions,
      parent: roots('signal_root events predictions fills accounts confirmation second'), forecast_root: hash, confirmation_root: hash,
      random: { seed, paths: 999, unique: 1, median: 0, at_least: 999, target: 0, pool: 7, planned: 6,
        equal: 999, low: 0, high: 0, median_exposure: 0 },
    }
  }
  return JSON.parse(JSON.stringify({
    format: 'qp.competition.v1', protocol, historical: true, actual_expenses: false, promotion_allowed: false,
    forward_samples: 0, seed, initial: 300000, withdrawal: 30000, block: 4, draws: 10000, books, groups,
    source: { patience_protocol: prior, point_in_time: false,
      ...roots('patience_digest trades_digest stock_digest etf_digest execution_digest industry_root') },
    table_roots: roots('signals events forecasts confirmations breadth seats comparisons field offers decisions legs matched accounts monthly daily trades issues holdings windows costs attribution random influence omissions benchmarks'),
    bands: { recent: period('2024-03-01', '2026-11-13'), early: period('2020-01-02', '2022-10-31') },
    verdict: { ...verdict, early_direction: 0 },
  }))
}

afterEach(() => { vi.restoreAllMocks() })

it('reconstructs concurrent demand, same-sector overlap, failed fills and the two allocation orders', () => {
  const report = fixture()
  validate(report)
  const rows = report.bands.recent.cases.standard.attribution
  expect(rows[3].choices.P.reason).toBe('shadow')
  expect(rows[3].choices.F.admitted).toBe(true)
  expect(rows[4].choices.F.admitted).toBe(false)
  expect(rows[4].choices.C.admitted).toBe(true)
  expect(rows[5].choices.R).toMatchObject({ same: true, reason: 'overlap', free: 0, contest: false })
  expect(rows[6].choices.C).toMatchObject({ contenders: 1, free: 0, contest: false })
})

it('rejects shifted evidence, leaked capacity, changed recipients and incorrect attribution', () => {
  const tests: ((p: Period) => void)[] = [
    p => { p.parent.second = 'b'.repeat(64) },
    p => { p.events[2].field.pop() },
    p => { p.events[3].strength += .01 },
    p => { p.events[1].active = false },
    p => { p.events[4].priority++ },
    p => { p.events[1].entry_protocol = entryReview },
    p => { p.events[5].field[5].leader = false },
    p => { p.events[4].later.asof = p.events[4].dates[16] },
    p => { p.events[1].waiting = 0 },
    p => { p.cases.standard.attribution[2].choices.C.released = p.events[2].dates[16] },
    p => { p.cases.lag_all.attribution[2].choices.V.released = p.events[2].dates[17] },
    p => { p.cases.standard.attribution[3].choices.C.buys++ },
    p => { p.cases.standard.attribution[5].choices.C.held.pop() },
    p => { p.cases.standard.attribution[5].choices.R.reason = 'capacity' },
    p => { p.cases.standard.attribution[3].choices.P.admitted = true },
    p => { p.cases.double.attribution[3].choices.C.earlier.pop() },
    p => { p.cases.double.attribution[6].choices.R.contest = true },
    p => { p.cases.double.attribution[0].choices.P.reason = 'shadow' },
    p => { p.cases.delay.attribution[2].order++ },
    p => { p.cases.delay.capacity.displaced++ },
    p => { p.cases.lag_all.capacity.order_sparse = false },
    p => { p.cases.standard.capacity.changed++ },
    p => { p.omissions[0].R++ },
    p => { p.influence[7].versus++ },
    p => { p.influence[4].direct++ },
    p => { p.influence[0].after = true },
    p => { p.random.planned++ },
    p => { p.verdict.above_simple = true },
  ]
  const original = fixture()
  for (const edit of tests) {
    const r = structuredClone(original)
    edit(r.bands.early)
    expect(() => validate(r), String(edit)).toThrow()
  }
})

it('rejects drift in costs, independent controls, matched shares, monthly windows or payout status', () => {
  const tests: ((p: Period) => void)[] = [
    p => { p.cases.standard.stats.K.tax++ },
    p => { p.cases.adverse.stats.R.seal = 'b'.repeat(64) },
    p => { p.cases.delay.stats.C.issues.late_beyond_window = 1 },
    p => { p.cases.standard.efficiency.C.capital_days++ },
    p => { p.cases.standard.equal.K.intervals[1].defined-- },
    p => { p.cases.lag_all.equal.P.matched++ },
    p => { p.cases.standard.equal.R.A_fees++ },
    p => { p.cases.standard.benchmarks.V.months[1].reference_end++ },
    p => { p.cases.standard.benchmarks.K.costs[7].solo_wins++ },
    p => { p.cases.double.benchmarks.V.costs[2].both_wins++ },
    p => { p.cases.double.benchmarks.R.costs[0].matched_edge++ },
    p => { p.cases.double.benchmarks.K.windows[1].standalone = true },
    p => { p.cases.lag_all.costs[23].future++ },
    p => { p.cases.delay.payouts.N.preserve++ },
    p => { p.cases.double.windows[4].R_gap++ },
  ]
  const original = fixture()
  for (const edit of tests) {
    const r = structuredClone(original)
    edit(r.bands.recent)
    expect(() => validate(r), String(edit)).toThrow()
  }
})

it('rejects wrong versions and unverified claims', () => {
  const report = fixture()
  for (const patch of [
    { protocol: prior }, { format: 'qp.patience.v1' }, { forward_samples: 1 }, { promotion_allowed: true },
    { actual_expenses: true }, { verdict: { ...report.verdict, early_direction: 5 } },
    { source: { ...report.source, point_in_time: true } }, { table_roots: { ...report.table_roots, offers: 'wrong' } },
  ]) expect(() => validate({ ...report, ...patch } as Report)).toThrow()
})

it('updates all three fee comparisons, distinguishes rolling and payout books and clears stale results', async () => {
  vi.spyOn(loader, 'openCompetition').mockResolvedValueOnce(fixture()).mockRejectedValue(new Error('invalid'))
  const w = mount(CompetitionStudy)
  try {
    const choose = async () => {
      const input = w.get('input[type=file]')
      Object.defineProperty(input.element, 'files', { configurable: true, value: [new File(['x'], 'x.json.gz')] })
      await input.trigger('change')
      await flushPromises()
    }
    const click = (name: string) => w.findAll('button').find(x => x.text() === name)!.trigger('click')
    const select = (key: string, value: string) => w.get('select[aria-label="' + key + '"]').setValue(value)
    expect(w.text()).toContain('无需解压')
    await choose()
    expect(w.text()).toContain('停止本版盈利候选')
    expect(w.findAll('table[aria-label="两期执行压力"] tbody tr')).toHaveLength(10)
    await select('新增个人开支', '7')
    expect(w.get('[data-testid=cost-results]').text()).toContain('-3,800.00')
    expect(w.text()).toContain('60,000.00 元')
    expect(w.findAll('table[aria-label="十二个月窗口"] tbody tr')).toHaveLength(2)
    await click('全部窗口')
    expect(w.findAll('table[aria-label="十二个月窗口"] tbody tr')).toHaveLength(21)
    await w.get('[aria-label="滚动起始月"]').setValue('12')
    expect(w.get('[data-testid=window]').text()).toContain('2025-03')
    for (const b of ['R', 'K', 'V']) {
      await select('经济对照', b)
      expect(w.get('[data-testid=cost-results]').text()).toContain('C − ' + b)
    }
    await click('早期反证')
    expect(w.get('[data-testid=cost-results]').text()).toContain('-4,000.00')
    await w.get('button[aria-label="每月 200 元"]').trigger('click')
    expect(w.get('[data-testid=cost-results]').text()).toContain('-6,800.00')
    await click('八账与同额')
    expect(w.findAll('table[aria-label="八本账户"] tbody tr')).toHaveLength(8)
    await select('对照账户', 'N')
    expect(w.get('[data-testid=bridge]').text()).toContain('0.00%')
    await select('执行情景', 'delay')
    expect(w.find('input[type=range]').exists()).toBe(false)
    await choose()
    expect(w.get('[role=alert]').text()).toContain('文件核验失败')
    expect(w.find('nav').exists()).toBe(false)
    expect(w.find('table').exists()).toBe(false)
  } finally {
    w.unmount()
  }
})

it('keeps future results concealed across batches, filters, periods and replay links in the embedded viewer', async () => {
  const open = vi.spyOn(loader, 'openCompetition').mockResolvedValue(fixture())
  const embedded = new File(['x'], 'test.gz')
  const w = mount(CompetitionStudy, { props: { embedded } })
  try {
    await flushPromises()
    const click = (name: string) => w.findAll('button').find(x => x.text() === name)!.trigger('click')
    const hidden = () => {
      expect(w.find('[data-testid=reveal]').exists()).toBe(false)
      expect(w.text()).not.toContain('原三席等额涨幅')
      expect(w.text()).not.toContain('实际净差')
    }
    expect(open).toHaveBeenCalledWith(embedded)
    expect(w.find('input[type=file]').exists()).toBe(false)
    await click('名额竞争')
    await w.get('[aria-label="同日排序"]').trigger('click')
    await w.get('.ls-jump').trigger('click')
    hidden()
    expect(w.findAll('table[aria-label="八账分配"] tbody tr')).toHaveLength(8)
    expect(w.findAll('table[aria-label="九行业截面"] tbody tr')).toHaveLength(9)
    await click('查看成交与结果')
    expect(w.get('[data-testid=reveal]').text()).toContain('获配未买成')
    await w.get('[aria-label="机会范围"]').setValue('full')
    hidden()
    expect(w.text()).toContain('开场已满')
    await w.get('[aria-label="占位账户"]').setValue('P')
    expect(w.text()).toContain('P 的决定 · R 未获配')
    await click('查看成交与结果')
    await w.get('[aria-label="执行情景"]').setValue('double')
    hidden()
    await click('查看成交与结果')
    await click('早期反证')
    hidden()
    await click('随机与剔除')
    expect(w.findAll('table[aria-label="逐次重放"] tbody tr')).toHaveLength(7)
    await w.get('[aria-label=单次重放]').setValue('3')
    expect(w.get('[data-testid=impact]').text()).toContain('新 C − R')
    await click('R 跳过一次')
    expect(w.findAll('table[aria-label="逐次重放"] tbody tr')).toHaveLength(3)
    await w.get('.ls-jump').trigger('click')
    hidden()
    expect((w.get('select[aria-label="执行情景"]').element as HTMLSelectElement).value).toBe('standard')
  } finally {
    w.unmount()
  }
})
