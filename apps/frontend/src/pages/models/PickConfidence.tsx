import { ConfidentMissTraits, type LeagueMatch } from './CommonTraits';
import PickMisses, { type Miss } from './PickMisses';
import { favorite, percent } from './forecastEvidence';

function compareRates(rates: number[], en: boolean) {
  if (rates.length < 2) return en ? 'Too few groups to compare.' : '有数据的组不足两组，暂时无法比较。';
  const changes = rates.slice(1).map((rate, i) => rate - rates[i]);
  if (changes.every(d => d > 0)) return en ? 'In this sample, higher confidence groups had higher hit rates.'
    : '这批比赛里，首选概率越高的组，猜对的比例越高。';
  if (changes.every(d => d < 0)) return en ? 'In this sample, higher confidence groups had lower hit rates.'
    : '这批比赛里，首选概率越高的组，猜对的比例反而越低。';
  if (changes.every(d => d === 0)) return en ? 'The groups had the same hit rate.' : '这批比赛里，各组猜对的比例相同。';
  return en ? 'Hit rates did not consistently rise with confidence.' : '这批比赛里，猜对的比例没有随首选概率一直上升。';
}

// Use one top pick per verified match, independent of the market's choice.
export default function PickConfidence({ matches, en }: { matches: LeagueMatch[]; en: boolean }) {
  const labels = en ? ['Below 50%', '50% to below 60%', '60% or more'] : ['低于 50%', '50% 至不足 60%', '60% 及以上'];
  const groups = labels.map(label => ({ label, count: 0, hits: 0, sum: 0 }));
  const misses: Miss[] = [];
  const confidentHits: LeagueMatch[] = [];
  const confidentMisses: LeagueMatch[] = [];
  let tied = 0;
  for (const match of matches) {
    const pick = favorite(match.model_vector);
    if (!pick || !match.model_vector) {
      tied++;
      continue;
    }
    const p = match.model_vector[pick];
    const confident = p >= .6;
    const group = groups[confident ? 2 : p < .5 ? 0 : 1];
    if (confident) (match.result === pick ? confidentHits : confidentMisses).push(match);
    group.count++;
    group.sum += p;
    if (match.result === pick) group.hits++;
    else misses.push({ match, pick, probability: p });
  }
  const populated = groups.filter(g => g.count > 0);
  return <details className="model-confidence">
    <summary>{en ? 'Were more confident picks more accurate?' : '模型越有信心，真的越准吗？'}</summary>
    <strong>{compareRates(populated.map(g => g.hits / g.count), en)}</strong>
    <p>{en ? `Latest ${matches.length} paired matches. Only the most likely result counts. Tied model picks excluded: ${tied}.`
      : `最近 ${matches.length} 场双方都有记录的比赛，每场只看模型认为最可能的结果。模型首选并列的 ${tied} 场未计入。`}</p>
    {populated.map(({ label, count, hits, sum }) => <div key={label}>
      <strong>{label}</strong>
      <span>{en ? 'Average forecast' : '平均预测'} {percent(sum / count)}</span>
      <span>{en ? 'Correct' : '实际猜对'} {hits}/{count}（{percent(hits / count)}）</span>
    </div>)}
    <p>{en ? 'Only groups with matches are shown. A few results can change the pattern. This does not measure profit.'
      : '只列有比赛的组。场数少，几场赛果就可能改变结论。这里不衡量盈亏。'}</p>
    <ConfidentMissTraits hits={confidentHits} misses={confidentMisses} en={en} />
    <PickMisses misses={misses} en={en} />
  </details>;
}
