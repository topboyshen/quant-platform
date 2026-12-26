import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import TrendStudy from './TrendStudy.vue'
import * as trend from './trend'

afterEach(() => vi.restoreAllMocks())

function fixture(): trend.Report {
  const ranked=Array.from({length:8},(_,i)=>String(100000+i))
  const included=Object.fromEntries(ranked.map(c=>[c,'broad']))
  const signals=['2024-01-01','2024-01-02','2024-01-03','2024-01-04'].map((day,i)=>({
    day,raw:1,confirmed:i===0?null:1,change:i===1,benchmark:3,ma60:2,direction:true,
    ranked,universe:8,coverage:8,eligible:8,up:6,reasons:[],leader:'broad',
    previous:i?String(i).repeat(64):null,seal:String(i+1).repeat(64),
  }))
  const mark={nav:300000,cash:300000,receivable:0,level:1,drawdown:0,exposure:0,base:1,
    target:1,unfilled_value:0,unpriced:0,buys:0,sells:0}
  const account={net:0,end:300000,avg_exposure:0,drawdown:0,commission:0,slippage:0,
    cash:300000,available:300000,receivable:0,price_net:0,turnover:0,fills:0,minimum_hits:0,forced_exit:0,
    risk_trim:0,unfilled:0,vol:0,cagr:null,drop:0,peak:'initial',trough:'',recovered:null,underwater_calendar_days:0,
    tail_5pct:0,flat:2,shortfalls:0,max_single:0,max_class:0}
  const period={active:0,reference:0,spread:0,months:1,factor:1,initial_factor:1,break_even:0}
  const one=(tier:trend.Tier):trend.Report["cases"]["standard"]=>({
    stats:{M:account,T:account,K:account,L:account,B:account},
    comparisons:{K:period,L:period,M:period},
    economics:{...period,periods:0,dropped_tail:2,best:[],median_window:null,cases:[4,2,6].flatMap(block=>[0,100,200,300,500,1000,2000,100].map((monthly,i)=>{
      const upfront=i===7?600:0
      return {block,monthly,upfront,profit:-monthly-upfront,edge:-monthly-upfront,low:null,high:null,wins:0,without_top_two:null}
    }))},
    daily:signals.slice(2).map((s,i)=>{
      const next={...mark,decision:signals[i+1].day}
      return {day:s.day,M:next,T:tier==='late'?{...next,decision:i?signals[i].day:null}:next,
        K:{...next,level:0.5},L:next}
    }),
    episodes:[],closed:0,losing:0,receipt:'d'.repeat(64),
    attribution:{net:0,less_risk:0,timing:0,commission:0,slippage:0,rounding:0,residual:0,missing:0,rebounds:[]},
    withdrawals:{M:{full:0,preserved:0},T:{full:0,preserved:0},K:{full:0,preserved:0},L:{full:0,preserved:0}},windows:[],
    external:{covered_months:0,summary:{economic_edge:null}},
  })
  const cases={standard:one('standard'),double:one('double'),adverse:one('adverse'),late:one('late'),partial:one('partial')}
  return { format:'qp.trend.v1',protocol_sha256:trend.protocol,manifest:'e'.repeat(64),initial:300000,monthly_target:30000,
    from:signals[2].day,through:signals[3].day,sessions:2,simulation_only:true,promotion_allowed:false,
    forward_trials_added:0,actual_net:null,personal_loss_limit:null,quotes_verified:false,taxes_verified:false,
    receipt_verified:false,scope:{point_in_time:false,index_identity:'code_proxy',snapshot:'2024-01-04',included},
    signals,verdict:{status:'stop',independent_review:false},feasibility:{cases:[]},cases }
}

it('rejects false eligibility, replacement seals, timing leakage, broken accounting and optimistic labels',()=>{
  expect(trend.validate(fixture()).verdict.status).toBe('stop')
  const damage: ((r:trend.Report)=>void)[]=[
    r=>{ r.signals[1].ranked[0]='999999' },
    r=>{ r.signals[1].up=4 },
    r=>{ r.signals[1].confirmed=0 },
    r=>{ r.signals[2].previous='a'.repeat(64) },
    r=>{ r.cases.late.daily[0].T.decision='2024-01-02' },
    r=>{ r.cases.double.daily[0].T.cash-=1 },
    r=>{ r.cases.partial.attribution.net=1 },
    r=>{ r.cases.standard.economics.cases[1].profit=0 },
    r=>{ r.cases.standard.economics.cases[0].wins=1 },
    r=>{ r.verdict.status='insufficient' },
    r=>{ Object.assign(r,{promotion_allowed:true}) },
    r=>{ Object.assign(r.scope,{point_in_time:true}) },
  ]
  for(const mutate of damage){
    const altered=fixture()
    mutate(altered)
    expect(()=>trend.validate(altered)).toThrow()
  }
})

it('supports offline daily review, changing costs and clearing stale conclusions after an invalid upload',async()=>{
  const read=vi.spyOn(trend,'openTrend').mockResolvedValueOnce(fixture()).mockRejectedValueOnce(new Error('bad file'))
  const wrapper=mount(TrendStudy)
  try {
    const upload=wrapper.get('input[type=file]')
    Object.defineProperty(upload.element,'files',{value:[new File(['x'],'x.gz')]})
    await upload.trigger('change')
    await flushPromises()
    expect(wrapper.text()).toContain('本版择时未通过盈利验证')
    expect(wrapper.get('.signal').text()).toContain('2024-01-04')
    await wrapper.get('.signal button').trigger('click')
    expect(wrapper.get('.signal').text()).toContain('2024-01-03')
    await wrapper.findAll('nav button')[3].trigger('click')
    await wrapper.get('[aria-label="增量开支"]').setValue('7')
    expect(wrapper.text()).toContain('-700')
    await upload.trigger('change')
    await flushPromises()
    expect(read).toHaveBeenCalledTimes(2)
    expect(wrapper.find('.decision').exists()).toBe(false)
    expect(wrapper.find('[role=alert]').exists()).toBe(true)
  } finally { wrapper.unmount() }
})
