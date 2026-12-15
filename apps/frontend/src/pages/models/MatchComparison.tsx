import { useState } from 'react';
import { useLanguage } from '../../app/LanguageContext';
import type { ModelCompareData, ModelComparePair } from '../../core/types';
import { modelNameLabel } from '../../shared/constants';
import './MatchComparison.css';

export function score(value: number | null) {
  return value != null && Number.isFinite(value) ? value.toFixed(4) : '—';
}

function PairReading({ pair, reversed, first, second }: {
  pair: ModelComparePair; reversed: boolean; first: string; second: string;
}) {
  const en = useLanguage().language === 'en';
  const { matches, first_lower, second_lower, gap_ci } = pair;
  const [x, y] = reversed ? [second_lower, first_lower] : [first_lower, second_lower];
  const counts = x !== undefined && y !== undefined && Number.isInteger(x) && Number.isInteger(y)
    && x >= 0 && y >= 0 && x + y <= matches;
  const [a, b] = reversed ? [pair.second_brier, pair.first_brier] : [pair.first_brier, pair.second_brier];
  const gap = Number(score(a)) - Number(score(b));
  const ci = matches >= 100 && gap_ci?.length === 2 && gap_ci.every(Number.isFinite)
    && gap_ci[0] <= gap_ci[1] ? (reversed ? [-gap_ci[1], -gap_ci[0]] : gap_ci) : null;
  const valid = ci && Math.abs((ci[0] + ci[1]) / 2 - gap) <= .000101;
  const clear = valid && ((gap < 0 && ci[1] < 0) || (gap > 0 && ci[0] > 0));
  return <>
    {counts && <p>{en
      ? `Lower error per match — ${first} on ${x}, ${second} on ${y}, tied on ${matches - x - y}.`
      : `逐场看，${first}有 ${x} 场误差更小，${second}有 ${y} 场误差更小，另有 ${matches - x - y} 场持平。`}</p>}
    {counts && gap * (x - y) > 0 && <p>{en
      ? 'The model with lower average error led less often. The size of each difference also matters.'
      : '平均误差更小的模型，逐场领先的次数反而更少。平均值还受每场相差多少影响。'}</p>}
    <p>{matches < 100 ? (en ? 'Fewer than 100 matches. Treat as preliminary.' : '不足 100 场，结果容易波动。')
      : !valid ? (en ? 'Uncertainty data unavailable. Only compare the sample averages.' : '缺少可核对的波动范围，只能比较这批比赛的平均分。')
      : clear ? (en ? 'The estimated range excludes zero, supporting a difference in average error.' : '估算的差距范围不含零，有一定证据表明两者平均误差有差别。')
      : (en ? 'The difference is inconclusive. Neither model has a clear lead.' : '目前还难以判断哪个模型有稳定优势。')}</p>
    <details className="comparison-details">
      <summary>{en ? 'How to read the comparison' : '怎么看这些数字？'}</summary>
      {valid && <p>{en
        ? `Model A minus Model B, approximate 95% confidence interval using paired errors before rounding: ${ci[0].toFixed(6)} to ${ci[1].toFixed(6)}. Negative favors A, positive favors B.`
        : `模型一减模型二，用每场原始误差之差估算的 95% 置信区间为 ${ci[0].toFixed(6)} 至 ${ci[1].toFixed(6)}。负数代表模型一误差更小，正数代表模型二误差更小。`}</p>}
      <p>{en ? 'Lower Brier scores mean smaller probability errors. The displayed gap uses rounded averages. These results cannot establish lasting advantage or profitability.'
        : '平均误差用 Brier 分数衡量，越小越好。页面差值按显示的平均分计算。逐场比较使用原始评分。结果不能证明长期优势或盈利能力。'}</p>
    </details>
  </>;
}

export default function MatchComparison({ data }: { data: ModelCompareData }) {
  const { language, translate } = useLanguage();
  const en = language === 'en';
  const [selection, setSelection] = useState(['', '']);
  const names = data.models.map(m => m.name).sort();
  const label = (name: string) => translate(modelNameLabel(name));
  if (names.length < 2) return <p>{en ? 'At least two evaluated models are needed.' : '至少需要两个有评估记录的模型才能对比。'}</p>;

  // Start with the largest overlap, independent of backtest returns.
  const pairs = data.pairs;
  const largest = pairs?.reduce((a, b) => b.matches > a.matches ? b : a, pairs[0]);
  const first = names.includes(selection[0]) ? selection[0] : largest?.first_model ?? names[0];
  const second = names.includes(selection[1]) && selection[1] !== first ? selection[1]
    : largest?.first_model === first ? largest.second_model : names.find(name => name !== first)!;
  const pair = pairs?.find(p => (p.first_model === first && p.second_model === second)
    || (p.first_model === second && p.second_model === first));
  const [a, b] = !pair ? [null, null] : pair.first_model === first
    ? [pair.first_brier, pair.second_brier] : [pair.second_brier, pair.first_brier];
  const comparable = pair && Number.isInteger(pair.matches) && pair.matches > 0
    && [a, b].every(n => n != null && Number.isFinite(n) && n >= 0 && n <= 2);
  const gap = comparable ? Number(score(a)) - Number(score(b)) : 0;
  const winner = gap ? label(gap < 0 ? first : second) : '';
  return <section className="match-comparison">
    <h3>{en ? 'Which model was closer on the same matches?' : '同一批比赛，谁给出的概率更准？'}</h3>
    <p>{en ? 'Win, draw or loss only. Each model contributes its last eligible pre-match score per settled match. Prediction times may differ.' : '只看双方都预测过、已有赛果的胜平负比赛。每场各取最后一条有效赛前评分，预测时间可能不同。'}</p>
    <div className="match-comparison-grid">
      {[first, second].map((name, i) => <label key={i}>
        {i === 0 ? (en ? 'Model A' : '模型一') : (en ? 'Model B' : '模型二')}
        <select value={name} onChange={event => {
          const next = event.target.value;
          const other = i ? first : second;
          const retained = next === other ? name : other;
          setSelection(i ? [retained, next] : [next, retained]);
        }}>
          {names.map(n => <option key={n} value={n}>{label(n)}</option>)}
        </select>
        {comparable && <span>{en ? 'Average error' : '平均误差'} <b>{score(i ? b : a)}</b></span>}
      </label>)}
    </div>
    <div role="status">
      {!pairs ? (en ? 'Shared match data unavailable.' : '暂时无法获取共同比赛数据。')
        : !pair?.matches ? (en ? 'No shared matches yet.' : '这两个模型还没有可共同评估的比赛。')
        : !comparable ? (en ? 'Incomplete scores.' : '评分不完整，暂时无法比较。')
        : <>
          <strong>{en ? `Across ${pair.matches} shared matches, ` : `共同评估 ${pair.matches} 场，`}
            {winner ? (en ? `${winner} had lower average error by ${score(Math.abs(gap))}.` : `${winner}的平均误差更小，低了 ${score(Math.abs(gap))}。`)
              : (en ? 'average errors were equal to four decimal places.' : '平均误差相同（保留四位小数）。')}</strong>
          <PairReading pair={pair} reversed={first !== pair.first_model} first={label(first)} second={label(second)} />
        </>}
    </div>
  </section>;
}
