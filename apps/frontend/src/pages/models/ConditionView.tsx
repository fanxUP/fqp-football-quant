import { useEffect, useState } from 'react';
import { useLanguage } from '../../app/LanguageContext';
import { api } from '../../core/apiClient';
import type { ConditionSegment } from '../../core/types';
import { modelNameLabel } from '../../shared/constants';
import { score } from './MatchComparison';
import './ConditionView.css';

const dimensions = { league: '联赛', odds_range: '市场主胜概率', confidence: '主胜信心分数' };
type Dimension = keyof typeof dimensions;

function group(row: ConditionSegment, en: boolean) {
  if (row.league_name) return row.league_name;
  const range = row.odds_range ?? row.confidence_range;
  if (!range || range.includes('未知')) return en ? 'Unknown' : '未知';
  return range.match(/\((.+)\)/)?.[1].replace('>70%', '≥70%').replace('-', '% – <') ?? range;
}

export default function ConditionView({ initialModel = '' }: { initialModel?: string }) {
  const { language, translate } = useLanguage();
  const en = language === 'en';
  const [dimension, setDimension] = useState<Dimension>('league');
  const [model, setModel] = useState(initialModel);
  const [retry, setRetry] = useState(0);
  const [rows, setRows] = useState<ConditionSegment[] | null>();
  useEffect(() => {
    let active = true;
    api.analysis.conditionPerformance(dimension).then(data => {
      if (!active) return;
      if (data.status !== 'ok' || data.dimension !== dimension) throw new Error();
      setRows(data.segments);
      setModel(previous => previous || data.segments.map(row => row.model_name).sort()[0] || '');
    }).catch(() => { if (active) setRows(null); });
    return () => { active = false; };
  }, [dimension, retry]);

  const names = [...new Set([model, ...(rows ?? []).map(row => row.model_name)].filter(Boolean))].sort();
  const selected = model;
  const groups = rows?.filter(row => row.model_name === selected) ?? [];
  function start(row: ConditionSegment) {
    const range = group(row, en);
    return range.startsWith('<') ? 0 : parseFloat(range.replace('≥', '')) || Infinity;
  }
  groups.sort((a, b) => dimension === 'league' ? b.n - a.n :
    start(a) - start(b));
  const eligible = groups.filter(row => row.n >= 100 && Number.isFinite(row.avg_brier)
    && !(row.odds_range ?? row.confidence_range)?.includes('未知')).sort((a,b) => a.avg_brier - b.avg_brier);
  const low = eligible[0], high = eligible[eligible.length - 1];
  const summary = eligible.length < 2
    ? (en ? 'Fewer than two known groups have 100 matches. Check the counts before comparing.' : '已知分组中，满 100 场的组不足两个，暂不比较高低。')
    : low.avg_brier === high.avg_brier
      ? (en ? 'All eligible groups have the same displayed error.' : '满 100 场的已知分组显示的误差相同。')
      : (en ? 'Groups with at least 100 matches' : '在满 100 场的已知分组中') + ' · ' +
        [low, high].map((row, i) => {
          const tied = eligible.filter(x => x.avg_brier === row.avg_brier);
          const label = i ? (en ? 'Highest error' : '误差最大') : (en ? 'Lowest error' : '误差最小');
          return label + ' ' + tied.map(x => group(x, en)).join('、') + ' (' + score(row.avg_brier) + ')';
        }).join(' · ');

  return <section className="match-comparison condition-view">
    <h3>{en ? 'Where did this model make larger errors?' : '这个模型在哪些比赛里误差更大？'}</h3>
    <div className="match-comparison-grid">
      <label>{translate('分组方式')}<select value={dimension} onChange={event => {
        setRows(undefined);
        setDimension(event.target.value as Dimension);
      }}>{Object.entries(dimensions).map(([key, label]) => <option key={key} value={key}>{translate(label)}</option>)}</select></label>
      {!!names.length && <label>{translate('模型')}<select value={selected} onChange={event => setModel(event.target.value)}>
        {names.map(name => <option value={name} key={name}>{translate(modelNameLabel(name))}</option>)}
      </select></label>}
    </div>
    {dimension === 'odds_range' && <p>{en ? 'Higher percentages mean the market favored a home win more strongly.' : '百分比越高，市场越看好主队获胜。主胜概率低时，平局和客胜都有可能。'}</p>}
    {dimension === 'confidence' && <p>{en ? 'The confidence score for the home option is separate from the probability of a home win.' : '信心分数表示模型对主胜选项的判断有多大把握，不能当作主胜概率。'}</p>}
    <p>{en ? 'Minimum matches per group' : '每组至少'} {dimension === 'league' ? 5 : 3} {en ? '' : '场才显示。'}</p>
    {rows === undefined ? <p>{translate('加载中...')}</p> : rows === null ?
      <div role="alert">{translate('诊断数据加载失败')} <button className="fqp-btn fqp-btn-secondary" type="button" onClick={() => { setRows(undefined); setRetry(v => v + 1); }}>{translate('重试')}</button></div>
      : !groups.length ? <p>{translate('当前分组没有足够记录')}</p> : <>
        <div role="status">{summary}</div>
        <p>{en ? 'Lower Brier means a smaller average error across win, draw and loss probabilities. Match difficulty varies. Use Model comparison for shared matches.' : '平均误差（Brier）越小，胜平负三项概率整体越接近实际赛果。各组比赛难度不同，不能据此认定模型更擅长某个联赛。要比较同一批比赛，请看“模型对比”。'}</p>
        <table><thead><tr><th>{translate(dimensions[dimension])}</th><th>{en ? 'Matches' : '场次'}</th><th>{en ? 'Avg. error' : '平均误差'}</th></tr></thead>
          <tbody>{groups.map(row => <tr key={group(row,en)}><th scope="row">{group(row,en)}</th><td>{row.n}</td><td>{score(row.avg_brier)}</td></tr>)}</tbody>
        </table>
        {groups.some(row => row.avg_logloss != null) && <details className="comparison-details">
          <summary>{en ? 'Log loss by league' : '查看各联赛的对数损失（Log Loss，越小越好）'}</summary>
          {groups.map(row => <p key={row.league_name}>{row.league_name} · {score(row.avg_logloss ?? null)}</p>)}
        </details>}
      </>}
  </section>;
}
