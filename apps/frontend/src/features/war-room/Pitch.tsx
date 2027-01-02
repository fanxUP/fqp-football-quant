import { useState } from 'react';
import type { Player, Sheet, Side, Pair } from './types';

const bands = [
  ['G','GK','门将','GOALKEEPER'],
  ['D','DF','DEF','SW','CD','CB','LB','RB','LWB','RWB','后卫','DEFENDER'],
  ['M','MF','MID','DM','CM','AM','LM','RM','CAM','CDM','中场','MIDFIELDER'],
  ['F','FW','CF','RF','LF','RCF','ST','LW','RW','前锋','FORWARD'],
];
function band(p:Player) {
  return bands.findIndex(b => b.includes((p.position || '').toUpperCase().split('-')[0]));
}
function lateral(p:Player) {
  const code = p.position || '';
  if (/^(LB|LM|LF|LW)$/.test(code)) return -2;
  if (/^(RB|RM|RF|RW)$/.test(code)) return 2;
  return code.endsWith('-L') ? -1 : code.endsWith('-R') ? 1 : 0;
}

// Rows convey position groups only. ESPN formationPlace is a slot, not a coordinate.
export function rowsFor(s:Sheet) {
  const xi = s.starters;
  if (xi.length !== 11 || new Set(xi.map(p=>p.source_key)).size !== 11 || xi.some(p=>band(p)<0)) return [];
  const groups = bands.map((_,i)=>xi.filter(p=>band(p)===i));
  if (groups[0].length !== 1 || groups.slice(1).some(g=>!g.length || g.length>6)) return [];
  const shape = s.formation?.split('-').map(Number);
  const slots = xi.map(p=>Number(p.slot));
  if (shape && shape.length >= 3 && shape.length <= 5 && shape.every(n=>Number.isInteger(n)&&n>0&&n<=6)
      && shape.reduce((a,b)=>a+b,0)===10 && slots.every(n=>Number.isInteger(n)&&n>=1&&n<=11)
      && new Set(slots).size===11 && Number(groups[0][0].slot)===1) {
    // Slot numbering is not a guaranteed ordering from defence to attack.
    // Subdivide midfield only when positional counts support the supplied lines.
    const middle = shape.slice(1,-1);
    if (shape[0]===groups[1].length && shape[shape.length-1]===groups[3].length && middle.length>1) {
      const sorted = [...groups[2]].sort((a,b)=>depth(a)-depth(b));
      let offset = 0;
      const lines = middle.map(n=>sorted.slice(offset,offset+=n));
      if (lines.every((line,i)=>!i || depth(line[0])>depth(lines[i-1][lines[i-1].length-1]))) groups.splice(2,1,...lines);
    }
  }
  return groups.map(g=>g.sort((a,b)=>lateral(a)-lateral(b)));
}
function depth(p:Player) { return p.position?.startsWith('DM') ? -1 : p.position?.startsWith('AM') ? 1 : 0; }

export function Portrait({id, badge=false, localSrc, providerSrc}:{
  id?:string; badge?:boolean; localSrc?:string; providerSrc?:string;
}) {
  const [failed,setFailed] = useState('');
  const [localFailed,setLocalFailed] = useState(false);
  const [providerFailed,setProviderFailed] = useState(false);
  if (localSrc && !localFailed) return <img alt="" referrerPolicy="no-referrer"
    src={localSrc} onError={()=>setLocalFailed(true)}/>;
  let safeProviderSrc: string | undefined;
  if (providerSrc && !providerFailed) {
    try {
      const url = new URL(providerSrc);
      if (url.origin === 'https://a.espncdn.com'
          && url.pathname.startsWith('/i/headshots/soccer/players/')
          && /\.(png|jpe?g|webp)$/i.test(url.pathname)
          && !url.username && !url.password && !url.hash) safeProviderSrc=url.href;
    } catch { /* Ignore malformed or non-ESPN image URLs. */ }
  }
  if (safeProviderSrc) return <img alt="" referrerPolicy="no-referrer"
    src={safeProviderSrc} onError={()=>setProviderFailed(true)}/>;
  if (id && /^\d+$/.test(id) && failed!==id) return <img alt="" referrerPolicy="no-referrer"
    src={badge ? 'https://a.espncdn.com/i/teamlogos/soccer/500/'+id+'.png'
      : 'https://resources.premierleague.com/premierleague/photos/players/110x140/p'+id+'.png'}
    onError={()=>setFailed(id)}/>;
  return <i className={badge?'wr-shield':'wr-silhouette'} aria-hidden="true"/>;
}

export function status(s?:Sheet,post=false) {
  if (!s) return post?'无复盘名单':'暂无本场名单';
  if (post) return '赛后记录';
  if (s.kind==='predicted') return '预计首发';
  if (s.kind==='historical') return '历史参考';
  if (s.kind==='unknown') return '名单待核';
  return '确认首发';
}

export default function Pitch({sheets,post}:{sheets:Pair<Sheet>;post:boolean}) {
  const [focus,select]=useState<{p:Player; side:Side; bench:boolean}>();
  const sides:Side[]=['home','away'];
  const player=focus?.p;
  return <section className="wr-center" aria-labelledby="wr-pitch-title">
    <div className="wr-pitch-heading"><h2 id="wr-pitch-title">球场与阵容</h2><span>点击球员查看位置与名单状态</span></div>
    <div className="wr-grass">
      <svg viewBox="0 0 1000 640" preserveAspectRatio="none" aria-hidden="true">
        <rect x="2" y="2" width="996" height="636"/>
        <path d="M500 0V640 M0 126H158V514H0 M0 232H55V408H0 M1000 126H842V514H1000 M1000 232H945V408H1000 M158 248Q231 320 158 392 M842 248Q769 320 842 392"/>
        <circle cx="500" cy="320" r="89"/>{[108,500,892].map(x=><circle key={x} cx={x} cy="320" r="4" fill="white"/>)}
      </svg>
      {sides.map(side=>{
        const s=sheets[side], rows=s?rowsFor(s):[], home=side==='home';
        if (!rows.length) return <div key={side} className={'wr-pending '+side}>
          {s?'站位不足 · 查看下方名单':status(s,post)}</div>;
        return rows.map((row,i)=>row.map((p,j)=>{
          const x=6+38*i/(rows.length-1),y=100*(j+.5)/row.length;
          return <button type="button" key={side+p.source_key} className={'wr-dot '+side+' '+(s?.kind||'confirmed')}
            style={{left:(home?x:100-x)+'%',top:(home?y:100-y)+'%'}}
            title={p.name} aria-label={p.name+' '+(p.position||'')} aria-pressed={player===p}
            onClick={()=>select({p,side,bench:false})}>
            <span><Portrait id={p.photo} localSrc={p.photo_url} providerSrc={p.provider_photo_url}/></span><b>{p.number ? p.number+' ':''}{p.name.split(' ').pop()}</b>
          </button>;
        }));
      })}
    </div>
    <p className="wr-pitch-caption">{post?'赛后 ESPN 名单，仅用于复盘':'最新收录名单，与预测版本独立'}。球员按位置分组示意，位置不是实测坐标。</p>
    {player && <div className={'wr-focus '+focus.side}><span><Portrait id={player.photo} localSrc={player.photo_url} providerSrc={player.provider_photo_url}/></span>
      <div><strong>{player.number && '#'+player.number+' '}{player.name}</strong><br/>
      {focus.side==='home'?'主队':'客队'} · {focus.bench?'替补':status(sheets[focus.side],post)} · {player.position||'位置未知'}
      {player.slot && ' · 来源阵位 '+player.slot}</div>
      <button onClick={()=>select(undefined)}>关闭</button></div>}
    <div className="wr-lists" aria-label="两队完整名单">{sides.map(side=>{
      const s=sheets[side];
      const groups=s && rowsFor(s).length
        ? [{label:'替补',list:s.bench,bench:true}]
        : [{label:'首发',list:s?.starters,bench:false},{label:'替补',list:s?.bench,bench:true}];
      return <section className={'wr-roster-side '+side} key={side} aria-labelledby={'wr-roster-'+side}>
        <h3 id={'wr-roster-'+side}>{side==='home'?'主队':'客队'}名单 <small>{status(s,post)}</small></h3>
        {groups.map(group=><div className="wr-roster-group" key={group.label}>
          <h4>{group.label} <span>{group.list?.length??'未知'} 人</span></h4>
          {group.list?.length ? <ul>{group.list.map(p=><li key={p.source_key}>
            <button type="button" onClick={()=>select({p,side,bench:group.bench})}>{p.name}<span>{p.position||'位置未知'}</span></button>
          </li>)}</ul> : <p>{group.list?'暂无记录':'名单未收录'}</p>}
        </div>)}
      </section>;
    })}</div>
  </section>;
}
