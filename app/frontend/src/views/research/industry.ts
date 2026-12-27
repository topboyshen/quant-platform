import { archive } from './researchArchive'

export const protocol = 'cb33db3d2603df42767609b32a6b56bebc9366e403f43a15400e23085d93f020'
export const books = ['D', 'P', 'R', 'E', 'V'] as const
export const tiers = ['standard', 'double', 'adverse', 'late', 'partial'] as const
export type Book = typeof books[number]
export type Tier = typeof tiers[number]
export type Band = 'recent' | 'early'
export const titles = { standard: '标准费用', double: '双倍费用', adverse: 'D 多 5 基点', late: 'D 晚一天', partial: 'D 约半量成交' }
export const labels = { D: '行业扩散确认', P: '价格确认', R: '涨幅前三', E: '共同池等权', V: '活跃度优先' }
export const statuses = { stop: '停止本版盈利候选', pause: '触发风险暂停', insufficient: '证据不足' }
export const mapping: Record<string,string> = { '515220':'06', '512400':'09+32', '512690':'15', '159870':'26',
  '512010':'27', '159611':'44', '512800':'66', '512000':'67', '512200':'70' }
export const fields = ['group','reason','members','n','advances','declines','unchanged','breadth','prior_breadth',
  'ew20','weighted20','share','prior_share','streak','diffusion','narrow','active','weight','expected_weight','above','above_before']
const names: Record<string,string> = {
  '01':'农业','02':'林业','03':'畜牧','04':'渔业','05':'农林牧渔服务','06':'煤炭开采','07':'油气开采','08':'黑色矿采选',
  '09':'有色矿采选','09+32':'有色合并','10':'非金属矿采选','11':'开采辅助','13':'农副食品','14':'食品制造',
  '15':'酒饮茶','17':'纺织','18':'服装服饰','19':'皮革制鞋','20':'木材加工','21':'家具制造','22':'造纸',
  '23':'印刷复制','24':'文体用品','25':'石油加工','26':'化工原料','27':'医药制造','28':'化学纤维','29':'橡胶塑料',
  '30':'非金属制品','31':'黑色冶炼','32':'有色冶炼','33':'金属制品','34':'通用设备','35':'专用设备','36':'汽车',
  '37':'轨交船舶航空','38':'电气机械','39':'电子通信设备','40':'仪器仪表','41':'其他制造','42':'资源回收',
  '43':'设备修理','44':'电力热力','45':'燃气供应','46':'水供应','47':'房屋建筑','48':'土木工程','49':'建筑安装',
  '50':'建筑装饰','51':'批发','52':'零售','53':'铁路运输','54':'道路运输','55':'水上运输','56':'航空运输',
  '58':'多式联运代理','59':'装卸仓储','60':'邮政','61':'住宿','62':'餐饮','63':'电信广电','64':'互联网',
  '65':'软件信息','66':'货币金融','67':'资本市场','68':'保险','69':'其他金融','70':'房地产','71':'租赁',
  '72':'商务服务','73':'研究试验','74':'专业技术','75':'科技推广','76':'水利管理','77':'生态环保','78':'公共设施',
  '79':'土地管理','80':'居民服务','81':'维修','82':'其他服务','83':'教育','84':'卫生','85':'社会工作',
  '86':'新闻出版','87':'广播影视','88':'文化艺术','89':'体育','90':'娱乐','91':'综合',
}
// The legacy regulator and the association use different codes in parts of the classification.
const legacy: Record<string,string> = {'58':'装卸与代理','59':'仓储','79':'居民服务','80':'维修','81':'其他服务',
  '82':'教育','83':'卫生','84':'社会工作','85':'新闻出版','86':'广播影视','87':'文化艺术','88':'体育','89':'娱乐','90':'综合'}
export function industryName(group: string, day: string) {
  return (day < '2024-02-09' && legacy[group]) || names[group] || group
}
type Num = number | null
type Flag = boolean | null
export type Sector = [string,string|null,number,number,number,number,number,Num,Num,Num,Num,Num,Num,number,Flag,Flag,Flag,number,number,number,number]
export interface Frame {
  day: string; published: string|null; snapshot: string|null; total: number; classified: number; valid: number
  matched: number; weight: number; reason: string|null; industry: Sector[]
  etf: Record<string,{status:string; leader:Flag; price:Flag; common:boolean; transition:string; streak:number; ret60:Num; joint_days:Num; price_days:Num}>
}
export type Daily = [string,number,number,number,number,number,number,number,number,number,number]
interface Stats {
  net:number; end:number; commission:number; slippage:number; rounding:number; avg_exposure:number; max_exposure:number
  max_group:number; average_positions:number; drawdown:number; peak:string; trough:string; drop:number
  fills:number; unfilled_orders:number; residual_days:number; cash:number; receivable:number; turnover:number
}
interface Cost {
  monthly:number; upfront:number; nominal:number; block:number; future:number; profit:number; edge:number
  low:Num; high:Num; wins:number
}
export interface Cycle {
  day:string; signal:string; end:string|null; common:number; baskets:Partial<Record<Book,string[]>>; reselect:boolean
  added:string[]; displaced:string[]; leaders:string[]; fills:string[]; choice:Num
}
interface Outcome {
  day:string; code:string; leader:Flag; price:Flag; active:Flag; common:boolean; D:boolean; P:boolean; ret:Num
  added:boolean; displaced:boolean; stock_ew:Num; stock_cap:Num; stock_count:number; stock_matched:number
}
interface Case {
  stats:Record<Book,Stats>; daily:Daily[]; receipt:string
  economics:{spread:number; months:number; periods:number; dropped_tail:number; factor:number; initial_factor:number; cases:Cost[]}
  rolling:{start:string; through:string; spread:number; D_gap:number; D_net:number; D_dd:number}[]
  components:{code:string; D:number; P:number; delta:number}[]
  withdrawals:Record<Book,{all_paid:number;preserved:number;median_gap:number;continuous_gap:number}>
  blocks:{day:string; through:string; edge:number; cumulative:number; actual_days_different:number; days:number}[]
}
interface Verdict { status:keyof typeof statuses; pause:Tier[]; stop:boolean; promotion_allowed:false }
export interface Period {
  from:string; through:string; sessions:number; selected:number; empty:number; fills:number; changed:number
  cases:Record<Tier,Case>; verdict:Verdict; cycles:Cycle[]; outcomes:Outcome[]
  contrasts:{test:string; metric:string; n:number; left_mean:Num; right_mean:Num; delta:Num; wins:number}[]
}
export interface Report {
  format:string; protocol:string; signal_root:string; initial:number; withdrawal:number; historical:true; books:Book[]
  promotion_allowed:false; actual_expenses:false; forward_samples:0; verdict:Verdict; seed:number; block:number; draws:number
  source:{point_in_time:false; snapshot:string; etf_digest:string; stock_digest:string; stock_revision:string
    names:Record<string,string>; publications:string[]; snapshots:string[]; weight_proxy:string}
  market:{fields:string[]; history:Frame[]; status:Record<string,number>; mapping:Record<string,{label:string; group:string}>}
  bands:Record<Band,Period>
}
export function yuan(v?:Num, places=0) {
  return v==null ? '—' : v.toLocaleString('zh-CN',{maximumFractionDigits:places,minimumFractionDigits:places})
}
export function signed(v?:Num) { return (v!=null && v>=0.5?'+':'')+yuan(v) }
export function pct(v?:Num, places=2) { return v==null?'—':(v*100).toFixed(places)+'%' }
const near=(x:number,y:number)=>Number.isFinite(x) && Math.abs(x-y)<0.003
const ratio=(n:number)=>Number.isFinite(n) && n>=0 && n<=1.000001
const count=(n:number)=>Number.isInteger(n) && n>=0
const sha=(s:string)=>/^[0-9a-f]{64}$/.test(s)
const date=(s:string)=>/^\d{4}-\d{2}-\d{2}$/.test(s) && new Date(s).toISOString().slice(0,10)===s
const same=(x:unknown,y:unknown)=>JSON.stringify(x)===JSON.stringify(y)
function check(ok:boolean) {
  if (!ok) throw new Error('数据与研究协议或账目不符。')
}

function validateFrame(f:Frame, last:string, cutoff:string) {
  check(date(f.day) && f.day>last && count(f.valid) && f.valid<=f.classified && f.classified<=f.total)
  if (f.published) check(date(f.published) && f.published<f.day && Date.parse(f.day)-Date.parse(f.published)<=366*86400000)
  if (f.snapshot) check(date(f.snapshot) && f.snapshot<f.day && Date.parse(f.day)-Date.parse(f.snapshot)<=75*86400000)
  if (!f.reason) check(Boolean(f.snapshot && f.published) && f.total>=2500 && f.weight>=85 && f.weight<=102 && f.matched>=.85*f.weight)
  const groups=new Set<string>()
  for (const row of f.industry) {
    const [group,reason,total,n,up,down,flat,before,old,ew,cap,share,prior,run,broad,narrow,active,w,expected,above,then]=row
    check(row.length===fields.length && /^(\d{2}|09\+32)$/.test(group) && !groups.has(group))
    groups.add(group)
    check([total,n,up,down,flat,above,then,run].every(count) && n<=total && up+down+flat===n && above<=n && then<=n)
    if (reason) {
      check([before,old,ew,cap,share,prior,broad,narrow,active].every(x=>x===null) && run===0)
      continue
    }
    check(!f.reason && n>=8 && 10*n>=7*total && w>0 && w>=expected*.7 && w<=expected+1e-8)
    if (before==null || old==null || ew==null || cap==null || share==null || prior==null) throw new Error('缺少行业指标')
    check([share,prior,before,old].every(ratio) && Number.isFinite(ew) && Number.isFinite(cap))
    check(Math.abs(above/n-before)<1e-9 && Math.abs(then/n-old)<1e-9)
    check(broad===(above*2>n && above>then && ew>0 && ew>=cap) && broad===(run>0))
    check(narrow===(cap>0 && cap>ew && above*2<=n) && active===(share>prior))
  }
  check(Object.values(mapping).every(g=>groups.has(g)))
  check(Object.keys(f.etf).length===(f.day<=cutoff?9:0))
  for (const [c,q] of Object.entries(f.etf)) {
    check(Boolean(mapping[c]) && q.common===(q.status==='eligible' && q.leader!==null))
    check(count(q.streak) && (q.streak>0)===(q.leader===true) && (q.price===null)===(q.leader===null))
    if (q.common) check(Number.isFinite(q.ret60))
    if (q.leader) check(q.price===true && (q.joint_days??0)>=3 && f.industry.find(row=>row[0]===mapping[c])?.[14]===true)
  }
}
function validateCycles(p:Period) {
  check(p.cycles.length===Math.ceil(p.sessions/20) && p.outcomes.length===p.cycles.length*9)
  const dates=p.cases.standard.daily
  for (const [i,cy] of p.cycles.entries()) {
    check(cy.day===dates[20*i][0] && cy.signal<cy.day && (!i || cy.signal===dates[20*i-1][0]))
    check(cy.end===(dates[20*i+20]?.[0]??null) && cy.reselect===(cy.common>=5))
    const outcomes=p.outcomes.filter(r=>r.day===cy.day)
    check(outcomes.length===9 && new Set(outcomes.map(x=>x.code)).size===9 && outcomes.filter(x=>x.common).length===cy.common)
    const pool=outcomes.filter(o=>o.common).map(o=>o.code)
    for (const k of books) {
      const leg=cy.baskets[k]??[]
      check(new Set(leg).size===leg.length && leg.length===(cy.reselect?(k==='E'?cy.common:3):0) && leg.every(c=>pool.includes(c)))
    }
    const d=cy.baskets.D??[], b=cy.baskets.P??[]
    check(same(cy.added,d.filter(c=>!b.includes(c))) && same(cy.displaced,b.filter(c=>!d.includes(c))))
    check(same(cy.fills,d.filter(c=>!cy.leaders.includes(c))))
    for (const o of outcomes) {
      check(Boolean(mapping[o.code]) && o.D===d.includes(o.code) && o.P===b.includes(o.code) &&
        o.added===cy.added.includes(o.code) && o.displaced===cy.displaced.includes(o.code) &&
        cy.leaders.includes(o.code)===(o.leader===true && o.common) && o.stock_count>=o.stock_matched)
      check([o.ret,o.stock_cap,o.stock_ew].every(x=>x===null || (cy.end!=null && Number.isFinite(x))))
    }
  }
  const selected=p.cycles.filter(x=>x.reselect)
  check(p.selected===selected.length && p.changed===selected.filter(x=>x.added.length).length &&
    p.empty===selected.filter(x=>!x.leaders.length).length && p.fills===selected.reduce((n,x)=>n+x.fills.length,0))
}
export function validatePeriod(p:Period,dates:string[]) {
  check(p.from===dates[0] && p.through===dates[dates.length-1] && dates.length>0 && p.sessions===dates.length)
  validateCycles(p)
  for (const tier of tiers) {
    const z=p.cases[tier], e=z.economics, a=z.stats.D, b=z.stats.P
    check(sha(z.receipt) && z.daily.length===dates.length && z.blocks.length===p.cycles.length)
    check(e.cases.length===24 && e.periods===Math.floor(p.sessions/20) && e.dropped_tail===p.sessions%20)
    check(e.factor>0 && near(e.initial_factor,b.end/300000) && near(e.spread,a.net-b.net))
    const high=books.map(()=>300000), dd=books.map(()=>0)
    for (const [i,mark] of z.daily.entries()) {
      const [, ...values]=mark
      check(mark[0]===dates[i] && values.length===10)
      for (let j=0;j<books.length;j++) {
        check(Number.isFinite(values[j]) && values[j]>0 && ratio(values[j+5]))
        high[j]=Math.max(high[j],values[j])
        dd[j]=Math.max(dd[j],1-values[j]/high[j])
      }
    }
    const last=z.daily[dates.length-1].slice(1) as number[]
    for (const [i,k] of books.entries()) {
      const s=z.stats[k], w=z.withdrawals[k]
      check(near(s.end,last[i]) && near(s.end,300000+s.net) && Math.abs(s.drawdown-dd[i])<1e-7 && ratio(s.avg_exposure))
      check([s.fills,s.unfilled_orders,s.residual_days,w.all_paid,w.preserved].every(count) && w.preserved<=w.all_paid &&
        w.all_paid<=z.rolling.length && s.commission>=0 && s.slippage>=0 && w.median_gap>=0)
    }
    check(z.rolling.length===e.months-11 && z.rolling.length>0)
    const terms = new Set<string>()
    for (const [i,row] of e.cases.entries()) {
      check(row.block===[4,2,6][Math.floor(i/8)] && row.monthly===[0,100,200,300,500,1000,2000,100][i%8] && row.upfront===(i%8===7?600:0))
      terms.add([row.monthly,row.upfront,row.block].join('/'))
      check(near(row.nominal,e.months*row.monthly+row.upfront) && near(row.future,e.factor*row.monthly+e.initial_factor*row.upfront))
      check(near(row.profit,a.net-row.nominal) && near(row.edge,e.spread-row.future) && count(row.wins) && row.wins<=z.rolling.length)
      check(row.low!=null && row.high!=null && Number.isFinite(row.low) && Number.isFinite(row.high) && row.low<=row.high)
    }
    check(terms.size===24)
    check(z.components.length===9 && near(z.components.reduce((sum,v)=>sum+v.delta,0)
      -a.commission+b.commission-a.slippage+b.slippage+a.rounding-b.rounding,e.spread))
    let total=0
    for (const [i,v] of z.blocks.entries()) {
      total+=v.edge
      check(v.day===p.cycles[i].day && near(v.cumulative,total) && v.days===Math.min(20,dates.length-i*20))
      check(count(v.actual_days_different) && v.actual_days_different<=v.days)
    }
    check(near(total,e.spread))
  }
  const stop=p.cases.standard.economics.spread<=0
  const risk=tiers.filter(k=>{
    const s=p.cases[k].stats
    return s.D.drawdown>.15 || s.D.drawdown>s.P.drawdown
  })
  check(p.verdict.promotion_allowed===false && p.verdict.stop===stop && same(p.verdict.pause,risk) &&
    p.verdict.status===(stop?'stop':risk.length?'pause':'insufficient'))
}
export function validate(r:Report) {
  check(r.format==='qp.industry.v1' && r.protocol===protocol && r.forward_samples===0 && r.actual_expenses===false &&
    r.historical===true && r.promotion_allowed===false && r.initial===300000 && r.withdrawal===30000 &&
    r.draws===10000 && r.seed===20261210 && r.block===4 && same(r.books,books))
  check(r.source.point_in_time===false && sha(r.source.stock_digest) && sha(r.source.etf_digest) && sha(r.signal_root) && r.source.weight_proxy==='000985.SH')
  check(same(r.market.fields,fields) && Object.keys(r.market.mapping).length===9 &&
    Object.entries(mapping).every(([code,g])=>r.market.mapping[code].group===g))
  const days=r.market.history.map(f=>f.day)
  check(days[0]==='2020-01-02' && days[days.length-1]==='2026-12-25')
  check(r.bands.recent.from==='2024-03-01' && r.bands.recent.through==='2026-11-13' &&
        r.bands.early.from==='2020-01-02' && r.bands.early.through==='2022-10-31')
  for (const [i,f] of r.market.history.entries()) validateFrame(f,days[i-1]??'',r.bands.recent.through)
  for (const p of [r.bands.recent,r.bands.early]) validatePeriod(p,days.filter(d=>d>=p.from && d<=p.through))
  check(same(r.verdict,r.bands.recent.verdict))
}
export async function openIndustry(file:File):Promise<Report> {
  const result=await archive(file,'industry')
  validate(result)
  return result
}
