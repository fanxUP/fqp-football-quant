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

export function Portrait({id, badge=false}:{id?:string; badge?:boolean}) {
  const [failed,setFailed] = useState('');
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
  return <div className="wr-center">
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
            <span><Portrait id={p.photo}/></span><b>{p.number ? p.number+' ':''}{p.name.split(' ').pop()}</b>
          </button>;
        }));
      })}
    </div>
    <small>{post?'赛后 ESPN 名单，仅用于复盘':'最新收录名单，与下方预测版本独立'} · 按位置分组示意，非实测坐标</small>
    {player && <div className={'wr-focus '+focus.side}><span><Portrait id={player.photo}/></span>
      <div><strong>{player.number && '#'+player.number+' '}{player.name}</strong><br/>
      {focus.side==='home'?'主队':'客队'} · {focus.bench?'替补':status(sheets[focus.side],post)} · {player.position||'位置未知'}
      {player.slot && ' · 来源阵位 '+player.slot}</div>
      <button onClick={()=>select(undefined)}>关闭</button></div>}
    <div className="wr-lists">{sides.map(side=>{
      const s=sheets[side];
      return <details key={side}><summary>{side==='home'?'主':'客'}队名单 · 替补 {s?.bench?.length??'未知'}</summary>
        {s && [s.starters,s.bench].map((list,index)=><div key={index}>
          <small>{index?'替补':'首发'} · {list?.length??'未收录'}</small>
          {list?.map(p=><button key={p.source_key} onClick={()=>select({p,side,bench:!!index})}>{p.name} · {p.position||'—'}</button>)}
        </div>)}</details>;
    })}</div>
  </div>;
}
