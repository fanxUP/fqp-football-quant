import './SimilarForecasts.css';
import { useState } from 'react';
import { favorite, options, outcomeLabels, percent, type Match } from './forecastEvidence';

export type ForecastTarget = Pick<Match, 'match_id' | 'date' | 'model_vector'>;
export function similarForecasts(match: ForecastTarget, history: Match[]) {
  const model = match.model_vector;
  const pick = favorite(model);
  if (!model || !pick) return { earlier: [], similar: [] };
  const earlier = history.filter(row => row.date < match.date && row.match_id !== match.match_id);
  const similar = earlier.filter(({ model_vector: v }) => v && favorite(v) === pick &&
    options.every(code => Math.abs(v[code] - model[code]) <= .05 + Number.EPSILON))
    .sort((a, b) => b.date.localeCompare(a.date) || b.match_id - a.match_id);
  return { earlier, similar };
}

export default function SimilarForecasts({ match, history, en }: {
  match: ForecastTarget; history: Match[]; en: boolean;
}) {
  const [open, setOpen] = useState(false);
  const model = match.model_vector;
  const pick = favorite(model);
  if (!model || !pick) return <p>{en ? 'No comparison for joint favorites.' : '本场首选并列，不比较历史命中情况。'}</p>;
  const labels = outcomeLabels(en);
  const { earlier, similar } = similarForecasts(match, history);
  const count = similar.length;
  const hits = similar.filter(row => row.result === pick).length;
  const scope = en
    ? `Of the latest ${history.length} matches with market forecasts, ${earlier.length} were on earlier dates. Same model, same single favorite, and all three probabilities within 5 percentage points across leagues.`
    : `最近 ${history.length} 场有市场对照的比赛中，有 ${earlier.length} 场日期更早。不限联赛，只看同一模型同样单独看好${labels[pick]}、胜平负三项概率各相差不超过 5 个百分点的比赛。`;
  if (!count) return <p>{en ? 'No similar earlier forecasts. ' : '未找到更早的相似预测。'}{scope}</p>;
  return <details className="similar-forecasts" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>{en ? `Similar earlier forecasts · ${hits} of ${count} correct`
      : `过去有 ${count} 场预测相似，猜对 ${hits} 场`}{count >= 10 && `（${percent(hits / count)}）`}</summary>
    <p>{scope}</p>
    <p>{count < 10 && (en ? 'Fewer than 10 matches. ' : '相似比赛不足 10 场，只看场数。')}
      {en ? 'Past results cannot predict the next match.' : '历史表现不能保证下一场也一样。'}</p>
    {open && similar.map(row => <div key={row.match_id}>
      <a href={`#/war-room/${row.match_id}`}>{row.home?.trim() && row.away?.trim()
        ? `${row.home.trim()} vs ${row.away.trim()}` : `#${row.match_id}`}</a>
      <div>{row.date} · {row.result === pick ? (en ? 'Correct' : '猜对') : (en ? 'Missed' : '猜错')} · {en ? 'Result' : '赛果'} {labels[row.result]}</div>
      <div>{options.map(code => labels[code] + ' ' + percent(row.model_vector![code])).join(' · ')}</div>
    </div>)}
  </details>;
}
