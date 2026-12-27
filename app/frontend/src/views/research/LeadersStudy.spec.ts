import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import LeadersStudy from './LeadersStudy.vue'
import { mapping, tiers } from './industry'
import * as leaders from './leaders'
import { books, protocol, spans, validate, type Report } from './leaders'

const hash='a'.repeat(64)
const wallet={cash:300000,invested:0,nav:300000,receivable:0,drawdown:0,seal:hash}
const byBook=(f:()=>unknown)=>Object.fromEntries(books.map(k=>[k,f()]))
function fixture():Report {
  function band(from:string,through:string) {
    const signal=from, entry=from.slice(0,8)+'08', event=signal+'/515220'
    const A=['000001','000002','000003'], M=['600001','600002','600003']
    const names=Object.fromEntries([...A,...M].map((c,i)=>[c,'示例'+i]))
    const events=[{signal,entry,event,group:'06',etf:'515220',eligible:8,members:9,common:5,seal:hash,
      admission:'admitted',picks:{A,M,L:M,R:A,F:['515220']},names}]
    const summary={top1:.5,top3:1,top10pct:.5,effective:2,hits:0,retained:0,ew:0,captured:0,expected_hits:1.125,
      expected_share:.375,excluding_top3:0,vs_ew:0,matched:8,edge:0}
    const outcomes=spans.map(horizon=>({...summary,event,signal,entry,end:through,horizon,eligible:8,group:'06',
      admission:'admitted',ready:true,A:0,M:0,winners:M}))
    const contrasts=['admitted','all'].flatMap(scope=>spans.map(horizon=>({...summary,horizon,scope,candidates:1,
      matured:1,pairs:1,stocks:8,dates:1,per_day:0,complete_pairs:1,complete_edge:0,wins:0,available_hits:1,positive_groups:1})))
    const dates=Array.from({length:12},(_,i)=>String(Number(from.slice(0,4))+1)+'-'+String(i+1).padStart(2,'0')+'-16')
    const months=dates.map(day=>({month:day.slice(0,7),through:day,complete:true,active_end:300000,reference_end:300000}))
    const daily=byBook(()=>[from,...dates,through].map((day,i)=>({...wallet,day,opening:300000,previous:i?hash:null,exposure:0,paid:0,positions:{}})))
    const costs=[4,2,6].flatMap(block=>[0,100,200,300,500,1000,2000,100].map((monthly,i)=>{
      const upfront=i===7?600:0, nominal=upfront+monthly*12
      return {block,monthly,upfront,nominal,future:nominal,profit:-nominal,edge:-nominal,low:-nominal,high:-nominal,wins:0}
    }))
    const impact=Object.fromEntries(['code','group','event'].flatMap(k=>['edge','profit'].map(m=>[k+'_'+m,
      {keys:[],total:0,removed:0,remaining:0,positive:0,positive_share:null}])))
    const cases=Object.fromEntries(tiers.map(k=>[k,{months,attribution:[],impact,costs,daily:k==='standard'?daily:{},
      payouts:byBook(()=>({full:0,preserve:0,median_gap:60000})),
      windows:[{start:months[0].month,through:dates[11],spread:0,A_profit:0,M_profit:0,A_gap:60000,A_paid:300000,A_nav:0,factor:12,initial_factor:1}],
      stats:byBook(()=>({...wallet,profit:0,days:14,gross_cash:0,tax:0,costs:0,mean_exposure:0,commission:0,
        slippage:0,transfer:0,stamp:0,buys:0,sells:0,open_lots:0,blocked:3,retries:0,paid:0,gap:0,drop:0})),
      rolling:{count:1,wins:0,median:0},economics:{spread:0,active:0,reference:0,months:12,factor:12,initial_factor:1,break_even:0}}]))
    return {from,through,sessions:14,admitted:1,onsets:1,signal_root:hash,events,admission:{admitted:1},cases,outcomes,contrasts,
      random:{paths:999,at_least:999,equal:999,below:0,low:0,median:0,high:0,target:0},
      verdict:{status:'stop',stop:true,pause:[],not_ahead:books.slice(1),lower_positive:false,concentrated:[],promotion_allowed:false}}
  }
  const recent=band('2024-03-01','2026-11-13')
  return JSON.parse(JSON.stringify({
    format:'qp.leaders.v1',protocol,historical:true,promotion_allowed:false,actual_expenses:false,forward_samples:0,
    initial:300000,withdrawal:30000,block:4,draws:10000,seed:20261210,books,
    source:{point_in_time:false,weight_proxy:'000985.SH',stock_digest:hash,etf_digest:hash,execution_digest:hash,industry_root:hash,companies:9},
    groups:Object.fromEntries(Object.entries(mapping).map(([code,g])=>[g,[code,'测试组']])),
    bands:{recent,early:band('2020-01-02','2022-10-31')},verdict:recent.verdict,
  }))
}

afterEach(()=>vi.restoreAllMocks())

it('verifies both study clocks, blind picks, contribution denominators, statements and limits',()=>{
  validate(fixture())
  for (const change of [
    (r:Report)=>{r.protocol=hash},
    (r:Report)=>{Object.assign(r,{promotion_allowed:true})},
    (r:Report)=>{r.bands.recent.events[0].picks.M![0]='000001'},
    (r:Report)=>{r.bands.early.outcomes[2].hits=2},
    (r:Report)=>{r.bands.recent.contrasts[3].top3=0},
    (r:Report)=>{r.bands.recent.cases.standard.daily.A[2].cash+=1},
    (r:Report)=>{r.bands.early.cases.standard.daily.M[1].previous=null},
    (r:Report)=>{r.bands.recent.cases.double.stats.A.profit+=1},
    (r:Report)=>{r.bands.early.cases.adverse.costs[7].edge+=1},
    (r:Report)=>{r.bands.recent.cases.late.impact.event_edge.removed=100},
    (r:Report)=>{r.bands.recent.cases.partial.windows[0].A_paid=360000},
    (r:Report)=>{r.bands.recent.random.at_least=1},
    (r:Report)=>{r.bands.early.verdict.stop=false},
  ]) {
    const r=fixture()
    change(r)
    expect(()=>validate(r)).toThrow()
  }
})

it('separates measured cohorts, plans and actual cash flows when switching scenarios',async()=>{
  vi.spyOn(leaders,'openLeaders').mockResolvedValue(fixture())
  const w=mount(LeadersStudy,{props:{embedded:new File(['x'],'local.gz')}})
  const click=(s:string)=>w.findAll('button').find(b=>b.text()===s)!.trigger('click')
  try {
    await flushPromises()
    expect(w.text()).toContain('停止本版盈利候选')
    expect(w.find('input[type=range]').exists()).toBe(true)
    await w.get('select').setValue('late')
    expect(w.find('input[type=range]').exists()).toBe(false)
    await click('早期反证')
    await click('收益集中度')
    await click('5 日')
    expect(w.text()).toContain('后 5 个交易日')
    await click('逐次主线')
    expect(w.text()).toContain('示例0')
    expect(w.text()).toContain('2020-01-02')
    await w.get('[aria-label="行业"]').setValue('44')
    expect(w.text()).toContain('没有该行业')
    await click('开支与提款')
    await w.get('[aria-label="开支假设"]').setValue('7')
    expect(w.text()).toContain('-1,800 元')
    expect(w.text()).toContain('60,000.00 元')
    await click('研究边界')
    expect(w.text()).toContain(protocol)
  } finally { w.unmount() }
})

it('does not show a previous account when a new file is rejected',async()=>{
  vi.spyOn(leaders,'openLeaders').mockResolvedValueOnce(fixture()).mockRejectedValue(new Error('bad file'))
  const w=mount(LeadersStudy)
  try {
    const field=w.get('input[type=file]')
    Object.defineProperty(field.element,'files',{value:[new File(['x'],'sample.gz')]})
    await field.trigger('change')
    await flushPromises()
    expect(w.find('.ls-banner').exists()).toBe(true)
    await field.trigger('change')
    await flushPromises()
    expect(w.find('[role=alert]').exists()).toBe(true)
    expect(w.find('.ls-banner').exists()).toBe(false)
  } finally { w.unmount() }
})
