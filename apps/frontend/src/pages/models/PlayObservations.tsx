import { useState } from 'react';
import { useLanguage } from '../../app/LanguageContext';
import type { ModelPerformanceHistory } from '../../core/types';
import { modelNameLabel, playTypeLabel } from '../../shared/constants';
import { pickCounts } from '../../visualization/model/pickCounts';
import './PlayObservations.css';

export interface HistorySource {
  history?: ModelPerformanceHistory;
  error?: boolean;
  retry: () => void;
}

const plays = ['spf', 'rqspf', 'zjq', 'bf', 'bqc'];

export default function PlayObservations({ history, error, retry }: HistorySource) {
  const { language, translate } = useLanguage();
  const en = language === 'en';
  const [selected, setSelected] = useState('');
  if (error || (history && (history.status !== 'ok' || !Array.isArray(history.samples)))) {
    return <div role="alert">{en ? 'Could not load match results. ' : '逐场结果加载失败。'}
      <button type="button" className="fqp-btn fqp-btn-secondary" onClick={retry}>{translate('重试')}</button></div>;
  }
  if (!history) return <p>{translate('加载中...')}</p>;

  const available = plays.filter(play => history.samples.some(s => s.play_type === play));
  if (!available.length) return <p>{en ? `No results by market in the last ${history.days} days.`
    : `近 ${history.days} 天暂无分玩法的逐场记录。`}</p>;
  const play = available.includes(selected) ? selected : available.find(code =>
    history.samples.some(s => s.play_type === code && s.total_samples >= 30)) ?? available[0];
  const samples = history.samples.filter(s => s.play_type === play);
  const rows = samples.map(sample => ({ name: sample.model_name, ...pickCounts(sample, history.window) }))
    .filter(row => row.hits !== null && row.total >= 30)
    .sort((a, b) => b.total - a.total || a.name.localeCompare(b.name));
  const small = rows.filter(row => row.total < 100).length;
  const excluded = samples.length - rows.length;
  return <section className="play-observations">
    <h3>{en ? 'How often did each model’s first choice match the result?' : '各模型最看好的结果，猜对了多少场？'}</h3>
    <p>{en ? `Last ${history.days} days. One top pre-match pick per model, match and market. Ties use the lowest option code.`
      : `近 ${history.days} 天，每个模型每场只看该玩法赛前概率最高的一项。并列时按选项代码顺序取第一项。`}</p>
    {history.stale && <strong>{en ? 'Showing the last completed update.' : '数据正在更新，当前显示上次完成的统计。'}</strong>}
    <label>{en ? 'Market' : '选择玩法'}
      <select value={play} onChange={event => setSelected(event.target.value)}>
        {available.map(code => <option value={code} key={code}>{translate(playTypeLabel(code))}</option>)}
      </select>
    </label>
    <div role="status">
      {rows.length > 0 && <p>{en ? `${rows.length} models, sorted by match count. ${small} have fewer than 100 matches. Results may fluctuate.`
        : `共 ${rows.length} 个模型，按场数从多到少排列。${small ? `其中 ${small} 个不足 100 场，命中率容易波动。` : ''}`}</p>}
      {excluded > 0 && <p>{en ? `${excluded} models omitted due to fewer than 30 matches or incomplete counts.`
        : `有 ${excluded} 个模型不足 30 场或命中记录不完整，暂不展示。`}</p>}
    </div>
    {rows.length > 0 && <>
      <p>{en ? 'Models may cover different matches. A higher hit rate alone does not establish superiority or profit.'
        : '各模型预测的比赛可能不同，命中率高不能证明模型更强，也不能说明能盈利。'}</p>
      <ul>{rows.map(({ name, hits, total, pair }) => hits !== null && <li key={name}>
        <strong>{translate(modelNameLabel(name))}</strong>
        <b>{(hits / total * 100).toFixed(1)}%</b>
        <span>{en ? `${hits} correct, ${total - hits} missed in ${total} matches` : `${total} 场中猜对 ${hits} 场，猜错 ${total - hits} 场`}
          {total < 100 && (en ? ' · Small sample' : ' · 不足 100 场')}</span>
        {pair && <span>{en ? `Correct picks in consecutive groups of ${history.window}: ${pair.previous} previously, ${pair.recent} most recently`
          : `前 ${history.window} 场猜对 ${pair.previous} 场，最近 ${history.window} 场猜对 ${pair.recent} 场`}</span>}
      </li>)}</ul>
    </>}
  </section>;
}
