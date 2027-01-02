import { recentRead } from '../../shared/recentRead';
import { roomParams, positiveId, remember } from './location';
import { lazy, Suspense, useEffect, useMemo, useState } from 'react';
import { api } from '../../core/apiClient';
import type { MatchDetailSections, LeagueAnalysis } from '../../core/types';
import useManualEvidence from '../../pages/useManualEvidence';
import { predictionBatch, PredictionComparison } from '../../pages/MatchContext';
import { summarizeForm } from '../../pages/MatchForm';
import { checkedRoster, lineupEvidence } from '../tactics/RosterEvidencePanel';
import { highlights } from '../command-center/FixtureReport';
import { formatMatchTime } from '../../shared/utils';
import { findTeamCrestUrl, findTitanTeamCrestUrl } from '../../shared/data/teamCrests';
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
  const season=rank?undefined:board?.season?.[side];
  const technical=board?.recent_stats?.[side];
  const issues=board?.injuries[side]||[];
  const local=roster?.injuries.filter(x=>x.team_id===roster.teams[side].id)||[];
  return <aside className={'wr-team-card '+side} aria-labelledby={'wr-'+side+'-title'}>
    <div className="wr-team">
      <Portrait badge id={board?.badges[side]}
        localSrc={findTitanTeamCrestUrl(board?.titan_teams?.[side])||findTeamCrestUrl(m[side])||undefined}/>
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
        <dt>{season?'赛前已收录':'场次与积分'}</dt><dd>{rank?rank.played+' 场 · '+rank.points+' 分':season?season.played+' 场 · '+season.points+' 分':'—'}</dd>
        {season && <><dt>已收录进失球</dt><dd>进 {season.goals} 球 · 失 {season.against} 球</dd></>}
        <dt>{side==='home'?'主场':'客场'}近{venue?.n||'—'}场</dt><dd>{venue?.n?[venue.wins,venue.draws,venue.losses].join('/'):'—'}</dd>
        <dt>开球间隔</dt><dd>{league?.intervalHours!=null?Math.round(league.intervalHours)+' 小时':'—'}</dd>
        <dt>14 天已赛</dt><dd>{league?league.last14+' 场':'—'}</dd>
      </dl>
    </section>
    {technical && <section className="wr-team-section" aria-label="赛前近期技术统计">
      <h3>近期技术统计 <small>赛前已收录 {technical.samples} 场</small></h3>
      <dl>
        {technical.shots!=null&&<><dt>场均射门</dt><dd>{technical.shots.toFixed(1)}</dd></>}
        {technical.on_target!=null&&<><dt>场均射正</dt><dd>{technical.on_target.toFixed(1)}</dd></>}
        {technical.corners!=null&&<><dt>场均角球</dt><dd>{technical.corners.toFixed(1)}</dd></>}
      </dl>
      <p className="wr-data-note">来自比赛开球前已完成且身份核验的历史记录，用作分析参考。</p>
    </section>}
    <section className="wr-team-section" aria-label="近期表现">
      <h3>近期表现 <small>{stats?.rows.length?'近期比赛':sample.length?'模型样本':'近况待补'} · {recent.length} 场</small></h3>
      {recent.length > 0 && <dl><dt>近{recent.length}场</dt><dd>进 {sum(0)} 球 · 失 {sum(1)} 球</dd></dl>}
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

type Identity = Pick<Game,'official'|'fixture'>;
type Report = Awaited<ReturnType<typeof api.fixtureReport>>;
function Forecast({m,board,byFixture,reports}:{m:Identity & {kickoff?:string};board?:Board;byFixture:boolean;reports:Map<string, Report>}) {
  const report=useManualEvidence(async()=>{
    const key=JSON.stringify([byFixture,m.fixture,m.official,m.kickoff]);
    const previous=reports.get(key);
    const r=await api.fixtureReport(byFixture?'fixture':'official',byFixture?m.fixture!:m.official!,
      {reportOnly:true,revision:previous?.revision});
    if (r.unchanged) {
      if (!previous?.revision || r.revision!==previous.revision) throw Error('报告版本不符');
      return previous;
    }
    if (r.pages.length && ((m.fixture && r.fixture_id!==m.fixture)||(m.official&&r.official_id!==m.official))) throw Error('身份冲突');
    reports.delete(key);
    if (r.pages.length && r.revision) reports.set(key,r);
    if (reports.size>4) reports.delete(reports.keys().next().value!);
    return r;
  });
  const [version,setVersion]=useState(()=>roomParams().get('version'));
  const replay=report.data?.mode==='历史回放';
  const pages=report.data?.pages||[];
  const index=version ? pages.findIndex(p=>p.label===version) : 0;
  const page=pages[index];
  useEffect(()=>{
    if (page && !version) remember({version:page.label});
  },[page,version]);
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
    {report.data && !pages.length && <p role="status">此编号暂无单场报告</p>}
    {pages.length>0 && index<0 && <p role="alert">指定版本不存在，请选择已有版本。</p>}
    {(pages.length>1 || index<0 && pages.length>0)&&<div className="wr-version-strip">
      <span className="wr-version-label">查看版本</span>
      <nav className="wr-version-nav" aria-label="预测版本">
        {pages.map((p,i)=><button type="button" key={p.label} aria-pressed={i===index}
          onClick={()=>{remember({version:p.label});setVersion(p.label);}}>{p.label}</button>)}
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
    {report.error && <p className="wr-inline-error" role="alert">报告读取失败或比赛身份冲突，未展示该报告。</p>}
    {verdict && <p className="wr-verdict">{verdict}</p>}{value&&<p className="wr-value">{value}</p>}
    {!page && form?.prior_only && <p className="wr-note">缺少历史样本，仅有先验估计</p>}
    {!pages.length&&!form&&m.kickoff&&m.official&&!report.loading&&<PriorModels id={m.official} kickoff={m.kickoff}/>}
    {page&&<section className="wr-full-report" key={index} aria-labelledby="wr-full-report-title">
      <div className="wr-full-report-heading">
        <div><span>本场报告</span><h3 id="wr-full-report-title">完整分析与复盘</h3></div>
        <small>{replay?'历史回放 · '+page.label+'（不计入真实赛前判断）':page.label}</small>
      </div>
      <ReportBody markdown={page.markdown}/>
    </section>}
  </section>;
}

function roomReads() {
  return {
    reports: new Map<string, Report>(),
    board: recentRead<Awaited<ReturnType<typeof api.roomBoard>>>(),
    overview: recentRead<MatchDetailSections['room']>(),
  };
}

function Match({m,byFixture,reads}:{m:Game;byFixture:boolean;reads:ReturnType<typeof roomReads>}) {
  const identity = JSON.stringify([m.official,m.fixture,m.teams,m.kickoff,m.home,m.away]);
  const [post,setPost]=useState(false);
  const resource=useManualEvidence(async()=>{
    if (!m.fixture) return null;
    const b=await reads.board(identity,()=>api.roomBoard(m.fixture!), value =>
      !!value && value.fixture===m.fixture && value.kickoff===m.kickoff && !!m.teams && value.teams?.join()===m.teams.join());
    if (b && (b.fixture!==m.fixture || b.kickoff!==m.kickoff || !m.teams || b.teams.join()!==m.teams.join())) throw Error('身份冲突');
    return b;
  });
  const overview=useManualEvidence(async()=>{
    if (!m.official) return null;
    const o=await reads.overview(identity,()=>api.matches.detailSection(m.official!,'room'), value=>value?.match?.id===m.official);
    if (o.match.id!==m.official) throw Error('赛程冲突');
    const {analysis,...h2h}=o.h2h;
    return {scores:o.scores,stats:summarizeForm({...o,h2h}),analysis};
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
        {m.official&&<button onClick={()=>document.getElementById("room-archive")?.focus()}>原始资料</button>}
        {b && Object.keys(b.post).length>0 && <button aria-pressed={post} onClick={()=>setPost(!post)}>{post?'返回赛前名单':'查看赛后阵型'}</button>}
      </div>
    </section>
    {(resource.error||overview.error||roster.error)&&<p className="wr-inline-error" role="alert">{resource.error&&'本场阵容或身份核验失败。'}{overview.error&&'球队近况暂不可用。'}{roster.error&&'补充名单读取失败。'}</p>}
    {post&&<p className="wr-mode-note">正在查看赛后记录。以下预测仍为原始赛前存档。</p>}
    {resource.loading&&<p className="wr-loading">正在读取阵容…</p>}
    <div className="wr-grid">{team('home')}<Pitch key={String(post)+String(!!b)+String(!!roster.data)} sheets={sheets} post={post}/>{team('away')}</div>
    {b?.stats && <section className="wr-match-stats" aria-label="本场已保存技术统计">
      <div className="wr-match-stats-head"><h2>本场技术统计</h2><small>{b.stats_source||'已保存资料'} · 主客队身份已核验</small></div>
      <table><thead><tr><th>项目</th><th>{m.home}</th><th>{m.away}</th></tr></thead>
        <tbody>
          <tr><th>射门</th><td>{b.stats.home?.shots??'—'}</td><td>{b.stats.away?.shots??'—'}</td></tr>
          <tr><th>射正</th><td>{b.stats.home?.on_target??'—'}</td><td>{b.stats.away?.on_target??'—'}</td></tr>
          <tr><th>角球</th><td>{b.stats.home?.corners??'—'}</td><td>{b.stats.away?.corners??'—'}</td></tr>
        </tbody>
      </table>
    </section>}
    {m.official && <section id="room-archive" tabIndex={-1} aria-label="原始资料">
      <Suspense fallback={<p>读取资料导航…</p>}>
        <RoomArchive roster={roster} matchId={m.official} kickoff={m.kickoff} scores={overview.data?.scores}/>
      </Suspense>
    </section>}
    <Forecast reports={reads.reports} m={m} board={b} byFixture={byFixture}/>
  </>;
}

function Schedule({day,initial,change}:{day?:string;initial:Identity;change:(day:string)=>void}) {
  const catalog=useManualEvidence(()=>api.roomGames(day,initial.official??undefined,initial.fixture??undefined));
  const [target,setTarget]=useState(initial);
  const [filter,search]=useState(()=>roomParams().get('q')||'');
  const [revision,reload]=useState(0);
  const reads=useMemo(roomReads,[revision]);
  const [opened]=useState(Date.now);
  const games=catalog.data?.matches||[];
  const filtered=(q:string)=>games.filter(m=>[m.home,m.away,m.league,m.code].join(' ').toLowerCase().includes(q.trim().toLowerCase()));
  const list=filtered(filter);
  const requested=target.fixture||target.official;
  const candidates=requested ? games.filter(g=>target.fixture ? g.fixture===target.fixture : g.official===target.official) : [];
  const automatic=(rows:Game[])=>rows.find(g=>Date.parse(g.kickoff+'+08:00')>opened)??rows[0];
  const m=requested ? (candidates.length===1 ? candidates[0] : undefined) : automatic(list);
  // Pin the actual match even when the search selected it automatically.
  useEffect(()=>{
    if (!requested && m) remember({
      day:null, official:m.official?String(m.official):null,
      fixture:!m.official && m.fixture?String(m.fixture):null,
    });
  },[requested,m,filter]);
  const index=m?list.indexOf(m):-1;
  const conflict=catalog.data?.conflict || candidates.length>1;
  function pick(game?:Game, query=filter) {
    const next={official:game?.official??null,fixture:game?.official?null:game?.fixture??null};
    setTarget(next);
    search(query);
    const params=new URLSearchParams();
    if (next.official) params.set('official',String(next.official));
    else if (next.fixture) params.set('fixture',String(next.fixture));
    else if (catalog.data?.day) params.set('day',catalog.data.day);
    if (query) params.set('q',query);
    if (m && (game ?? automatic(filtered(query)))===m && !(target.fixture && m.official)) {
      const version=roomParams().get('version');
      if (version) params.set('version',version);
    }
    history.replaceState(history.state,'','#/war-room?'+params);
  }
  return <>
    <div className="wr-tools wr-choose" role="group" aria-label="比赛选择">
      <input type="date" aria-label="北京时间开球日期" value={catalog.data?.day||day||''} onChange={e=>change(e.target.value)}/>
      <input type="search" placeholder="球队、联赛或场次" aria-label="查找比赛" value={filter} onChange={e=>pick(undefined,e.target.value)}/>
      <button disabled={index<=0} onClick={()=>pick(list[index-1])}>上一场</button>
      <select aria-label="选择比赛" value={index>=0?keyOf(list[index]):''} onChange={e=>pick(list.find(g=>keyOf(g)===e.target.value))}>
        {index<0&&<option value="">未选中比赛</option>}
        {list.map(x=><option key={keyOf(x)} value={keyOf(x)}>{x.kickoff.slice(11,16)}　{x.home} vs {x.away}　{x.code||x.league}</option>)}
      </select>
      <button disabled={index<0||index+1>=list.length} onClick={()=>pick(list[index+1])}>下一场</button>
      <button disabled={catalog.loading} onClick={()=>{void catalog.refresh();reload(revision+1);}}>刷新</button>
    </div>
    {catalog.error&&<p role="alert">赛程读取失败，请刷新。</p>}
    {m ? <Match reads={reads} key={JSON.stringify(m)+'-'+revision+'-'+Boolean(target.fixture)} m={m} byFixture={!!target.fixture||!m.official}/> :
      catalog.loading ? <p>正在读取比赛…</p> : requested ? <>
        <p className="wr-note">{target.fixture?'足球比赛':'官方比赛'} #{requested} · {conflict?'赛程映射冲突':catalog.error?'赛程不可用':'未找到对应赛程'}，仅按原编号查询存档。</p>
        <Forecast reports={reads.reports} key={revision} m={target} byFixture={!!target.fixture}/>
      </> : <p>没有对应比赛，请调整日期或搜索条件。</p>}
  </>;
}

export default function WarRoom({legacy}:{legacy?:string}) {
  const [params]=useState(roomParams);
  const [wide,setWide]=useState(false);
  const [date,setDate]=useState(params.get('day')||'');
  const [reset,setReset]=useState(false);
  const ids=[...(legacy===undefined?[]:[legacy]),...params.getAll('official'),...params.getAll('fixture')];
  const id=positiveId(ids[0]||'');
  const invalid=!reset && (ids.length>1 || ids.length===1 && !id);
  const fixture=params.has('fixture');
  const initial={fixture:!reset&&fixture&&id||null,official:!reset&&!fixture&&id||null};
  function change(day:string) {
    history.replaceState(history.state,'','#/war-room'+(day?'?day='+day:''));
    setReset(true);
    setDate(day);
  }
  return <div className={'wr'+(wide?' wr-wide':'')} onKeyDown={e=>{if(e.key==='Escape')setWide(false);}}>
    <header className="wr-title">
      <div><h1>单场作战室</h1><p>按北京时间开球日查看比赛、阵容和赛前判断；缺项以 — 表示</p></div>
      <button onClick={()=>setWide(!wide)}>{wide?'退出全屏':'全屏'}</button>
    </header>
    <form className="wr-tools wr-lookup" onSubmit={e=>{
      e.preventDefault();
      const data=new FormData(e.currentTarget);
      const input=e.currentTarget.elements.namedItem('number') as HTMLInputElement;
      const number=positiveId(input.value);
      if (!number) {
        input.setCustomValidity('请输入有效的正整数编号');
        input.reportValidity();
        return;
      }
      location.hash='/war-room?'+data.get('kind')+'='+number;
    }}>
      <select name="kind" aria-label="编号类型" defaultValue={fixture?'fixture':'official'}>
        <option value="official">官方比赛编号</option><option value="fixture">足球比赛编号</option>
      </select>
      <input name="number" onInput={e=>e.currentTarget.setCustomValidity('')} aria-label="比赛编号" placeholder="输入编号查比赛或存档" inputMode="numeric" pattern="[1-9][0-9]*" required/>
      <button>按编号查询</button>
      <a href="#/models">查看各阶段统计</a>
    </form>
    {invalid?<p role="alert">请只指定一个有效的正整数比赛编号。<button onClick={()=>change('')}>返回赛程</button></p>:
      <Schedule key={date+reset} day={date||undefined} initial={initial} change={change}/>}
  </div>;
}

const RoomArchive = lazy(() => import('./RoomArchive'));
