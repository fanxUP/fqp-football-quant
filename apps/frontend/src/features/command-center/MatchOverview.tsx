import { api } from '../../core/apiClient';
import type { TodayMatch } from '../../core/types';
import { assessMatch } from '../analysis/assessMatch';
import { matchSaleStatusLabel } from '../../shared/constants';
import TeamName from '../../shared/components/TeamName';
import { kickoffValue, loadActiveMatches } from './activeMatches';
import { ResourceNotice } from './MatchEvidence';
import { formatTime } from './presentation';
import useReadOnlyResource from './useReadOnlyResource';

const loadUpcoming = () => loadActiveMatches({ limit: 5, upcoming_only: true, sort: 'asc' });

function checkNote(match: TodayMatch, records: TodayMatch[]) {
  const record = records.find(row => row.match_id === match.match_id
    && kickoffValue(row.kickoff_time) === kickoffValue(match.kickoff_time)
    && row.home_team_name === match.home_team_name && row.away_team_name === match.away_team_name);
  if (!record) return null;
  const [first, ...other] = assessMatch(record).notes;
  if (!first) return null;
  return <div className="daily-check">需核对 · {first}{other.length > 0 && '另有 ' + other.length + ' 项提示。'}</div>;
}

export default function MatchOverview() {
  const list = useReadOnlyResource(loadUpcoming);
  const coverage = useReadOnlyResource(() => api.matches.today(), 60_000);
  const records = list.error || coverage.error || !Array.isArray(coverage.data?.matches) ? [] : coverage.data.matches;
  const matches = list.data?.matches ?? [];
  const now = Date.now();
  const started = list.data?.started_total ?? 0;
  const upcoming = matches.filter(match => kickoffValue(match.kickoff_time) > now);
  const unknown = matches.filter(match => !Number.isFinite(kickoffValue(match.kickoff_time))).length;
  const refresh = async () => { await Promise.all([list.refresh(), coverage.refresh()]); };
  const firstKickoff = upcoming[0]?.kickoff_time;
  return <section className="cc-overview cc-panel" aria-label="比赛概览">
    <div className="cc-panel-heading"><h3>即将开球</h3><a className="cc-detail-link" href="#/matches?upcoming=1">查看全部未开赛比赛 →</a></div>
    <p className="cc-muted">北京时间 · 最多 5 场，含跨日赛程。</p>
    {list.error && <ResourceNotice {...list} refresh={refresh} />}
    {list.loading ? <p role="status">加载赛事…</p> : list.data && <>
      {coverage.error && upcoming.length > 0 && <p role="status">今日赛前资料读取失败，仍可查看赛程。</p>}
      {upcoming.length ? <ul className="cc-overview-list">{upcoming.map(match => <li key={match.match_id}>
        <div><span className="cc-match-meta">
          {!list.error && firstKickoff && kickoffValue(match.kickoff_time) === kickoffValue(firstKickoff) && <strong className="daily-first">最早开球</strong>}{match.match_num_str || `#${match.match_id}`} · {match.league_name} · {formatTime(match.kickoff_time)}{match.sale_status && ` · ${matchSaleStatusLabel(match.sale_status)}`}</span>
          <div className="cc-overview-teams"><TeamName name={match.home_team_name} /><span className="cc-vs">VS</span><TeamName name={match.away_team_name} /></div>
          {checkNote(match, records)}
        </div>
        <div className="daily-match-actions">
        <a href={`#/war-room/${match.match_id}`} aria-label={`单场作战室 ${match.match_num_str || `#${match.match_id}`} ${match.home_team_name} VS ${match.away_team_name}`}>单场作战室</a>
        <a href={`#/analysis?section=pre_match&match=${match.match_id}`} aria-label={`查本场推荐 ${match.home_team_name} VS ${match.away_team_name}`}>查本场推荐</a>
        </div>
      </li>)}</ul> : <p className="cc-empty">暂无即将开球的比赛</p>}
      {started > 0 && <p className="cc-muted">近48小时内已到开球时间、未确认结束 {started} 场 · 实际状态以来源更新为准。</p>}
      {unknown > 0 && <p className="cc-muted">开球时间未明确 {unknown} 场，可进入比赛列表查看。</p>}
    </>}
    {list.data && <p className="cc-muted">本次获取 {matches.length} 场 · 仅提示今日开赛的资料缺项。<a className="cc-detail-link" href="#/feature-snapshots">核对今日资料</a></p>}
    {!list.error && <ResourceNotice {...list} refresh={refresh} />}
  </section>;
}
