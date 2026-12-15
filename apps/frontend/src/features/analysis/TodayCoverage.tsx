import { useEffect, useState } from 'react';
import { api } from '../../core/apiClient';
import type { TodayMatch } from '../../core/types';
import Card from '../../shared/components/Card';
import { formatMatchTime } from '../../shared/utils';
import './TodayCoverage.css';

import { assessMatch } from './assessMatch';

export default function TodayCoverage() {
  const [matches, setMatches] = useState<TodayMatch[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [onlyIssues, setOnlyIssues] = useState(false);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    let active = true;
    api.matches.today().then(result => {
      if (active) setMatches(result.matches);
    }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [revision]);

  const rows = (matches ?? []).map(assessMatch);
  const issues = rows.filter(row => row.notes.length);
  const loading = !matches && !failed;
  const refresh = () => {
    setFailed(false);
    setMatches(null);
    setRevision(value => value + 1);
  };

  return (
    <Card className="today-coverage" title="今日开赛 · 北京时间"
      action={<button className="fqp-btn fqp-btn-secondary" disabled={loading} onClick={refresh}>
        {failed ? '重试' : '刷新今日资料'}
      </button>}>
      {loading ? <p role="status">正在核对今日比赛…</p>
        : failed ? <p role="alert">今日赛程读取失败，暂时无法判断资料是否齐全。</p>
        : !rows.length ? <p>今日赛程中暂无比赛。可前往<a href="#/matches">比赛列表</a>查看其他日期。</p>
        : <>
          <div className="coverage-summary">
            <strong role="status">共 {rows.length} 场，{issues.length} 场需核对</strong>
            <label><input type="checkbox" checked={onlyIssues} onChange={e => setOnlyIssues(e.target.checked)} /> 只看需核对</label>
          </div>
          <p>缺项可能影响依赖这些资料的模型。打开比赛详情核对赔率、阵容和预测结果。多场迟迟没有更新时，可查看<a href="#/data-health">系统监控</a>。</p>
          {onlyIssues && !issues.length && <p>当前没有需要核对的比赛。</p>}
          {(onlyIssues ? issues : rows).map(({ match, notes }) => (
            <article key={match.match_id}>
              <div>
                <small>{formatMatchTime(match.kickoff_time).slice(11, 16)} · {match.league_name} {match.match_num_str}</small>
                <strong>{match.home_team_name} 对 {match.away_team_name}</strong>
              </div>
              <div>
                <strong className={notes.length ? 'coverage-check' : ''}>
                  {notes.length ? '需核对' : '各类资料均有记录'}
                  {match.completeness != null && ' · 覆盖评分 ' + match.completeness + '/100'}
                </strong>
                {notes.join('')}
                {match.snapshot_time && <small>资料生成于 {formatMatchTime(match.snapshot_time).slice(0, 16)}</small>}
              </div>
              <a className="fqp-btn fqp-btn-secondary" href={'#/matches/' + match.match_id}
                aria-label={'查看比赛详情，' + match.home_team_name + ' 对 ' + match.away_team_name}>查看比赛详情</a>
            </article>
          ))}
        </>}
    </Card>
  );
}
