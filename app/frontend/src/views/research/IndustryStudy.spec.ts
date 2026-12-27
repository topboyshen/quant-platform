import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import IndustryStudy from './IndustryStudy.vue'
import * as industry from './industry'
import { books, fields, industryName, mapping, protocol, tiers, validate, type Daily, type Period, type Report, type Sector } from './industry'

afterEach(()=>vi.restoreAllMocks())
const codes=Object.keys(mapping)
const dates=['2020-01-02','2022-10-31','2023-06-01','2024-03-01','2026-11-13','2026-12-25']
const hash='f'.repeat(64)
const decision={stop:true,pause:[],status:'stop' as const,promotion_allowed:false as const}
function period(from:string,through:string):Period {
  const stats={net:0,end:300000,commission:0,slippage:0,rounding:0,avg_exposure:0,max_exposure:0,max_group:0,
    average_positions:0,drawdown:0,peak:'',trough:'',drop:0,fills:0,unfilled_orders:0,residual_days:0,cash:300000,receivable:0,turnover:0}
  const daily:Daily[]=[from,through].map(day=>[day,300000,300000,300000,300000,300000,0,0,0,0,0])
  const costs=[4,2,6].flatMap(block=>[0,100,200,300,500,1000,2000,100].map((monthly,i)=>{
    const upfront=i===7?600:0, nominal=12*monthly+upfront
    return {monthly,upfront,nominal,block,future:nominal,profit:-nominal,edge:-nominal,low:-nominal,high:-nominal,wins:0}
  }))
  const group=codes.slice(0,3)
  const caseFor=():Period['cases']['standard']=>({
    stats:{D:stats,P:stats,R:stats,V:stats,E:stats}, daily,receipt:hash,
    economics:{spread:0,months:12,periods:0,dropped_tail:2,factor:12,initial_factor:1,cases:costs},
    rolling:[{start:from.slice(0,7),through,spread:0,D_gap:0,D_net:0,D_dd:0}],
    components:codes.map(code=>({code,D:0,P:0,delta:0})),
    withdrawals:Object.fromEntries(books.map(k=>[k,{all_paid:0,preserved:0,median_gap:60000,continuous_gap:60000}])) as Period['cases']['standard']['withdrawals'],
    blocks:[{day:from,through,edge:0,cumulative:0,actual_days_different:0,days:2}],
  })
  return {
    from,through,sessions:2,selected:1,empty:1,fills:3,changed:0,verdict:decision,
    cycles:[{day:from,signal:from.slice(0,4)==='2020'?'2019-12-31':'2024-02-29',end:null,common:9,
      baskets:{D:group,P:group,V:group,E:codes,R:group},reselect:true,added:[],displaced:[],leaders:[],fills:group,choice:null}],
    outcomes:codes.map(code=>({day:from,code,leader:false,price:false,active:false,common:true,D:group.includes(code),
      P:group.includes(code),ret:null,added:false,displaced:false,stock_ew:null,stock_cap:null,stock_count:12,stock_matched:0})),
    contrasts:[],cases:Object.fromEntries(tiers.map(k=>[k,caseFor()])) as Period['cases'],
  }
}
function fixture():Report {
  const history=dates.map((day,i)=>{
    const reason=i===2?'no_current_classification':null, known=!reason
    const industry:Sector[]=Object.values(mapping).map(g=>known?[g,null,12,12,4,6,2,.5,.5,.01,.01,.04,.04,0,false,false,false,1,1,6,6]:
      [g,reason,0,0,0,0,0,null,null,null,null,null,null,0,null,null,null,0,0,0,0])
    const row={status:'eligible',leader:known?false:null,price:known?false:null,common:known,
      transition:'off',streak:0,ret60:.01,joint_days:0,price_days:0}
    return {day,published:known?day.slice(0,4)+'-01-01':null,snapshot:day.slice(0,4)+'-01-01',
      total:3000,classified:known?3000:0,valid:known?3000:0,matched:known?100:0,weight:100,industry,
      reason,etf:Object.fromEntries((i===5?[]:codes).map(c=>[c,row]))}
  })
  for (const f of history) f.snapshot=new Date(Date.parse(f.day)-86400000).toISOString().slice(0,10)
  return structuredClone({
    format:'qp.industry.v1',protocol,signal_root:hash,initial:300000,withdrawal:30000,historical:true,books:[...books],
    promotion_allowed:false,actual_expenses:false,forward_samples:0,verdict:decision,seed:20261210,block:4,draws:10000,
    source:{point_in_time:false,snapshot:dates[4],stock_digest:hash,etf_digest:hash,stock_revision:'dummy',
      names:{},publications:[],snapshots:[],weight_proxy:'000985.SH'},
    market:{fields,history,status:{},mapping:Object.fromEntries(codes.map(c=>[c,{label:'测试',group:mapping[c]}]))},
    bands:{early:period(dates[0],dates[1]),recent:period(dates[3],dates[4])},
  })
}

it('rejects inconsistent timing, breadth, late prices, re-tagged windows and changed balances',()=>{
  expect(()=>validate(fixture())).not.toThrow()
  for (const alter of [
    (r:Report)=>{r.market.history[0].published=dates[0]},
    (r:Report)=>{r.market.history[0].industry[0][14]=true},
    (r:Report)=>{r.market.history[5].etf=r.market.history[4].etf},
    (r:Report)=>{r.bands.recent.cycles[0].signal=dates[3]},
    (r:Report)=>{r.bands.early.cases.late.daily[1][1]=100},
    (r:Report)=>{r.bands.recent.cases.partial.economics.cases[0].future=1},
    (r:Report)=>{r.bands.recent.verdict.status='pause'},
    (r:Report)=>{r.bands.recent.selected=0},
  ]) {
    const f=fixture()
    alter(f)
    expect(()=>validate(f)).toThrow()
  }
  expect(industryName('83',dates[0])).toBe('卫生')
  expect(industryName('83',dates[5])).toBe('教育')
})
it('shows a local-only report, changes assumptions and keeps the two end dates apart',async()=>{
  vi.spyOn(industry,'openIndustry').mockResolvedValue(fixture())
  const wrapper=mount(IndustryStudy,{props:{embedded:new File(['fixture'],'example')}})
  try {
    await flushPromises()
    expect(wrapper.text()).toContain('停止本版盈利候选')
    await wrapper.findAll('nav button')[1].trigger('click')
    expect(wrapper.text()).toContain('超出样本')
    await wrapper.findAll('nav button')[2].trigger('click')
    expect(wrapper.text()).toContain('无法判断当天的 ETF 主线')
    await wrapper.find('.ix-map input[type=range]').setValue(2)
    expect(wrapper.text()).toContain('缺有效分类')
    await wrapper.findAll('nav button')[3].trigger('click')
    await wrapper.get('[aria-label="新增开支"]').setValue('7')
    expect(wrapper.text()).toContain('-1,800')
    await wrapper.get('[aria-label="成交情景"]').setValue('partial')
    await wrapper.findAll('nav button')[4].trigger('click')
    expect(wrapper.text()).toContain(protocol)
  } finally {wrapper.unmount()}
})
it('fails closed on a broken local file',async()=>{
  vi.spyOn(industry,'openIndustry').mockRejectedValue(new Error('bad receipt'))
  const wrapper=mount(IndustryStudy,{props:{embedded:new File(['broken'],'bad.gz')}})
  await flushPromises()
  expect(wrapper.get('[role=alert]').text()).toContain('无法核对')
  expect(wrapper.find('.ix-summary').exists()).toBe(false)
  wrapper.unmount()
})
