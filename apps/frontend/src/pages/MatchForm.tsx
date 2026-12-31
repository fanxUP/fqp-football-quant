import LeagueEvidence from '../shared/components/LeagueEvidence';
import { api } from '../core/apiClient';
import type { MatchDetailSections, MatchDetailFormEntry } from '../core/types';
import Card from '../shared/components/Card';
import { formatMatchTime } from '../shared/utils';
import useManualEvidence from './useManualEvidence';

function record(rows: MatchDetailFormEntry[]) {
  const wins = rows.filter(r => r.goals_for! > r.goals_against!).length;
  const draws = rows.filter(r => r.goals_for === r.goals_against).length;
  return `${wins} 胜 ${draws} 平 ${rows.length - wins - draws} 负`;
}

function summarize(rows: MatchDetailFormEntry[], home: boolean) {
  return {
    rows,
    venue: home ? '主场' : '客场',
    sameVenue: rows.filter(r => r.is_home === home),
    scored: rows.reduce((n, r) => n + r.goals_for!, 0),
    conceded: rows.reduce((n, r) => n + r.goals_against!, 0),
  };
}

type Summary = ReturnType<typeof summarize>;

export function comparison(home: Summary, away: Summary) {
  if (home.rows.length !== 5 || away.rows.length !== 5) {
    return '至少一队的记录不足 5 场，暂不比较进球和失球总数。';
  }
  const goals = home.scored - away.scored;
  const defense = away.conceded - home.conceded;
  const attackText = goals === 0 ? '两队进球一样多' : `${goals > 0 ? '主队' : '客队'}多进 ${Math.abs(goals)} 球`;
  const defenseText = defense === 0 ? '两队失球一样多' : `${defense > 0 ? '主队' : '客队'}少失 ${Math.abs(defense)} 球`;
  return `各自近 5 场，${attackText}，${defenseText}。`;
}

function TeamForm({ name, stats }: { name: string; stats: Summary }) {
  const { rows, sameVenue, venue, scored, conceded } = stats;
  return <div>
    <span className="be-note">{name}</span>
    {rows.length ? <>
      <strong>近 {rows.length} 场 · {record(rows)}</strong>
      <p>进 {scored} 球，失 {conceded} 球</p>
      <p className="be-note">{sameVenue.length
        ? `其中 ${sameVenue.length} 场是${venue}，${record(sameVenue)}`
        : `这 ${rows.length} 场没有${venue}比赛`}</p>
      <details>
        <summary>查看对手和比分</summary>
        <span className="be-note">最近一场在最前，比分左侧是该队。</span>
        {rows.map((r, i) => <p key={i}>{formatMatchTime(r.date).slice(0, 10)} · {r.league} · {r.is_home ? '主场' : '客场'} {r.goals_for} : {r.goals_against} 对 {r.opponent}</p>)}
      </details>
    </> : <strong>暂无可核实的近期比赛</strong>}
  </div>;
}

export function useOverview(matchId: number) {
  return useManualEvidence(async () => {
    const data = await api.matches.detailSection(matchId, 'overview');
    if (data?.match?.id !== matchId) throw new Error('赛程与所选比赛不一致');
    return { ...data, stats: summarizeForm(data) };
  });
}

export function summarizeForm(data: MatchDetailSections['overview']) {
  const start = formatMatchTime(data.match.kickoff_time);
  const valid = (v: unknown) => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0;
  const h = data.h2h;
  if (!h || ![h.total_matches, h.home_wins, h.draws, h.away_wins].every(valid) ||
      h.home_wins + h.draws + h.away_wins !== h.total_matches ||
      [data.form?.home, data.form?.away].some(rows => !Array.isArray(rows) || rows.length > 5 ||
        rows.some(r => typeof r.is_home !== 'boolean' || !valid(r.goals_for) || !valid(r.goals_against) || formatMatchTime(r.date) === '—' ||
          start === '—' || formatMatchTime(r.date) >= start))) return null;
  const recent = h.recent_matches ?? [];
  const showMeetings = Array.isArray(recent) && recent.length <= Math.min(10, h.total_matches) &&
    recent.every(r => valid(r.home_goals) && valid(r.away_goals) && r.home && r.away &&
      formatMatchTime(r.date) !== '—' && formatMatchTime(r.date) < start);
  return {
    match: data.match, h2h: h,
    meetings: showMeetings ? recent : null,
    home: summarize(data.form.home, true),
    away: summarize(data.form.away, false),
  };
}

export default function MatchForm({ data }: { data: ReturnType<typeof summarizeForm> }) {
  if (!data) return <p role="alert">近期战绩的时间、比分或场次异常，请刷新赛程、比分与战绩。</p>;
  return <Card title="近期战绩与交锋">
    <p>{comparison(data.home, data.away)}</p>
    {data.h2h.scope === 'english_leagues' && <p className="be-note">
      交锋和近况统计本场之前已入库的正式比赛，含英甲、杯赛和欧战。以球探为主，缺失赛果由已关联的体彩确认比分补充。
    </p>}
    <div className="match-form">
      <TeamForm name={`主队 · ${data.match.home_team_name}`} stats={data.home} />
      <TeamForm name={`客队 · ${data.match.away_team_name}`} stats={data.away} />
    </div>
    <LeagueEvidence value={data.h2h.analysis} />
    <p>{!data.meetings ? '交锋明细有异常，暂不展示交手记录。' : data.h2h.total_matches
      ? `双方交手 ${data.h2h.total_matches} 场，本场主队取得 ${data.h2h.home_wins} 胜 ${data.h2h.draws} 平 ${data.h2h.away_wins} 负。`
      : '暂无可核实的交锋记录。'}</p>
    {data.meetings && data.meetings.length > 0 && <details className="match-meetings">
      <summary>查看最近 {data.meetings.length} 次交手</summary>
      <span className="be-note">左侧是当时的主队，可能与本场不同。</span>
      {data.meetings.map((r, i) => <p key={i}>{formatMatchTime(r.date).slice(0, 10)} · {r.league}<br />
        {r.home} <strong>{r.home_goals} : {r.away_goals}</strong> {r.away}</p>)}
    </details>}
    <p className="be-note">只统计开赛前比分已确认的比赛，近期对手强弱可能不同。</p>
  </Card>;
}
