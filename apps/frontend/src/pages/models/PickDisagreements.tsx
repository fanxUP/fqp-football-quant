import { favorite, outcomeLabels, percent } from './forecastEvidence';
import type { LeagueMatch } from './CommonTraits';

// Only called with complete, verified periods. Include matches with smaller model errors too.
function summarize(matches: LeagueMatch[]) {
  let tied = 0;
  const games = matches.flatMap(match => {
    const model = favorite(match.model_vector);
    const market = favorite(match.market_vector);
    if (!model || !market) {
      tied++;
      return [];
    }
    return model === market ? [] : [{ match, model, market }];
  }).sort((a, b) => b.match.date.localeCompare(a.match.date) || b.match.match_id - a.match.match_id);
  const modelHits = games.filter(g => g.model === g.match.result).length;
  const marketHits = games.filter(g => g.market === g.match.result).length;
  return { games, tied, same: matches.length - games.length - tied, modelHits, marketHits };
}

export default function PickDisagreements({ recent, previous, en }: {
  recent: LeagueMatch[]; previous: LeagueMatch[]; en: boolean;
}) {
  const labels = outcomeLabels(en);
  const latest = summarize(recent);

  function period(title: string, { games, tied, same, modelHits, marketHits }: ReturnType<typeof summarize>) {
    const missed = games.length - modelHits - marketHits;
    return <section>
      <strong>{title} · {en ? `${games.length} different picks` : `${games.length} 场首选不同`}</strong>
      <div>{en ? `Same pick in ${same} · Ties excluded in ${tied}` : `首选相同 ${same} 场 · 并列未计 ${tied} 场`}</div>
      {games.length > 0 && <>
        <p>{en ? `Model correct ${modelHits} · Market correct ${marketHits} · Both wrong ${missed}`
          : `模型猜对 ${modelHits} 场 · 市场猜对 ${marketHits} 场 · 都猜错 ${missed} 场`}</p>
        <details>
          <summary>{en ? 'Check the results' : '逐场核对赛果'}</summary>
          {games.map(({ match, model, market }) => <div key={match.match_id}>
            <a href={`#/war-room/${match.match_id}`}>{match.home?.trim() && match.away?.trim()
              ? `${match.home.trim()} vs ${match.away.trim()}` : `${en ? 'Match' : '比赛'} #${match.match_id}`}</a>
            <div>{match.date} · {en ? 'Result' : '赛果'} {labels[match.result]}</div>
            <div>{en ? 'Model' : '模型'} {labels[model]} {percent(match.model_vector![model])}
              {' · '}{en ? 'Market' : '市场'} {labels[market]} {percent(match.market_vector![market])}</div>
          </div>)}
        </details>
      </>}
    </section>;
  }

  return <details className="model-disagreements">
    <summary>{en ? 'Who got more right when picks differed?' : '模型和市场首选不同时，谁猜对得更多？'}</summary>
    <p>{en ? 'The top pick is the most likely outcome. We skip ties on either side.'
      : '首选是主胜、平局、客胜中概率最高的一项。任一方有并列首选，该场就跳过。'}</p>
    {period(en ? 'Latest 20' : '最近 20 场', latest)}
    {previous.length > 0 && period(en ? 'Previous 20' : '前 20 场', summarize(previous))}
    <p>{en ? 'Small samples. Correct picks alone cannot establish probability accuracy or profitability.'
      : '场数少，猜对得多也不能说明概率估得更准，或能盈利。'}</p>
  </details>;
}
