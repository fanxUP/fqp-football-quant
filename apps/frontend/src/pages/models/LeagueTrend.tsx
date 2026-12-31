import { trendHistory, type validatedMatches } from './trendHistory';
import RepeatedErrors from './RepeatedErrors';
import type { Match } from './forecastEvidence';
import MatchForecast from './MatchForecast';
import { useLanguage } from '../../app/LanguageContext';
import type { EvalModelSummary } from '../../core/types';

type Trend = NonNullable<EvalModelSummary['paired_trend']>;

function RecentMatches({ ordered, history }: { history: Match[]; ordered: ReturnType<typeof validatedMatches> }) {
  const { translate } = useLanguage();
  if (!ordered) return null;
  return <details className="model-recent-matches">
    <summary>{translate('查看近期比赛')} · {ordered.filter(m => m.gap > 0).length}/{ordered.length} {translate('场误差高于市场')}</summary>
    <p>{translate('按模型比市场多出的误差排序。误差越小越好，猜对胜负也可能比市场偏得更远。')}</p>
    {ordered.map(match => <div key={match.match_id}>
      <a href={`#/war-room/${match.match_id}`}>
        {match.home?.trim() && match.away?.trim()
          ? `${match.home.trim()} vs ${match.away.trim()}`
          : `${translate('查看本场详情')} #${match.match_id}`}
      </a>
      <div>{match.date} · {translate(match.result === '3' ? '赛果为主胜' : match.result === '1' ? '赛果为平局' : '赛果为客胜')}</div>
      <span>{translate('模型')} {match.model.toFixed(4)} · {translate('市场')} {match.market.toFixed(4)} ({match.gap > 0 ? '+' : ''}{match.gap.toFixed(4)})</span>
      <MatchForecast match={match} history={history} />
    </div>)}
  </details>;
}

export default function LeagueTrend({ trend }: { trend: Trend }) {
  const { translate } = useLanguage();
  const { rows, matches, previous, history } = trendHistory(trend);
  if (!rows.length) return null;
  return <>
    <RepeatedErrors matches={matches} trend={trend} previous={previous} />
    <details className="model-league-trend">
      <summary>{translate('哪些联赛影响了相对表现？')}</summary>
      <p>{translate('先列出拖累整体表现的联赛。数字表示对模型相对市场优势的影响，已计入场次变化。')}</p>
      {rows.map(row => {
        const { league, previous_count: before, recent_count: after, impact } = row;
        const change = before && after && league !== null
          ? Number(((row.previous_gap! / before) - (row.recent_gap! / after)).toFixed(4)) : null;
        return <div key={JSON.stringify(league)}>
          <strong>{league ?? translate('联赛未知')}</strong>
          <span>{translate(impact < 0 ? '拖累' : impact > 0 ? '改善' : '持平')}
            {impact !== 0 && ' ' + Math.abs(impact).toFixed(4)}</span>
          <small>{before} → {after} {translate('场')} · {translate(
            !before ? '只在最近 20 场出现' : !after ? '只在前 20 场出现' :
            change === null ? '无法区分联赛' : change > 0 ? '场均相对表现变好' :
            change < 0 ? '场均相对表现变差' : '场均相对表现持平')}
          </small>
          <RecentMatches ordered={row.matches} history={history} />
        </div>;
      })}
      <p>{translate('联赛占比和对手难度也会变化，不能据此断定模型在某个联赛退步。')}</p>
    </details>
  </>;
}
