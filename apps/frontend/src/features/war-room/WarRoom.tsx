import { useState } from 'react';
import { api } from '../../core/apiClient';
import type { MatchDetailSections, LeagueAnalysis } from '../../core/types';
import useManualEvidence from '../../pages/useManualEvidence';
import { predictionBatch, PredictionComparison } from '../../pages/MatchContext';
import { summarizeForm } from '../../pages/MatchForm';
import { checkedRoster, lineupEvidence } from '../tactics/RosterEvidencePanel';
import { highlights } from '../command-center/FixtureReport';
import { formatMatchTime } from '../../shared/utils';
import Pitch, { Portrait, status } from './Pitch';
import ReportBody from './ReportBody';
import type { Board, Game, Pair, Sheet, Side } from './types';
import './WarRoom.css';

type League = Extract<LeagueAnalysis,{verified:true}>['home'];
const sides:Side[]=['home','away'];
const keyOf=(m:Game)=>m.official?'o'+m.official:'f'+m.fixture;
type Roster=MatchDetailSections['roster'];

function fallback(data:Roster|null,side:Side):Sheet|undefined {
  const l=data?.lineups[side];
  if (!l || !data || !l.team_id || l.team_id!==data.teams[side].id || l.match_id!==data.match.id) return;
  const people=l.players.map(p=>({source_key:'player:'+p.player_id,name:p.name_cn||p.name_en||'姓名未知',
    position:p.position||p.primary_position||undefined,starting:p.is_starting,bench:p.is_substitute}));
  return {source:l.source||'来源未知', at:l.snapshot_time||undefined,formation:l.formation||undefined,
    kind:lineupEvidence(l,data.match.id,data.teams[side])?'confirmed':
      l.lineup_type==='historical'||l.lineup_type==='predicted'?l.lineup_type:'unknown',
    starters:people.filter(p=>p.starting),bench:people.filter(p=>p.bench)};
}

function Team({side,m,board,league,sheet,post,roster,stats}:{
  side:Side;m:Game;board?:Board;league?:League;sheet?:Sheet;post:boolean;roster:Roster|null;
  stats?:NonNullable<ReturnType<typeof summarizeForm>>['home'];
}) {
  const sample=board?.form?.samples[side]??[];
  const recent=stats?.rows.length?stats.rows.map(r=>[r.goals_for!,r.goals_against!]):sample.map(r=>r.slice(1));
  const sum=(k:number)=>recent.reduce((n,x)=>n+x[k],0);
  const rank=league?.standing, venue=league?.venue;
  const issues=board?.injuries[side]||[];
  const local=roster?.injuries.filter(x=>x.team_id===roster.teams[side].id)||[];
  return <aside className={'wr-team-card '+side} aria-labelledby={'wr-'+side+'-title'}>
    <div className="wr-team">
      <Portrait badge id={board?.badges[side]}/>
      <div><small>{side==='home'?'主队':'客队'}</small><h2 id={'wr-'+side+'-title'}>{m[side]}</h2></div>
    </div>
    <div className="wr-team-status">
      <strong>{status(sheet,post)}</strong>
      <span>{sheet?.formation||'阵型未收录'}</span>
      <small>{sheet && (sheet.source||'ESPN')} {sheet?.at && formatMatchTime(sheet.at)}</small>
    </div>
    <section className="wr-team-section" aria-label="赛季表现">
      <h3>赛季表现</h3>
      <dl>
        <dt>赛季排名</dt><dd>{rank?'第 '+rank.rank+' 名':'—'}</dd>
        <dt>场次 / 积分</dt><dd>{rank?rank.played+' / '+rank.points:'—'}</dd>
        <dt>进球 / 失球</dt><dd>{recent.length?sum(0)+' / '+sum(1):'—'}</dd>
        <dt>{side==='home'?'主场':'客场'}近{venue?.n||'—'}场</dt><dd>{venue?.n?[venue.wins,venue.draws,venue.losses].join('/'):'—'}</dd>
        <dt>开球间隔</dt><dd>{league?.intervalHours!=null?Math.round(league.intervalHours)+' 小时':'—'}</dd>
        <dt>14 天已赛</dt><dd>{league?league.last14+' 场':'—'}</dd>
      </dl>
    </section>
    <section className="wr-team-section" aria-label="近期表现">
      <h3>近期表现 <small>{stats?.rows.length?'近期比赛':sample.length?'模型样本':'近况待补'} · {recent.length} 场</small></h3>
      <div className="wr-form" aria-label="近期胜平负，左侧为最新">
        {recent.map(([a,b],i)=><span key={i} title={a+' : '+b} className={a>b?'win':a<b?'loss':''}>{a>b?'胜':a<b?'负':'平'}</span>)}
      </div>
      {stats?.rows.length ? <ol className="wr-scores">
        {stats.rows.map((x,i)=><li key={i}><time>{x.date.slice(5,10)}</time><b>{x.goals_for}∶{x.goals_against}</b><span>{x.opponent}</span></li>)}
      </ol>:null}
    </section>
    <section className="wr-team-section" aria-label="伤停线索">
      <h3>伤停线索</h3>
      {!issues.length&&!local.length&&<p className="wr-empty">暂无可靠记录</p>}
      {issues.map(x=><div className="wr-injury" key={x.source}>
        <strong>{x.source} · 伤病标记 {x.names.length} 人</strong>
        <p>{x.names.join('、')||'未提供球员姓名'}</p>
        <small>{formatMatchTime(x.at)} · 不代表本场缺席</small>
      </div>)}
      {local.map((x,i)=><p className="wr-injury-note" key={i}>
        {x.player_name_cn||x.player_name_en} · {x.status==='suspended'?'停赛范围待核':x.status==='doubtful'?'存疑':'伤病'}
      </p>)}
    </section>
  </aside>;
}

function PriorModels({id,kickoff}:{id:number;kickoff:string}) {
  const resource=useManualEvidence(async()=>{
    const result=await api.predictions({match_id:id,limit:200,include_summary:false});
    if (result.predictions.some(row=>row.match_id!==id)) throw Error('比赛不一致');
    return predictionBatch(result.predictions,kickoff);
  });
  return resource.data?<PredictionComparison analysis={resource.data} confirmed={false}/>:
    <small>{resource.loading?'读取赛前预测…':'模型记录暂不可用'}</small>;
}

function Forecast({m,board}:{m:Game;board?:Board}) {
  const report=useManualEvidence(async()=>{
    const r=await api.fixtureReport(m.official?'official':'fixture',(m.official||m.fixture)!);
    if (r.pages.length && ((m.fixture && r.fixture_id!==m.fixture)||(m.official&&r.official_id!==m.official))) throw Error('身份冲突');
    return r;
  });
  const [index,setIndex]=useState(0);
  const replay=report.data?.mode==='历史回放';
  const pages=report.data?.pages||[], page=pages[index];
  const {row,verdict,value}=highlights(replay?'':page?.markdown||'');
  const form=board?.form;
  const original=!replay&&page?row?.[2]:form&&['3','1','0'].map(k=>(form.probabilities[k]*100).toFixed(1)+'%').join(' / ');
  return <section className="wr-report">
    <div className="wr-section-heading">
      <div><h2>赛前判断</h2><p>独立预测、体彩市场和存档决定分开展示</p></div>
      <div className="wr-report-controls">
        <span>{report.data?.mode|| (form?'FORM5 未校准基础预测':'')}</span>
        <small>{row?.[1]||(!page && form?.cutoff?.replace('T',' '))}</small>
      </div>
    </div>
    {pages.length>1&&<div className="wr-version-strip">
      <span className="wr-version-label">查看版本</span>
      <nav className="wr-version-nav" aria-label="预测版本">
        {pages.map((p,i)=><button type="button" key={p.label} aria-pressed={i===index}
          onClick={()=>setIndex(i)}>{p.label}</button>)}
      </nav>
      <small className="wr-version-hint">横向浏览</small>
    </div>}
    <div className="wr-prob">
      <div className="wr-metric"><span>独立预测</span><small>主胜 / 平 / 客胜</small>
        <b>{original|| (report.loading?'读取中…':'暂无可核实预测')}</b></div>
      <div className="wr-metric"><span>体彩去水</span><small>主胜 / 平 / 客胜</small>
        <b>{row?.[4]||'暂无同期报价'}</b></div>
      <div className="wr-metric"><span>综合倾向</span><b>{row?.[5]||'待评估'}</b></div>
      <div className="wr-metric"><span>存档购买决定</span><b>{row?.[6]||'无记录'}</b></div>
    </div>
    {report.error && <p className="wr-inline-error" role="alert">报告读取失败，当前比赛的其它资料仍可查看。</p>}
    {verdict && <p className="wr-verdict">{verdict}</p>}{value&&<p className="wr-value">{value}</p>}
    {!page && form?.prior_only && <p className="wr-note">缺少历史样本，仅有先验估计</p>}
    {!page&&!form&&m.official&&!report.loading&&<PriorModels id={m.official} kickoff={m.kickoff}/>}
    {page&&<section className="wr-full-report" key={index} aria-labelledby="wr-full-report-title">
      <div className="wr-full-report-heading">
        <div><span>本场报告</span><h3 id="wr-full-report-title">完整分析与复盘</h3></div>
        <small>{replay?'历史回放 · '+page.label+'（不计入真实赛前判断）':page.label}</small>
      </div>
      <ReportBody markdown={page.markdown}/>
    </section>}
  </section>;
}

function Match({m}:{m:Game}) {
  const [post,setPost]=useState(false);
  const resource=useManualEvidence(async()=>{
    if (!m.fixture) return null;
    const b=await api.roomBoard(m.fixture);
    if (b && (b.fixture!==m.fixture || b.kickoff!==m.kickoff || !m.teams || b.teams.join()!==m.teams.join())) throw Error('身份冲突');
    return b;
  });
  const overview=useManualEvidence(async()=>{
    if (!m.official) return null;
    const o=await api.matches.detailSection(m.official,'overview');
    if (o.match.id!==m.official) throw Error('赛程冲突');
    return {stats:summarizeForm(o),analysis:o.h2h.analysis};
  });
  const roster=useManualEvidence(async()=>m.official?checkedRoster(await api.matches.detailSection(m.official,'roster'),m.official):null);
  const b=resource.data||undefined, a=overview.data?.analysis;
  const sheets:Pair<Sheet>={};
  for (const side of sides) sheets[side]=post?b?.post[side]:b?.live[side]||fallback(roster.data,side);
  const team=(side:Side)=><Team {...{side,m,post}} sheet={sheets[side]} board={b} roster={roster.data}
    league={a?.verified?a[side]:undefined} stats={overview.data?.stats?.[side]}/>;
  return <>
    <section className="wr-matchbar" aria-label="比赛信息">
      <div className="wr-match-names"><strong>{m.home}</strong><span>对阵</span><strong>{m.away}</strong></div>
      <div className="wr-match-meta">
        {m.code&&<span>{m.code}</span>}{!m.official&&<span>非竞彩关联</span>}
        <span>{m.league}</span><time>{m.kickoff.slice(5,16).replace('T',' ')} 北京</time>
      </div>
      <div className="wr-match-actions">
        {m.official&&<a href={'#/matches/'+m.official}>比赛详情</a>}
        {b && Object.keys(b.post).length>0 && <button aria-pressed={post} onClick={()=>setPost(!post)}>{post?'返回赛前名单':'查看赛后阵型'}</button>}
      </div>
    </section>
    {(resource.error||overview.error||roster.error)&&<p className="wr-inline-error" role="alert">{resource.error&&'本场阵容或身份核验失败。'}{overview.error&&'球队近况暂不可用。'}{roster.error&&'补充名单读取失败。'}</p>}
    {post&&<p className="wr-mode-note">正在查看赛后记录。以下预测仍为原始赛前存档。</p>}
    {resource.loading&&<p className="wr-loading">正在读取阵容…</p>}
    <div className="wr-grid">{team('home')}<Pitch key={String(post)+String(!!b)+String(!!roster.data)} sheets={sheets} post={post}/>{team('away')}</div>
    <Forecast m={m} board={b}/>
  </>;
}

function Schedule({day,official,change}:{day?:string;official?:number;change:(day:string)=>void}) {
  const catalog=useManualEvidence(()=>api.roomGames(day,day?undefined:official));
  const [id,pick]=useState(official&&!day?'o'+official:'');
  const [filter,search]=useState('');
  const [revision,reload]=useState(0);
  const list=(catalog.data?.matches||[]).filter(m=>[m.home,m.away,m.league,m.code].join(' ').toLowerCase().includes(filter.trim().toLowerCase()));
  const [opened]=useState(Date.now);
  const upcoming=list.findIndex(g=>Date.parse(g.kickoff+'+08:00')>opened);
  const index=id?list.findIndex(m=>keyOf(m)===id):Math.max(0,upcoming);
  const m=list[index];
  return <>
    <div className="wr-tools wr-choose" role="group" aria-label="比赛选择">
      <input type="date" aria-label="北京时间开球日期" value={catalog.data?.day||day||''} onChange={e=>change(e.target.value)}/>
      <input type="search" placeholder="球队、联赛或场次" aria-label="查找比赛" value={filter} onChange={e=>{search(e.target.value);pick('');}}/>
      <button disabled={index<=0} onClick={()=>pick(keyOf(list[index-1]))}>上一场</button>
      <select aria-label="选择比赛" value={m?keyOf(m):''} onChange={e=>pick(e.target.value)}>
        {!m&&<option value="">未选中比赛</option>}
        {list.map(x=><option key={keyOf(x)} value={keyOf(x)}>{x.kickoff.slice(11,16)}　{x.home} vs {x.away}　{x.code||x.league}</option>)}
      </select>
      <button disabled={index<0||index+1>=list.length} onClick={()=>pick(keyOf(list[index+1]))}>下一场</button>
      <button onClick={()=>{void catalog.refresh();reload(revision+1);}}>刷新</button>
    </div>
    {catalog.error?<p role="alert">赛程读取失败，请刷新。</p>:m?<Match key={keyOf(m)+'-'+revision} m={m}/>:<p>{catalog.loading?'正在读取比赛…':'没有对应比赛，请调整日期或搜索条件。'}</p>}
  </>;
}

export default function WarRoom({official}:{official?:number}) {
  const [date,setDate]=useState('');

  const [wide,setWide]=useState(false);
  return <div className={'wr'+(wide?' wr-wide':'')} onKeyDown={e=>{if(e.key==='Escape')setWide(false);}}>
    <header className="wr-title">
      <div><h1>单场作战室</h1><p>按北京时间开球日查看比赛、阵容和赛前判断；缺项以 — 表示</p></div>
      <button onClick={()=>setWide(!wide)}>{wide?'退出全屏':'全屏'}</button>
    </header>
    <Schedule key={date} day={date||undefined} official={official} change={setDate}/>
  </div>;
}
