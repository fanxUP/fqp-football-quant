import type { LeagueSeasonData, LeagueStanding, StandingScope } from './types';

export function standing(data: LeagueSeasonData, scope: StandingScope, id: number) {
  const batch = data.standings[scope];
  return batch?.evidence.completeness === 'complete' ? batch.rows.find(row => row.team.id === id) : undefined;
}

export function recentRecord(row?: LeagueStanding) {
  const form = row?.form?.slice(-5);
  if (!form?.length) return '暂无近期战绩';
  const count = (result: string) => form.filter(item => item === result).length;
  return `近 ${form.length} 场 · ${count('W')} 胜 ${count('D')} 平 ${count('L')} 负`;
}

export function Results({ row }: { row: LeagueStanding }) {
  const form = row.form?.slice(-5);
  if (!form?.length) return <>未知</>;
  const labels = { W: '胜', D: '平', L: '负' };
  return <span className="lc-form" aria-label={form.map(item => labels[item]).join('、')}>
    {form.map((result, i) => <span key={i} data-result={result}>{labels[result]}</span>)}
  </span>;
}

function record(row?: LeagueStanding) {
  if (!row) return null;
  const { played, won, drawn, lost } = row;
  if (played == null || played <= 0 || won == null || drawn == null || lost == null ||
      ![played, won, drawn, lost].every(n => Number.isInteger(n) && n >= 0) || won + drawn + lost !== played) return null;
  return { played, won, drawn, lost, rate: Math.round(won * 1000 / played) / 10 };
}

export default function TeamSeason({ data, id }: { data: LeagueSeasonData; id: number }) {
  const all = standing(data, 'all', id);
  const form = all?.form?.slice(-5);
  const venues = (['home', 'away'] as const).map(scope => ({
    label: scope === 'home' ? '主场' : '客场',
    stats: record(standing(data, scope, id)),
  }));
  const [home, away] = venues.map(item => item.stats);
  const current = (scope: StandingScope) => {
    const evidence = data.standings[scope]?.evidence;
    return evidence?.batchId && evidence.batchId === data.evidence.batchId && !evidence.stale && !data.evidence.stale;
  };
  function comparison() {
    if (!home || !away) return '主场或客场战绩不完整，暂时无法比较。';
    if (!current('home') || !current('away')) return '主客场资料已过期或无法确认来自当前同一批次，暂不比较。';
    if (Math.min(home.played, away.played) < 5) return '主场或客场不足 5 场，少数比赛就能明显改变胜率。';
    const gap = home.rate - away.rate;
    return gap === 0 ? '按显示精度，主客场胜率相同。' :
      `${gap > 0 ? '主场' : '客场'}胜率比${gap > 0 ? '客场' : '主场'}高 ${Math.abs(gap).toFixed(1)} 个百分点。`;
  }
  return <div className="lc-reading">
    {all && !current('all') && <strong className="lc-warning">总榜已过期或批次与当前赛季资料未确认一致，排名和近况仅供回看。</strong>}
    {all?.note && <p>积分榜备注：{all.note}</p>}
    <h3>{recentRecord(all)}</h3>
    {all && form?.length ? <>
      <Results row={all} />
      <p className="lc-help">从左到右，最右边是最近一场。{form.length < 5 && '目前记录不足 5 场。'}
        {form.slice(-3).join('') === 'LLL' ? '最近连续 3 场失利，可在下方查看对手和比分。' :
          form.length === 5 && !form.includes('W') ? '近 5 场未赢球，可在下方核对平局和失利。' : ''}</p>
    </> : <p className="lc-help">总榜没有提供近期赛果，可在下方筛选已结束的比赛。</p>}
    <h3>主场和客场表现</h3>
    <div className="lc-venues">{venues.map(({ label, stats }) => <div key={label}>
      <strong>{label} · {stats ? `胜率 ${stats.rate.toFixed(1)}%` : '暂无可用战绩'}</strong>
      {stats && <span>{stats.played} 场 · {stats.won} 胜 {stats.drawn} 平 {stats.lost} 负</span>}
    </div>)}</div>
    <p>{comparison()}</p>
    <p className="lc-help">胜率是该队本赛季在相应场地赢球的场次占比。对手不同，不能直接当作下一场的赢球概率。</p>
  </div>;
}
