import { favorite, outcomeLabels, percent, type Match } from './forecastEvidence';

export type Miss = { match: Match; pick: Match['result']; probability: number };

export default function PickMisses({ misses, en }: { misses: Miss[]; en: boolean }) {
  if (!misses.length) return null;
  const labels = outcomeLabels(en);
  const ordered = [...misses].sort((a, b) => b.probability - a.probability
    || b.match.date.localeCompare(a.match.date) || b.match.match_id - a.match.match_id);
  const highest = percent(ordered[0].probability);

  return <details className="model-pick-misses">
    <summary>{en ? `Review missed picks (${misses.length}) · Highest forecast ${highest}`
      : `复盘猜错的 ${misses.length} 场 · 最高首选概率 ${highest}`}</summary>
    <p>{en ? 'Highest forecasts first. Forecast times may differ. The result alone cannot explain a miss.'
      : '按模型首选概率从高到低排列。双方预测时间可能不同，仅凭赛果无法判断猜错的原因。'}</p>
    {ordered.map(({ match, pick, probability }) => {
      const { result, model_vector: model, market_vector: market, match_id: id } = match;
      const top = favorite(market);
      const verdict = !top ? (en ? 'Joint market favorites' : '市场首选并列')
        : top === result ? (en ? 'Market correct' : '市场猜对')
        : top === pick ? (en ? 'Same pick, both wrong' : '首选相同，都猜错')
        : (en ? 'Different picks, both wrong' : '首选不同，都猜错');
      return <div key={id}>
        <a href={`#/war-room/${id}`}>{match.home?.trim() && match.away?.trim()
          ? `${match.home.trim()} vs ${match.away.trim()}` : `${en ? 'Match' : '比赛'} #${id}`}</a>
        <div>{match.date} · {en ? 'Result' : '实际赛果'} <strong>{labels[result]}</strong></div>
        <div>{en ? 'Model picked' : '模型首选'} {labels[pick]} {percent(probability)}</div>
        {market && <div>{verdict}{top && ` · ${labels[top]} ${percent(market[top])}`}</div>}
        {model && <div>{en ? `Chance of ${labels[result]} · Model` : `赛前${labels[result]}概率 · 模型`} {percent(model[result])}
          {market && <> · {en ? 'Market' : '市场'} {percent(market[result])}</>}</div>}
      </div>;
    })}
  </details>;
}
