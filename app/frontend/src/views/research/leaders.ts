import { mapping, tiers, type Band, type Tier } from './industry'
import { archive } from './researchArchive'

export const protocol = '60df8c36e5a1bed64200347f24ac2aba0f522128d0a6e1aac61e9f5a8473293f'
export const books = ['A','M','L','R','F'] as const
export const labels = { A:'先行前三', M:'配对同行', L:'近五日前三', R:'整段前三', F:'行业 ETF' }
export const titles = { standard:'标准费用', double:'双方佣金与滑点翻倍', adverse:'A 每边多 10 基点', late:'A 晚一天买入', partial:'A 约半量买入' }
export const reasons = { admitted:'分配', overlap:'行业重叠', capacity:'名额已满', thin_market:'共同候选不足', thin_group:'合格股票不足' }
export const spans = [5,10,20] as const
export type Book = typeof books[number]
export type Horizon = typeof spans[number]
type Num = number|null
type Decision = keyof typeof reasons
export interface Event {
  event:string; etf:string; signal:string; entry:string; common:number; members:number; eligible:number
  group:string; admission:Decision; picks:Partial<Record<Book,string[]>>; names:Record<string,string>; seal:string
}
interface Outcome {
  event:string; signal:string; entry:string; end:string|null; group:string; horizon:Horizon; admission:Decision
  eligible:number; ready:boolean; retained:Num; matched?:number; winners?:string[]; hits?:Num; captured?:Num
  A?:Num; M?:Num; edge?:Num; ew?:Num; vs_ew?:Num; expected_hits?:Num; expected_share?:Num; excluding_top3?:Num; top1?:Num; top3?:Num; top10pct?:Num; effective?:Num
}
interface Contrast {
  scope:'admitted'|'all'; horizon:Horizon; candidates:number; matured:number; pairs:number; wins:number; stocks:number
  matched:number; dates:number; per_day:Num; edge:Num; vs_ew:Num; complete_edge:Num; complete_pairs:number
  top1:Num; top3:Num; top10pct:Num; positive_groups:number; captured:Num; expected_share:Num
  effective:Num; available_hits:number; hits:Num; expected_hits:Num; retained:Num; ew:Num; excluding_top3:Num
}
interface Wallet { cash:number; invested:number; nav:number; receivable:number; drawdown:number; seal:string }
export interface Day extends Wallet {
  day:string; opening:number; previous:string|null; exposure:number; paid:number; positions:Record<string,[number,number]>
}
interface Stats extends Wallet {
  profit:number; peak:string; trough:string; drop:number; costs:number; gross_cash:number; tax:number; mean_exposure:number
  buys:number; sells:number; blocked:number; retries:number; commission:number; slippage:number; stamp:number; transfer:number
  days:number; open_lots:number; paid:number; gap:number; issues:Record<string,number>
}
interface Cost { block:number; upfront:number; monthly:number; edge:number; profit:number; nominal:number; future:number; low:number; high:number; wins:number }
export interface Contribution { dimension:'event'|'code'|'group'; key:string; A:number; M:number; edge:number }
interface Impact { keys:string[]; total:number; remaining:number; removed:number; positive:number; positive_share:Num }
export interface Case {
  stats:Record<Book,Stats>; daily:Record<Book,Day[]>; attribution:Contribution[]; impact:Record<string,Impact>
  economics:{active:number; reference:number; spread:number; factor:number; initial_factor:number; break_even:number; months:number}
  months:{month:string; through:string; complete:boolean; active_end:number; reference_end:number}[]
  costs:Cost[]; rolling:{count:number; wins:number; median:number}
  windows:{start:string; through:string; spread:number; A_profit:number; M_profit:number; A_gap:number; A_paid:number; A_nav:number; factor:number; initial_factor:number}[]
  payouts:Record<Book,{full:number; preserve:number; median_gap:number}>
}
interface Verdict {
  status:'stop'|'insufficient'; promotion_allowed:false; pause:Tier[]; stop:boolean; lower_positive:boolean
  not_ahead:Book[]; concentrated:string[]
}
export interface Period {
  from:string; through:string; sessions:number; signal_root:string; admitted:number; onsets:number
  events:Event[]; admission:Partial<Record<Decision,number>>; outcomes:Outcome[]; contrasts:Contrast[]
  random:{paths:number; below:number; equal:number; at_least:number; median:number; low:number; high:number; target:number}
  verdict:Verdict; cases:Record<Tier,Case>
}
export interface Report {
  format:string; protocol:string; historical:true; promotion_allowed:false; actual_expenses:false; forward_samples:0
  initial:number; withdrawal:number; block:number; draws:number; seed:number; books:Book[]
  bands:Record<Band,Period>; groups:Record<string,[string,string]>; verdict:Verdict
  source:{point_in_time:false; weight_proxy:string; stock_digest:string; etf_digest:string; execution_digest:string; industry_root:string; companies:number}
}

const same = (a:unknown,b:unknown) => JSON.stringify(a)===JSON.stringify(b)
const hash = (s:string) => /^[0-9a-f]{64}$/.test(s)
const date = (s:string) => /^\d{4}-\d\d-\d\d$/.test(s) && new Date(s).toISOString().slice(0,10)===s
const count = (n:number) => Number.isSafeInteger(n) && n>=0
const near = (a:number,b:number) => Number.isFinite(a) && Number.isFinite(b) && Math.abs(a-b)<1e-6
const unit = (x:Num) => x===null || (Number.isFinite(x) && x>=0 && x<=1+1e-10)
const sum = (xs:number[]) => xs.reduce((n,x)=>n+x,0)
function check(ok:boolean) {
  if (!ok) throw new Error('研究协议或文件中的账目不一致。')
}
function validateEvents(p:Period) {
  const ids = new Set(p.events.map(e=>e.event))
  check(ids.size===p.onsets && p.events.length===p.onsets && p.outcomes.length===p.onsets*3 && p.contrasts.length===6)
  for (const key of Object.keys(reasons) as Decision[]) {
    check(p.events.filter(e=>e.admission===key).length===(p.admission[key]??0))
  }
  check(p.admitted===(p.admission.admitted??0))
  const outcomes = new Map(p.outcomes.map(o=>[o.event+'/'+o.horizon,o]))
  for (const e of p.events) {
    check(hash(e.seal) && e.event===e.signal+'/'+e.etf && mapping[e.etf]===e.group && Object.keys(reasons).includes(e.admission) &&
      date(e.signal) && date(e.entry) && e.signal<e.entry && e.entry>=p.from && e.entry<=p.through &&
      count(e.members) && count(e.eligible) && e.eligible<=e.members && count(e.common) && e.common<=9)
    const ready = e.eligible>=8
    if (ready) {
      check(same(e.picks.F,[e.etf]))
      for (const k of books) {
        const codes = e.picks[k]!
        if (k!=='F') check(codes.length===3 && new Set(codes).size===3 &&
          codes.every(c=>/^(00|60)\d{4}$/.test(c) && typeof e.names[c]==='string' && !!e.names[c]))
      }
      check(!e.picks.A!.some(c=>e.picks.M!.includes(c)))
    } else check(!Object.keys(e.picks).length)
    if (e.admission==='admitted') check(ready && e.common>=5)
    for (const h of spans) {
      const o = outcomes.get(e.event+'/'+h)!
      check(o.admission===e.admission && o.ready===ready && o.entry===e.entry && o.signal===e.signal &&
        o.eligible===e.eligible && o.group===e.group && o.retained===(ready?e.picks.A!.filter(c=>e.picks.L!.includes(c)).length:null))
      if (o.end===null) { check(o.edge===undefined && o.winners===undefined); continue }
      check(date(o.end) && o.end>o.entry && o.end<=p.through && count(o.matched!) && o.matched!<=e.eligible &&
        o.winners!.length===Math.min(3,o.matched!) && new Set(o.winners).size===o.winners!.length &&
        o.winners!.every(c=>/^(00|60)\d{4}$/.test(c)) && unit(o.top3!) && unit(o.top10pct!) &&
        (o.A===null ? o.hits===null : o.hits===o.winners!.filter(c=>e.picks.A?.includes(c)).length))
      check(o.A===null || o.M===null ? o.edge===null : near(o.edge!,o.A!-o.M!))
    }
  }
  for (const scope of ['all','admitted']) for (const h of spans) {
    const c = p.contrasts.find(v=>v.scope===scope && v.horizon===h)!
    const candidates = p.outcomes.filter(o=>o.ready && o.horizon===h && (scope==='all' || o.admission===scope))
    const valid = candidates.filter(o=>o.end)
    const pairs = valid.filter(o=>o.edge!=null)
    check(c.candidates===candidates.length && c.matured===valid.length && c.pairs===pairs.length &&
      c.wins===pairs.filter(o=>o.edge!>0).length && c.stocks===sum(valid.map(o=>o.eligible)) &&
      c.matched===sum(valid.map(o=>o.matched!)) && c.dates===new Set(pairs.map(o=>o.signal)).size &&
      (pairs.length?near(c.edge!,sum(pairs.map(o=>o.edge!))/pairs.length):c.edge===null))
    check([c.top1,c.top3,c.top10pct,c.captured,c.expected_share].every(unit))
    check(c.available_hits===valid.filter(o=>o.hits!=null).length)
    for (const k of ['hits','retained','captured','ew','expected_share','expected_hits','excluding_top3','vs_ew'] as const) {
      const values = valid.flatMap(o=>o[k]==null?[]:[o[k]!])
      check(values.length?near(c[k]!,sum(values)/values.length):c[k]===null)
    }
    for (const k of ['top1','top3','top10pct','effective'] as const) {
      const v = valid.flatMap(o=>o[k]==null?[]:[o[k]!]).sort((a,b)=>a-b)
      const n = v.length
      check(n?near(c[k]!, (v[Math.floor(n/2)]+v[Math.floor((n-1)/2)])/2):c[k]===null)
    }
  }
}

function wallet(v:Wallet) {
  check(hash(v.seal) && v.nav>0 && near(v.nav,v.cash+v.invested+v.receivable) &&
    v.cash>=0 && v.invested>=0 && Number.isFinite(v.drawdown) && unit(v.drawdown))
}
export function validateAccount(p:Pick<Period,'sessions'|'from'|'through'>, v:Stats, daily?:Day[]) {
  wallet(v)
  check(v.days===p.sessions && near(v.nav-300000,v.profit) && near(v.receivable,v.gross_cash-v.tax) &&
    near(v.costs,v.commission+v.slippage+v.stamp+v.transfer) && v.paid===0 && v.gap===0 &&
    [v.buys,v.sells,v.open_lots,v.blocked,v.retries].every(count) && v.buys-v.sells===v.open_lots)
  if (!daily) return
  check(daily.length===p.sessions && daily[0].day===p.from && daily[daily.length-1].day===p.through)
  let peak=300000, drawdown=0
  for (const [i,d] of daily.entries()) {
    wallet(d)
    peak=Math.max(peak,d.nav)
    check(date(d.day) && d.day>(daily[i-1]?.day??'') &&
      d.previous===(daily[i-1]?.seal??null) && near(d.opening,daily[i-1]?.nav??300000) && d.paid===0 &&
      near(d.drawdown,1-d.nav/peak) && near(d.exposure,d.invested/d.nav) &&
      near(d.invested,sum(Object.values(d.positions).map(([n,price])=>Math.round(n*price*100)/100))))
    drawdown=Math.max(drawdown,d.drawdown)
  }
  const last = daily[daily.length-1]
  check(last.seal===v.seal && last.nav===v.nav && near(drawdown,v.drawdown))
}
function validateCase(p:Period,k:Tier) {
  const z = p.cases[k], e = z.economics, { A,M } = z.stats
  for (const b of books) {
    if (k==='standard') check(Array.isArray(z.daily[b]) && z.daily[b].every((d,i)=>d.day===z.daily.A[i].day))
    validateAccount(p,z.stats[b],k==='standard'?z.daily[b]:undefined)
  }
  const complete = z.months.filter(m=>m.complete)
  check(e.months===complete.length && e.months>=12 && z.windows.length===e.months-11 &&
    near(e.active,A.profit) && near(e.reference,M.profit) && near(e.spread,A.nav-M.nav) &&
    near(e.initial_factor,M.nav/300000) && near(e.factor,sum(complete.map(m=>M.nav/m.reference_end))) &&
    near(e.break_even,e.spread/e.factor))
  check(z.rolling.count===z.windows.length && z.rolling.wins===z.windows.filter(w=>w.spread>0).length)
  for (const [i,w] of z.windows.entries()) {
    check(w.start===complete[i].month && w.through===complete[i+11].through && near(w.spread,w.A_profit-w.M_profit) &&
      w.A_paid>=0 && w.A_gap>=0 && near(w.A_paid+w.A_gap,360000))
  }
  const gaps = z.windows.map(w=>w.A_gap).sort((a,b)=>a-b)
  check(z.payouts.A.full===gaps.filter(g=>g===0).length &&
    z.payouts.A.preserve===z.windows.filter(w=>w.A_gap===0 && w.A_nav>=300000).length &&
    near(z.payouts.A.median_gap,(gaps[Math.floor(gaps.length/2)]+gaps[Math.floor((gaps.length-1)/2)])/2))
  check(z.costs.length===24)
  for (const [i,c] of z.costs.entries()) {
    check(c.block===[4,2,6][Math.floor(i/8)] && c.upfront===(i%8===7?600:0) && c.monthly===[0,100,200,300,500,1000,2000,100][i%8] &&
      near(c.future,c.monthly*e.factor+c.upfront*e.initial_factor) && near(c.edge,e.spread-c.future) &&
      near(c.nominal,c.monthly*e.months+c.upfront) && near(c.profit,A.profit-c.nominal) &&
      Number.isFinite(c.low) && Number.isFinite(c.high) && c.low<=c.high &&
      c.wins===z.windows.filter(w=>w.spread>w.factor*c.monthly+w.initial_factor*c.upfront).length)
  }
  for (const dim of ['event','code','group'] as const) {
    const lines = z.attribution.filter(x=>x.dimension===dim)
    check(lines.every(x=>near(x.edge,x.A-x.M)) && new Set(lines.map(x=>x.key)).size===lines.length &&
      near(sum(lines.map(x=>x.A)),A.profit) && near(sum(lines.map(x=>x.M)),M.profit))
    for (const metric of ['profit','edge'] as const) {
      const v = z.impact[dim+'_'+metric], field = metric==='profit'?'A':'edge'
      const sorted = lines.sort((a,b)=>b[field]-a[field] || (a.key<b.key?-1:1))
      const top = sorted.slice(0,dim==='event'?2:1)
      check(same(v.keys,top.map(x=>x.key)) && near(v.total,field==='A'?A.profit:e.spread) &&
        near(v.removed,sum(top.map(x=>x[field]))) && near(v.remaining,v.total-v.removed) &&
        near(v.positive,sum(lines.map(x=>Math.max(x[field],0)))) &&
        (v.positive?near(v.positive_share!,sum(top.map(x=>Math.max(x[field],0)))/v.positive):v.positive_share===null))
    }
  }
}
export function validate(r:Report) {
  check(r.format==='qp.leaders.v1' && r.protocol===protocol && r.historical===true && r.forward_samples===0 &&
    r.promotion_allowed===false && r.actual_expenses===false && r.initial===300000 && r.withdrawal===30000 &&
    r.block===4 && r.draws===10000 && r.seed===20261210 && same(r.books,books))
  const src=r.source
  check(src.point_in_time===false && src.weight_proxy==='000985.SH' && count(src.companies) &&
    [src.stock_digest,src.etf_digest,src.execution_digest,src.industry_root].every(hash) &&
    Object.keys(r.groups).length===9 && Object.entries(mapping).every(([c,g])=>r.groups[g][0]===c && !!r.groups[g][1]))
  check(r.bands.recent.from==='2024-03-01' && r.bands.recent.through==='2026-11-13' &&
    r.bands.early.from==='2020-01-02' && r.bands.early.through==='2022-10-31')
  for (const p of [r.bands.recent,r.bands.early]) {
    check(hash(p.signal_root) && count(p.sessions) && p.sessions>0)
    validateEvents(p)
    for (const k of tiers) validateCase(p,k)
    const base=p.cases.standard, v=p.verdict, q=p.random
    check(q.paths===999 && count(q.at_least) && count(q.below) && count(q.equal) && q.equal<=q.at_least &&
      q.at_least+q.below===q.paths && q.target===base.stats.A.profit && q.low<=q.median && q.median<=q.high)
    const stop=base.economics.spread<=0 || base.stats.A.profit<0
    const pause=tiers.filter(k=>{
      const { A,M }=p.cases[k].stats
      return A.drawdown>.15 || A.drawdown>M.drawdown
    })
    const notAhead=books.slice(1).filter(k=>base.stats.A.profit<=base.stats[k].profit)
    const drivers=Object.keys(base.impact).filter(k=>base.impact[k].total>0 && base.impact[k].remaining<=0)
    check(same([...v.concentrated].sort(),drivers.sort()))
    check(v.promotion_allowed===false && v.stop===stop && same(v.pause,pause) && same(v.not_ahead,notAhead) &&
      v.status===(stop?'stop':'insufficient') && v.lower_positive===(base.costs[0].low>0))
  }
  check(same(r.verdict,r.bands.recent.verdict))
}
export async function openLeaders(file:File):Promise<Report> {
  const result = await archive(file,'leaders')
  validate(result)
  return result
}
export const money = (v:number,digits=0) => v.toLocaleString('zh-CN',{minimumFractionDigits:digits,maximumFractionDigits:digits})
export const signed = (v:number,digits=0) => (v>0?'+':'')+money(v,digits)
export const pct = (v?:Num) => v==null?'—':(v*100).toFixed(2)+'%'
export const pp = (v?:Num) => v==null?'—':(v>0?'+':'')+(v*100).toFixed(2)+' 个百分点'
