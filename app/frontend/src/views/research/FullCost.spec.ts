import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import FullCost from './FullCost.vue'
import * as cost from './costs'

afterEach(() => vi.restoreAllMocks())

// Synthetic constant-NAV books keep the arithmetic transparent.
function report() {
  const months = Array.from({ length: 12 }, (_, i) => {
    const month = '2024-' + String(i+1).padStart(2,'0')
    return { month, through: month+'-25', complete: true, active: 0, reference: 0, spread: 0, active_end: 300000, reference_end: 300000 }
  })
  const complete = { coverage_confirmed:false, listed_cash:0, listed_time:0, listed_minutes:0, reference_cash:0, reference_time:0,
    missing_rates:0, economic_profit:null, cash_profit:null, economic_edge:null }
  const whole = { active:0,reference:0,months:12,spread:0,factor:12,initial_factor:1,break_even:0 }
  const stats = { net:0, end:300000, price_net:0, receivable:0, available:300000, cash:300000, commission:0, slippage:0,
    fills:0, minimum_hits:0, forced_exit:0, risk_trim:0, unfilled:0, vol:0, drawdown:0, avg_exposure:0, drop:0, peak:'', trough:'',
    tail_5pct:0, underwater_calendar_days:0, cagr:0, recovered:null, turnover:0 }
  const rows = months.map(m => ({...m, net:0, opening:300000, ending:300000, cash:300000,available:300000,
    invested:0,gross_ex_dividend:0,rounding:0,commission:0,slippage:0,dividend:0,receivable:0,positions:{},events:[],issues:[]}))
  const rate = {commission:0.0003,minimum:5,slip:0.0005,buy_extra:0,sell_extra:0}
  const double = {...rate,commission:0.0006,minimum:10,slip:0.001}
  const scenario: cost.Scenario = {
    months, stats:{Mr:stats,L:stats,Er:stats}, ledgers:{Mr:rows,L:rows,Er:rows}, checks:{Mr:[],L:[],Er:[]},
    overlap:{risk_matched:null,mean_shared_weight:0,largest_exposure_gap:0},
    rates:{Mr:rate,L:rate,Er:rate}, screen:{status:'paused',stops:['nonpositive_edge'],promotion_allowed:false},
    economics:{ whole,draws:10000,seed:20261210,block:4,median_break_even:0,rest_break_even:null,removed:['2024-01'],
      cases: [0,100,200,300,500,1000,2000,100].map((monthly,i) => {
        const upfront = i===7 ? 600 : 0
        const x = -12*monthly-upfront
        return { monthly,upfront,profit:x,edge:x,median:x,low:x,high:x,rest:null,ahead:0,both_count:0 }
      }) },
    external:{ actual_net:null, covered_months:0,summary:complete,months:months.map(m => ({...complete,month:m.month})) },
    rolling:[{...whole,start:'2024-01',through:'2024-12-25',blocked:false,Mr_gap:60000,L_gap:60000,
      matched_paid:300000,Mr_individual_end:0,L_individual_end:0,matched_spread:0}],
    withdrawals:{Mr:{full:0,preserved:0},L:{full:0,preserved:0}},
  }
  const costs = {standard:scenario, double:structuredClone(scenario),adverse:structuredClone(scenario)}
  costs.double.rates = {Mr:double,L:double,Er:double}
  costs.adverse.rates.Mr = {...rate,slip:0.001}
  return {
    format:'qp.costs.v1',protocol_sha256:cost.protocol,manifest:'1'.repeat(64),initial:300000,monthly_target:30000,
    from:'2024-01-01',through:'2024-12-25',sessions:240,simulation_only:true,status:'paused',promotion_allowed:false,
    forward_trials_added:0,actual_net:null,personal_loss_limit:null,quotes_verified:false,distributions_settled:false,
    taxes_verified:false,receipts:{status:'unverified'},costs:costs as cost.Report['costs'],
    names:Object.fromEntries(Array.from({length:8},(_,i)=>[String(510300+i),'模拟'+i])),
  }
}

it('deducts external costs once, including time and the benchmark cost, with the correct opportunity factors', () => {
  const s=cost.validate(report()).costs.standard
  const v={cash:'50',minutes:'30',rate:'100',upfront:'600',benchmark:'40'}
  const original=structuredClone(s)
  expect(cost.calculate(s,v)).toMatchObject({profit:-1800,cashProfit:-1200,edge:-1320,delta:60,time:50})
  expect(s).toEqual(original)
  s.economics.whole.factor=15
  s.economics.whole.initial_factor=1.1
  expect(cost.calculate(s,v)?.edge).toBe(-1560)
  for(const bad of [{minutes:'1.1'},{rate:''},{cash:'-1'},{upfront:'5e2'},{benchmark:''},{cash:'NaN'}]) {
    expect(cost.calculate(s,{...v,...bad})).toBeNull()
  }
  expect(cost.calculate(s,{...v,minutes:'0',rate:''})?.time).toBe(0)
})

it('rejects unverified gains, altered cash, mismatched risks and inflated counts even with a new filename hash', () => {
  for(const damage of [
    (d:cost.Report)=>{d.protocol_sha256='0'.repeat(64)},
    (d:cost.Report)=>{d.promotion_allowed=true},
    (d:cost.Report)=>{d.forward_trials_added=1},
    (d:cost.Report)=>{d.costs.standard.external.summary.economic_edge=0},
    (d:cost.Report)=>{d.costs.standard.ledgers.Mr[2].cash=2000},
    (d:cost.Report)=>{d.costs.adverse.rates.Mr.slip=0},
    (d:cost.Report)=>{d.costs.double.stats.Mr.drawdown=0.18},
    (d:cost.Report)=>{d.costs.double.economics.cases[2].profit=0},
    (d:cost.Report)=>{d.costs.standard.economics.cases[3].both_count=2},
    (d:cost.Report)=>{d.costs.standard.months[0].complete=false},
    (d:cost.Report)=>{d.costs.double.withdrawals.Mr.preserved=1},
  ]) {
    const sample=report()
    damage(sample)
    expect(()=>cost.validate(sample)).toThrow()
  }
})

it('clears a stale file and keeps missing wages separate from zero', async () => {
  const mock=vi.spyOn(cost,'openReport').mockResolvedValueOnce(cost.validate(report()))
  const embedded = new File(['data'],'data.gz')
  const wrapper=mount(FullCost,{props:{embedded}})
  try {
    await flushPromises()
    expect(wrapper.text()).toContain('真实净收益未知')
    await wrapper.findAll('nav button')[1].trigger('click')
    expect(wrapper.get('.answer').text()).toContain('-1,200')
    await wrapper.findAll('.fields input')[2].setValue('')
    expect(wrapper.get('[role=alert]').text()).toContain('需要时薪')
    await wrapper.findAll('tbody button')[7].trigger('click')
    expect(wrapper.get('.answer').text()).toContain('-1,800')
    await wrapper.findAll('nav button')[2].trigger('click')
    expect(wrapper.text()).toContain('未确认')
    await wrapper.findAll('nav button')[4].trigger('click')
    expect(wrapper.text()).toContain('尚未载入对账档案')
    expect(wrapper.text()).toContain('本页只展示已保存的记录')
    mock.mockRejectedValueOnce(new Error('bad file'))
    const input=wrapper.get('input[type=file]')
    Object.defineProperty(input.element,'files',{value:[embedded]})
    await input.trigger('change')
    await flushPromises()
    expect(wrapper.text()).toContain('无法核验')
    expect(wrapper.find('nav').exists()).toBe(false)
  } finally { wrapper.unmount() }
})
