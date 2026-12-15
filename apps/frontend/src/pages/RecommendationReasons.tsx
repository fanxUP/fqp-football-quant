import { recommendationReading } from './recommendationEvidence';
import { useEffect, useState } from 'react';
import { api } from '../core/apiClient';
import type { CalibrationBin, LiveRecommendation } from '../core/types';
import { modelNameLabel, optionLabel, playTypeLabel } from '../shared/constants';
import { formatExpectedReturn, formatMatchTime } from '../shared/utils';

const percent = (value: number) => (value * 100).toFixed(1) + '%';
const probability = (value: number) => Number.isFinite(value) && value >= 0 && value <= 1;

function historyText(bins: CalibrationBin[], value: number) {
  // The API groups equal numbers of predictions, not equal probability intervals.
  const distance = (bin: CalibrationBin) => Math.abs(Math.round(bin.pred_mean * 10000) - Math.round(value * 10000));
  const nearest = Math.min(...bins.map(distance));
  if (nearest > 500) return '没有平均概率相差 5 个百分点以内的历史组。';
  const matches = bins.filter(bin => distance(bin) === nearest);
  const count = matches.reduce((sum, bin) => sum + bin.count, 0);
  const average = (key: 'pred_mean' | 'actual_freq') =>
    matches.reduce((sum, bin) => sum + bin[key] * bin.count, 0) / count;
  const difference = Math.round(average('actual_freq') * 1000) - Math.round(average('pred_mean') * 1000);
  const comparison = difference === 0 ? '两者按显示精度相同。'
    : `这组的实际命中率比预测${difference < 0 ? '低' : '高'} ${(Math.abs(difference) / 10).toFixed(1)} 个百分点。`;
  return `最接近的 ${count} 条预测平均给出 ${percent(average('pred_mean'))}，实际命中 ${percent(average('actual_freq'))}。${comparison} 这组记录不能代表本场结果。`;
}

export default function RecommendationReasons({ options, alternatives = [], reviewOnly }: {
  options: LiveRecommendation[];
  alternatives?: LiveRecommendation[];
  reviewOnly?: string | null;
}) {
  const first = options[0];
  const model = first.model_name;
  const supported = first.play_type === 'spf' && !!model.trim();
  const [retry, setRetry] = useState(0);
  const [history, setHistory] = useState<CalibrationBin[] | 'error' | null>(null);

  useEffect(() => {
    if (!supported) return;
    let active = true;
    setHistory(null);
    void api.analysis.calibration({ model_name: model, n_bins: 10 }).then(data => {
      if (data.status !== 'ok' || data.model_name !== model || !Array.isArray(data.bins)
        || data.bins.some(bin => !probability(bin.pred_mean) || !probability(bin.actual_freq)
          || !Number.isSafeInteger(bin.count) || bin.count <= 0)) throw new Error('历史记录格式错误');
      if (active) setHistory(data.bins);
    }).catch(() => { if (active) setHistory('error'); });
    return () => { active = false; };
  }, [model, supported, retry]);

  const records = [...options, ...alternatives];
  const conflict = new Set(records.map(o => o.option_code)).size > 1;
  return <div className="rec-reasons">
    {options.map(o => {
      const threshold = 1 / o.sp_value;
      const gap = o.model_probability - threshold;
      const { positive, issue, title, reasons } = recommendationReading(o, conflict, reviewOnly);
      const outcome = o.option_name || optionLabel(o.play_type, o.option_code);
      const others = [...new Set(records.filter(r => r.option_code !== o.option_code)
        .map(r => r.option_name || optionLabel(r.play_type, r.option_code)))];
      return <section key={o.prediction_id + ':' + o.option_code}>
        <h3>{playTypeLabel(o.play_type)} · {outcome} · 记录赔率 {o.sp_value.toFixed(2)}</h3>
        <div className={reasons.length ? 'rec-review' : 'rec-reading'}>
          <strong>{title}</strong>
          {reviewOnly && <div>{reviewOnly}</div>}
          {issue && <div>{issue}</div>}
        </div>
        <dl>
          <dt>{positive ? '支持理由' : '为何放弃'}</dt>
          <dd>{modelNameLabel(model)} 估计命中 {percent(o.model_probability)}，按这份赔率，长期保本需要约 {percent(threshold)}。
            {!positive && '模型估计未超过保本线，或预期回报率不为正。'}</dd>
          <dt>主要风险</dt>
          <dd>
            {conflict && <div>同场还有预测选了{others.slice(0, 3).join('、')}{others.length > 3 ? '等结果' : ''}，最多只能命中一种。</div>}
            模型估计有 {percent(1 - o.model_probability)} 的可能猜错。{o.model_probability < 0.5 && '未命中的可能性也更大。'}
            {o.market_probability <= 0 && '缺少市场概率，无法对照。'}
            {o.confidence === null && '没有模型信心数据。'}
          </dd>
          <dt>需要核实</dt>
          <dd>{reviewOnly ? '先放弃沿用这条记录，等最新推荐和赔率核实后再看。'
            : !positive ? '当前赔率下已经没有预期收益，不采用这条预测。'
            : issue ? '暂不采用这条预测。请核对缺项，等资料补齐并重新预测后再看。'
            : <>按这份预测，赔率约为 {(1 / o.model_probability).toFixed(3)} 时刚好保本。赔率再低就放弃。若临场阵容有变，先重新核对预测。</>}</dd>
          <dt>以往表现</dt>
          <dd>{!supported ? '暂无同模型、同玩法的历史对照。'
            : history === 'error' ? <>历史记录读取失败。<button type="button" className="fqp-btn fqp-btn-sm" onClick={() => setRetry(n => n + 1)}>重试历史对照</button></>
            : history === null ? '正在读取历史记录…'
            : history.length === 0 ? '历史样本不足，暂时无法比较。'
            : historyText(history, o.model_probability)}</dd>
        </dl>
        <div className="rec-metrics">
          <p>预测于 {formatMatchTime(o.predict_time)} · 赔率取自 {formatMatchTime(o.odds_snapshot_time)}（北京时间）</p>
          {!issue && <p>预测所用资料完整度 {o.data_completeness} 分。此分数不代表命中概率。</p>}
          <p>{o.market_probability > 0 ? `市场估计的命中概率为 ${percent(o.market_probability)}。` : '市场估计未知。'}
            模型估算的长期预期回报率为 {formatExpectedReturn(o.ev)}。
            {positive && `如果模型高估了约 ${(gap * 100).toFixed(2)} 个百分点，预期收益就会降到零。`}</p>
        </div>
        {!reviewOnly && !issue && positive && <a className="fqp-btn fqp-btn-secondary"
          href={`#/betting?tab=bet-slip&prediction=${o.prediction_id}`}>去模拟选号核对赔率</a>}
      </section>;
    })}
    {conflict && <div className="rec-review">
      <strong>不同预测和记录时间</strong>
      <ul>{records.map(o => <li key={o.prediction_id + ':' + o.option_code}>
        {o.option_name || optionLabel(o.play_type, o.option_code)} · {modelNameLabel(o.model_name)} 估计 {percent(o.model_probability)} · {formatMatchTime(o.predict_time)}
      </li>)}</ul>
      只比较已读取的同场、同玩法、同盘口记录，包含搜索时隐藏的模型。不同时间或模型的概率不能相加。
    </div>}
    <p className="be-note"><a href={`#/matches/${first.match_id}`}>核对本场资料和阵容</a> · 比赛详情里的最新存档可能晚于这次预测。</p>
    {supported && <details className="be-note"><summary>历史对照怎么算？</summary>历史对照取该模型最近最多 2,000 条已结算胜平负选项预测，按预测概率分成 10 组，再选平均概率最接近且相差不超过 5 个百分点的组。同场可计多条，命中率不能直接换算为收益。</details>}
  </div>;
}
