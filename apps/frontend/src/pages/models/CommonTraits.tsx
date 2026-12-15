import { favorite, outcomeLabels, percent, type Match } from './forecastEvidence';

export type LeagueMatch = Match & { league?: string | null };

// The parent verifies every forecast in the period before comparing traits.
export default function CommonTraits({ group, period, en }: {
  group: LeagueMatch[]; period: LeagueMatch[]; en: boolean;
}) {
  if (group.length < 2 || period.length !== 20) return null;
  return <details className="model-common-traits">
    <summary>{en ? 'What do these matches share?' : '这些比赛有什么共同点？'}</summary>
    <Traits group={group} period={period} en={en} />
  </details>;
}

export function ConfidentMissTraits({ misses, hits, en }: {
  misses: LeagueMatch[]; hits: LeagueMatch[]; en: boolean;
}) {
  if (!misses.length) return null;
  return <details className="model-common-traits">
    <summary>{en ? 'What stands out in confident misses?' : '有把握却猜错的比赛，有什么共同点？'}</summary>
    <p>{en ? `Top pick at 60% or above · ${misses.length} missed · ${hits.length} correct`
      : `首选概率至少 60% · 猜错 ${misses.length} 场 · 猜对 ${hits.length} 场`}</p>
    {misses.length >= 2 && hits.length >= 2
      ? <Traits group={misses} period={hits} en={en} confident />
      : <p>{en ? 'At least two matches in each group are needed to compare.'
        : '猜对和猜错各需至少 2 场，暂时无法比较。'}</p>}
  </details>;
}

function Traits({ group, period, en, confident = false }: {
  group: LeagueMatch[]; period: LeagueMatch[]; en: boolean; confident?: boolean;
}) {
  const labels = outcomeLabels(en);
  const traits: { label: string; count: number; overall: number }[] = [];

  function compare(read: (match: LeagueMatch) => string | null, describe: (value: string) => string) {
    const values = period.map(read);
    const subset = group.map(read);
    if (values.includes(null) || subset.includes(null)) return;
    for (const value of new Set(subset)) {
      if (!value) continue;
      const count = subset.filter(item => item === value).length;
      const overall = values.filter(item => item === value).length;
      if (count * 2 > group.length && count * period.length > overall * group.length) {
        traits.push({ label: describe(value), count, overall });
      }
    }
  }

  compare(match => match.league?.trim() || null, name => en ? `League · ${name}` : `来自${name}`);
  if (confident) compare(match => {
    const pick = favorite(match.model_vector);
    return pick ? labels[pick] : null;
  }, pick => en ? `Model favorite · ${pick}` : `模型首选${pick}`);
  compare(match => {
    if (!match.market_vector) return null;
    const pick = favorite(match.market_vector);
    return pick ? labels[pick] : (en ? 'Joint favorites' : '并列');
  }, pick => en ? `Market favorite · ${pick}` : `市场首选${pick}`);
  compare(match => {
    if (!match.market_vector) return null;
    const model = favorite(match.model_vector);
    const market = favorite(match.market_vector);
    if (!model || !market) return en ? 'At least one joint favorite' : '至少一方有并列首选';
    if (model === market) return en ? 'Same top pick' : '模型和市场首选相同';
    return en ? 'Different top picks' : '模型和市场首选不同';
  }, value => value);

  traits.sort((a, b) => (b.count - a.count) * period.length - (b.overall - a.overall) * group.length);
  const groupLabel = confident ? (en ? 'Missed' : '猜错组') : (en ? 'This group' : '这类比赛');
  const baselineLabel = confident ? (en ? 'Correct' : '猜对组') : (en ? 'All matches' : '同期全部');
  return <>
    {traits.length === 0 && <p>{en ? 'No standout pattern in the available comparisons.'
      : '可比较的特点里，未发现符合条件的共同点。'}</p>}
    {traits.map(({ label, count, overall }) => <div key={label}>
      <strong>{label}</strong>
      <span>{groupLabel} {count}/{group.length}（{percent(count / group.length)}）</span>
      <span>{baselineLabel} {overall}/{period.length}（{percent(overall / period.length)}）</span>
    </div>)}
    {confident ? <p>{en
      ? 'We compare leagues, both top picks and agreement. Only traits present in over half the misses and more common than among correct picks are shown. Small samples cannot establish cause.'
      : '比较联赛、双方各自的首选和首选是否一致。只列出猜错组中过半、且占比高于猜对组的特点。样本少，不能据此判断原因。'}</p>
      : <p>{en ? 'We compare league, market favorite and agreement. A trait must occur in over half this group and more often than in the full period. This small sample cannot show cause.'
      : '比较联赛、市场首选和双方首选是否一致。只列出这类比赛中超过一半具备、且比同期全部比赛更常见的特点。样本少，不能据此判断原因。'}</p>}
    {[...group, ...period].some(match => !match.league?.trim()) && <p>{en ? 'Incomplete league data. League comparison skipped.'
      : '联赛资料不全，已跳过联赛比较。'}</p>}
  </>;
}
