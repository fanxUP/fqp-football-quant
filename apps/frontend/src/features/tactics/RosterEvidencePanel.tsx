import { useEffect, useState } from 'react';
import { api } from '../../core/apiClient';
import type { MatchDetailSections, MatchDetailLineup, MatchDetailInjury, MatchDetailTeam } from '../../core/types';
import { formatMatchTime, formatTimestamp } from '../../shared/utils';
import useManualEvidence from '../../pages/useManualEvidence';
import ReadEvidenceStatus from '../../pages/ReadEvidenceStatus';
import '../../pages/BusinessEvidence.css';
import './RosterEvidencePanel.css';
type PositionBand = 'GK' | 'DF' | 'MF' | 'FW';
const bands: Record<string, PositionBand> = {
  GK: 'GK', GOALKEEPER: 'GK', 门将: 'GK', 守门员: 'GK',
  DF: 'DF', DEFENDER: 'DF', CB: 'DF', LB: 'DF', RB: 'DF', LWB: 'DF', RWB: 'DF', 后卫: 'DF',
  MF: 'MF', MIDFIELDER: 'MF', DM: 'MF', CDM: 'MF', CM: 'MF', AM: 'MF', CAM: 'MF', LM: 'MF', RM: 'MF', 中场: 'MF',
  FW: 'FW', FORWARD: 'FW', ST: 'FW', CF: 'FW', LW: 'FW', RW: 'FW', 前锋: 'FW',
};
function category(value: string | null): PositionBand | null { return value ? bands[value.trim().toUpperCase()] ?? null : null; }

type Side = 'home' | 'away';
type Selection = { side: Side; playerId: number } | null;

function positive(value: unknown): value is number { return Number.isSafeInteger(value) && Number(value) > 0; }
function optionalNumber(value: unknown) { return value == null || (typeof value === 'number' && Number.isFinite(value)); }
function optionalText(value: unknown) { return value == null || typeof value === 'string'; }
export function checkedRoster(data: MatchDetailSections['roster'], matchId: number): MatchDetailSections['roster'] {
  if (!data || data.match?.id !== matchId) throw new Error('阵容证据与所选比赛不一致');
  if (!data.teams?.home || !data.teams?.away || !data.lineups || !Array.isArray(data.injuries) || data.injuries.length > 40) throw new Error('阵容证据格式不正确');
  if (typeof data.match.home_team_name !== 'string' || typeof data.match.away_team_name !== 'string' || !optionalText(data.availability_scope) || (data.availability_limit_per_team !== undefined && data.availability_limit_per_team !== 20)) throw new Error('阵容证据范围格式不正确');
  for (const side of ['home', 'away'] as const) {
    if (data.teams[side].id !== null && !positive(data.teams[side].id)) throw new Error('球队标识格式不正确');
    const lineup = data.lineups[side];
    if (lineup === null) continue;
    if (!lineup || (lineup.snapshot_id !== undefined && !positive(lineup.snapshot_id)) || (lineup.match_id !== undefined && lineup.match_id !== matchId) || (lineup.team_id !== undefined && lineup.team_id !== data.teams[side].id)) throw new Error('阵容证据与所选球队不一致');
    if (!Array.isArray(lineup.players) || lineup.players.length > 80 || !optionalText(lineup.formation) || !optionalText(lineup.lineup_type) || !optionalText(lineup.source) || !optionalText(lineup.snapshot_time) || !optionalText(lineup.collected_at) || !optionalNumber(lineup.strength_score)) throw new Error('阵容快照格式不正确');
    const seen = new Set<number>();
    for (const player of lineup.players) {
      if (!player || !positive(player.player_id) || seen.has(player.player_id) || typeof player.is_starting !== 'boolean' || typeof player.is_substitute !== 'boolean' || (player.is_starting && player.is_substitute) || ![player.name_cn, player.name_en, player.position, player.primary_position, player.tactical_role].every(optionalText)) throw new Error('阵容球员格式不正确');
      seen.add(player.player_id);
    }
  }
  const seenInjuries = new Set<string>();
  for (const injury of data.injuries) {
    if (!injury) throw new Error('伤停证据格式不正确');
    const key = `${injury.team_id}:${injury.player_id}`;
    if (!injury || !positive(injury.team_id) || ![data.teams.home.id, data.teams.away.id].includes(injury.team_id) || !['injured','suspended','doubtful'].includes(injury.status) || !optionalNumber(injury.impact_score) || ![injury.player_name_cn,injury.player_name_en,injury.injury_type,injury.body_part,injury.expected_return,injury.position,injury.source,injury.snapshot_time,injury.collected_at].every(optionalText)) throw new Error('伤停证据格式不正确');
    if (data.availability_scope === 'latest_per_player_team' && (!positive(injury.player_id) || seenInjuries.has(key))) throw new Error('伤停球员重复或缺少标识');
    seenInjuries.add(key);
  }
  return data;
}
function score(value: unknown) { return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(2) : '—'; }
function source(value?: string | null) { return value?.trim() || '来源未知'; }
/** Collectors store business-clock snapshots without a zone; preserve that ambiguity. */
export function formatRosterTime(value?: string | null): string {
  if (!value || !/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?$/i.test(value)) return '—';
  if (formatTimestamp(value.replace(' ', 'T')) === '—') return '—';
  if (/(?:Z|[+-]\d{2}:?\d{2})$/i.test(value)) return `${formatTimestamp(value)}（北京时间）`;
  return `${value.replace('T', ' ')}（时区未记录）`;
}
function hasTime(value?: string | null) { return formatRosterTime(value) !== '—'; }
function lineupType(value?: string | null) {
  return value === 'confirmed' ? '来源标记为确认首发' : value === 'predicted' ? '预估名单' : value === 'historical' ? '历史阵容' : `类型未知${value ? `（${value}）` : ''}`;
}
type Roster = MatchDetailSections['roster'];

function positionName(position?: string | null) {
  const band = category(position || null);
  return band ? { GK: '门将', DF: '后卫', MF: '中场', FW: '前锋' }[band] : position?.trim() || '位置未知';
}

export function lineupEvidence(lineup: MatchDetailLineup, matchId: number, team: MatchDetailTeam) {
  return lineup.lineup_type === 'confirmed' && lineup.players.filter(p => p.is_starting).length === 11 &&
    !!lineup.source?.trim() && hasTime(lineup.snapshot_time) && positive(lineup.snapshot_id) &&
    lineup.match_id === matchId && positive(team.id) && lineup.team_id === team.id;
}

function entryTiming(value: string | null | undefined, kickoff: string) {
  const entered = formatTimestamp(value);
  const start = formatMatchTime(kickoff);
  if (entered === '—' || start === '—') return '入库与开球的先后未知';
  return entered < start ? '开球前入库' : '开球时或之后才入库';
}

const statuses: Record<string, string> = { injured: '受伤', suspended: '停赛', doubtful: '出场存疑' };

function InjuryRow({ injury, lineup, data, side }: {
  injury: MatchDetailInjury; lineup: MatchDetailLineup | null; data: Roster; side: Side;
}) {
  const player = lineup?.players.find(item => item.player_id === injury.player_id);
  const listed = player?.is_starting ? '首发' : player?.is_substitute ? '替补' : null;
  const status = statuses[injury.status];
  return <li>
    <strong>{injury.player_name_cn || injury.player_name_en || '姓名未知'}</strong>
    <span> · {positionName(injury.position)} · {status}</span>
    <small>{entryTiming(injury.collected_at, data.match.kickoff_time)}</small>
    {listed && lineup && lineup.lineup_type !== 'historical' && <p className="te-warning">
      {lineupEvidence(lineup, data.match.id, data.teams[side]) ? '来源同时将该球员列为本场' :
        lineup.lineup_type === 'predicted' ? '预估名单中列为' : '待核实名单中列为'}{listed}，请核对记录时间。
    </p>}
    <details>
      <summary>查看原因、时间与来源</summary>
      <p>{injury.injury_type || '伤停原因未提供'}{injury.body_part && `（${injury.body_part}）`} · 预计回归：{injury.expected_return || '未知'}</p>
      <dl className="te-provenance">
        <dt>来源</dt><dd>{source(injury.source)}</dd>
        <dt>记录时间</dt><dd>{formatRosterTime(injury.snapshot_time)}</dd>
        <dt>入库时间（北京时间）</dt><dd>{formatTimestamp(injury.collected_at)}</dd>
        <dt>原始位置</dt><dd>{injury.position || '未知'}</dd>
      </dl>
      <p>影响分 {score(injury.impact_score)}</p>
    </details>
  </li>;
}

function Availability({ data }: { data: Roster }) {
  const latest = data.availability_scope === 'latest_per_player_team';
  return <section className="te-injuries" aria-label="两队出场情况">
    <p>{latest ? '球队最新状态，不代表该场比赛赛前伤停。仅凭受伤或停赛记录，无法确认本场缺席。' :
      '旧接口未提供伤停去重范围，不能确认历史记录是否已恢复。'}</p>
    <div className="te-rosters">{(['home', 'away'] as const).map(side => {
      const team = data.teams[side];
      const lineup = data.lineups[side];
      const rows = data.injuries.filter(injury => injury.team_id === team.id);
      return <section key={side} className="te-availability">
        <h3>{side === 'home' ? `主队 · ${data.match.home_team_name}` : `客队 · ${data.match.away_team_name}`}</h3>
        <p>{!lineup ? '该来源未收录本场首发名单' :
          lineupEvidence(lineup, data.match.id, team) ? '来源已确认 11 人首发' :
          lineup.lineup_type === 'predicted' ? '只有预估名单，首发待确认' :
          lineup.lineup_type === 'historical' ? '只有历史名单，首发待确认' : '首发资料待核实'}</p>
        {lineup && <small>名单 · {entryTiming(lineup.collected_at, data.match.kickoff_time)}</small>}
        {!team.id ? <p>球队身份待核实，无法判断伤停。</p> : !rows.length ? <p>未收录伤停记录</p> : <>
          <h4>伤停记录 · {rows.length} 条</h4>
          <p>{Object.entries(statuses).flatMap(([code, label]) => {
            const count = rows.filter(row => row.status === code).length;
            return count ? [`${label} ${count} 条`] : [];
          }).join(' · ')}</p>
          <ul className="te-injury-list">
            {rows.map((injury, index) => <InjuryRow key={latest ? injury.player_id : index}
              data={data} side={side} injury={injury} lineup={lineup} />)}
          </ul>
        </>}
      </section>;
    })}</div>
    <p>每队最多 {data.availability_limit_per_team ?? '未知'} 条。空列表不代表全员健康。入库时间指系统收到记录的时间。</p>
  </section>;
}

function TeamRoster({ lineup, name, matchId, team, selectedId, onSelect }: {lineup: MatchDetailLineup | null; name: string; matchId: number; team: MatchDetailTeam; selectedId: number | null; onSelect: (id: number) => void}) {
  if (!lineup) {
    let reason = '该来源的可靠首发证据不足，请结合其他来源核对。';
    if (team.identity_status === 'ambiguous') reason = '球队身份有冲突，阵容与伤停待核实。';
    if (team.identity_status === 'unresolved') reason = '球队身份待匹配，阵容与伤停待核实。';
    return <section className="te-team"><h3>{name}</h3><p>尚无阵容快照</p><p>{reason}</p></section>;
  }
  const starters = lineup.players.filter(player => player.is_starting);
  const verifiable = lineupEvidence(lineup, matchId, team);
  const selected = lineup.players.find(player => player.player_id === selectedId);
  return <section className="te-team"><h3>{name}</h3>
    <p className="te-type">{lineupType(lineup.lineup_type)} · {starters.length}/11</p>
    {!verifiable && <p className="te-warning">可靠首发证据不足，请核对来源、快照标识与 11 人名单。</p>}
    <dl className="te-provenance"><dt>来源</dt><dd>{source(lineup.source)}</dd><dt>快照时间</dt><dd>{formatRosterTime(lineup.snapshot_time)}</dd><dt>入库时间（北京时间）</dt><dd>{formatTimestamp(lineup.collected_at)}</dd><dt>阵型</dt><dd>{lineup.formation || '—'}</dd></dl>
    <p>战力 {score(lineup.strength_score)}</p>
    {(['首发','替补','其他'] as const).map(group => {
      const players=lineup.players.filter(player => group === '首发' ? player.is_starting : group === '替补' ? player.is_substitute : !player.is_starting && !player.is_substitute);
      return <div key={group}><h4>{group} · {players.length}</h4>{players.length ? <ul className="te-players">{players.map(player => {
        const playerName=player.name_cn || player.name_en || '姓名未知';
        return <li key={player.player_id}><button type="button" aria-label={`选择球员 ${playerName}`} aria-pressed={selectedId===player.player_id} onClick={()=>onSelect(player.player_id)}><span>{playerName}</span><small>{positionName(player.position || player.primary_position)}</small></button></li>;
      })}</ul> : <p>暂无记录</p>}</div>;
    })}
    {selected && <section className="te-selection" aria-label="球员详情"><h4>{selected.name_cn || selected.name_en || '姓名未知'}</h4><p>位置：{selected.position || selected.primary_position || '未知'}</p><p>战术角色：{selected.tactical_role || '未知'}</p><p>名单身份：{selected.is_starting ? '首发' : selected.is_substitute ? '替补' : '其他'}</p></section>}
  </section>;
}
function RosterQuery({matchId}:{matchId:number}) {
  const resource=useManualEvidence(async()=>checkedRoster(await api.matches.detailSection(matchId, 'roster'),matchId));
  return <RosterRecords matchId={matchId} resource={resource}/>;
}

export type RosterResource = import('../command-center/useReadOnlyResource').ReadOnlyResource<MatchDetailSections['roster']> & { refresh: () => Promise<void> };

export function RosterRecords({matchId, resource}: {matchId: number; resource: RosterResource}) {
  const data=resource.data;
  const [selection,setSelection]=useState<Selection>(null);
  const selected=selection && data?.lineups[selection.side]?.players.some(p=>p.player_id===selection.playerId) ? selection : null;
  useEffect(()=>{setSelection(previous => previous && data?.lineups[previous.side]?.players.some(p=>p.player_id===previous.playerId) ? previous : null);},[data]);
  const choose=(side:Side,id:number)=>{setSelection({side,playerId:id});};
  return <section className="te-panel" aria-label="阵容与伤停证据"><h2>两队首发和伤停情况</h2>
    <ReadEvidenceStatus resource={resource} label="刷新阵容与伤停证据" note="页面读取时间只表示何时打开或刷新，请核对每条资料的记录时间。"/>
    {data && <>
      <Availability data={data} />
      <p>以下为本场最新收录的阵容。首发由来源标记，平台未独立核实。当前资料不会改写赛前预测。</p>
      <div className="te-rosters">{(['home','away'] as const).map(side=><TeamRoster key={side} lineup={data.lineups[side]} matchId={matchId} team={data.teams[side]} name={side==='home'?data.match.home_team_name:data.match.away_team_name} selectedId={selected?.side===side?selected.playerId:null} onSelect={id=>choose(side,id)}/>)}</div>
      <p className="te-warning">未提供球衣号码与真实场上坐标；球员 ID 不作为号码，暂无真实跑动热图。</p>
    </>}
  </section>;
}
export default function RosterEvidencePanel({matchId}:{matchId:number}) {return <RosterQuery key={matchId} matchId={matchId}/>;}
