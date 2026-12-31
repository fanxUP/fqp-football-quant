import { origin, originLabel } from '../shared/modelOrigin';
import type { MatchDetailScores, Prediction } from '../core/types';
import { percent } from '../features/command-center/presentation';
import { optionLabel, modelNameLabel } from '../shared/constants';
import { formatMatchTime } from '../shared/utils';

const labelsSpf = ['主胜', '平', '主负'];

export function predictionBatch(rows: Prediction[], kickoff: string) {
  const start = formatMatchTime(kickoff);
  const candidates = rows.filter(row => {
    const time = formatMatchTime(row.predict_time);
    return row.play_type === 'spf' && time !== '—' && start !== '—' && time < start;
  });
  const latest = candidates.reduce((time, row) => {
    const next = formatMatchTime(row.predict_time);
    return next > time ? next : time;
  }, '');
  const batch = candidates.filter(row => formatMatchTime(row.predict_time) === latest);
  const labels = labelsSpf;
  const summaries = [...new Set(batch.map(r => r.model_name))].map(name => {
    const model = batch.filter(r => r.model_name === name);
    const values = labels.map(label => model.find(r => optionLabel('spf', r.option_code) === label)?.model_probability);
    if (new Set(model.map(row => row.predict_time)).size !== 1 || !name?.trim() || model.length !== 3 || values.some(v => percent(v) === '—') ||
        Math.abs(values.reduce<number>((sum, v) => sum + v!, 0) - 1) > 0.005)
      return { name, values, leaders: [] as string[] };
    const highest = Math.max(...values as number[]);
    const leaders = labels.filter((_, i) => values[i] === highest);
    return { name, values, leaders };
  });
  return { batch, summaries, latest };
}

export function modelReading({ summaries, latest, batch }: ReturnType<typeof predictionBatch>) {
  if (!latest) return '本页未找到可核实的赛前胜平负预测。';
  if (batch.every(row => origin(row) === 'baseline'))
    return '胜平负仅有市场基线，概率来自预测时的赔率，没有独立判断。';
  if (!batch.every(row => origin(row) === 'independent'))
    return '本批胜平负含非独立或来源待核的记录，请逐项核对来源。';
  const counts = labelsSpf.map(label => summaries.filter(s => s.leaders.length === 1 && s.leaders[0] === label).length);
  const choices = counts.flatMap((n, i) => n ? [n + ' 个看好' + ['主胜', '平局', '客胜'][i]] : []);
  const tied = summaries.filter(s => s.leaders.length > 1).length;
  const invalid = summaries.filter(s => !s.leaders.length).length;
  const parts = [
    choices.length > 1 ? '模型有分歧' : choices.length && tied ? '部分模型有明确倾向' :
      choices.length && summaries.length - invalid > 1 ? '模型倾向相同' :
      choices.length ? '仅 1 个模型可比较' : '没有明确倾向',
    ...choices,
    tied && tied + ' 个模型有并列结果',
    invalid && invalid + ' 组数据异常或不全，未计入',
  ];
  return parts.filter(Boolean).join('，') + '。';
}

export function PredictionComparison({ analysis, scores, confirmed }: {
  analysis: ReturnType<typeof predictionBatch>; scores?: MatchDetailScores | null; confirmed: boolean;
}) {
  const { latest, batch } = analysis;
  const labels = labelsSpf;
  if (!latest) return <p>本页没有可确认在开赛前生成的胜平负预测。</p>;
  const home = scores?.ft_home;
  const away = scores?.ft_away;
  const result = confirmed && home != null && away != null && Number.isInteger(home) && Number.isInteger(away) && home >= 0 && away >= 0
    ? home > away ? '主胜' : home === away ? '平' : '主负' : null;
  const summaries = analysis.summaries.map(({ name, values, leaders }) => {
    if (!leaders.length) return <p key={name}>{modelNameLabel(name) || '未知模型'} · 三项概率不全或合计异常，无法比较。</p>;
    return <div key={name}>
      <strong>{originLabel(batch.filter(r => r.model_name === name))} · {modelNameLabel(name)} · {leaders.join('、')}{leaders.length > 1 ? '并列' : ''}概率最高</strong>
      <p>{labels.map((label, i) => label + ' ' + percent(values[i])).join(' · ')}</p>
      {result && <p>实际为{result}，模型赛前给出的概率为 {percent(values[labels.indexOf(result)])}。</p>}
    </div>;
  });
  const comparisons = batch.flatMap(row => {
    if (origin(row) !== 'independent' || !analysis.summaries.some(s => s.name === row.model_name && s.leaders.length)) return [];
    const model = row.model_probability;
    const market = row.market_probability;
    if (model == null || market == null ||
        percent(model) === '—' || percent(market) === '—') return [];
    return [{ row, model, market, gap: (model - market) * 100 }];
  });
  const top = comparisons.sort((a, b) => Math.abs(b.gap) - Math.abs(a.gap))[0];
  return <section className="match-comparison">
    <h3>赛前模型怎么看？</h3>
    <span className="be-note">本页最近一次赛前胜平负预测 · 北京时间 {latest} · 主负即客队获胜</span>
    {summaries}
    {top && <p>与当时市场相差最大的是{optionLabel('spf', top.row.option_code)}。{modelNameLabel(top.row.model_name)} 估计为 {percent(top.model)}，市场为 {percent(top.market)}，{Math.abs(top.gap) < 0.05
      ? '两者接近' : `模型比市场${top.gap > 0 ? '高' : '低'} ${Math.abs(top.gap).toFixed(1)} 个百分点`}。</p>}
    <span className="be-note">概率最高也可能落空。单场结果无法判断模型长期表现。</span>
  </section>;
}
