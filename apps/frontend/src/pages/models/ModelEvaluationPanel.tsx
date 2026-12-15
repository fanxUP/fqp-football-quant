import LeagueTrend from './LeagueTrend';
import { useLanguage } from '../../app/LanguageContext';
import { pickCounts } from '../../visualization/model/pickCounts';
import type { EvalModelSummary, ModelPerformanceHistory, ModelPerformanceSample } from '../../core/types';
import Card from '../../shared/components/Card';
import { modelNameLabel } from '../../shared/constants';

interface ModelEvaluationPanelProps {
  models: EvalModelSummary[];
  history?: ModelPerformanceHistory;
  days?: number;
  historyLoading?: boolean;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
}

function signed(value: number | null) {
  if (value == null) return '—';
  return `${value >= 0 ? '+' : ''}${value.toFixed(4)}`;
}

function StatusText({ model }: { model: EvalModelSummary }) {
  const { translate } = useLanguage();
  const label = model.is_publishable ? '正式评估' : model.sample_status === 'preliminary' ? '初步观察' : '仅观察';
  return <span className={`model-evaluation-status is-${model.sample_status}`}>{translate(label)}</span>;
}

function comparison(model: EvalModelSummary) {
  if (model.model_name === 'market_baseline') return '市场参照';
  if (!model.is_publishable || model.n < 100) return '样本不足，先观察';
  const { brier_improvement_ci_low: low, brier_improvement_ci_high: high } = model;
  if (!Number.isSafeInteger(model.paired_market_samples) || model.paired_market_samples <= 0 ||
      model.paired_market_samples > model.n || !Number.isFinite(model.brier_improvement_vs_market) ||
      !Number.isFinite(low) || !Number.isFinite(high) ||
      low == null || high == null || low > high) return '缺少可比数据';
  if (model.paired_market_samples < 100) return '可比较场次不足';
  if (low > 0) return '模型误差更小';
  if (high < 0) return '市场误差更小';
  return '差异尚不明确';
}

function ComparisonOverview({ models }: { models: EvalModelSummary[] }) {
  const { translate } = useLanguage();
  const verdicts = models.filter(model => model.model_name !== 'market_baseline').map(comparison);
  if (!verdicts.length) return <p className="model-reading-note">{translate('目前只有市场参照，暂无模型可比较。')}</p>;
  const better = verdicts.filter(value => value === '模型误差更小').length;
  const worse = verdicts.filter(value => value === '市场误差更小').length;
  return <section className="model-comparison-overview">
    <h3>{translate('同场比较，谁给的胜平负概率更准？')}</h3>
    <dl>
      <div><dt>{translate('模型更准')}</dt><dd>{better}</dd></div>
      <div><dt>{translate('市场更准')}</dt><dd>{worse}</dd></div>
      <div><dt>{translate('暂难判断')}</dt><dd>{verdicts.length - better - worse}</dd></div>
    </dl>
    <p>{translate('数字为模型个数。每个模型只和市场比，覆盖的比赛可能不同。')}</p>
  </section>;
}

function MetricsTable({ models, label }: { models: EvalModelSummary[]; label: string }) {
  const { translate } = useLanguage();
  return (
    <div className="model-metrics-table-wrap">
      <table className="model-metrics-table" aria-label={label}>
        <thead><tr>
          <th scope="col">{translate('模型')}</th>
          <th scope="col">{translate('与市场相比')}</th>
          <th scope="col">{translate('可比较场次')}</th>
          <th scope="col">{translate('独立比赛')}</th>
          <th scope="col">{translate('状态')}</th>
          <th scope="col">Brier ↓</th>
          <th scope="col">Log Loss ↓</th>
          <th scope="col">{translate('相对市场改善')}</th>
          <th scope="col">95% CI</th>
          <th scope="col">{translate('市场概率变化')}</th>
          <th scope="col">{translate('模型收盘优势')}</th>
          <th scope="col">{translate('赔率 CLV')}</th>
        </tr></thead>
        <tbody>{models.map((model) => (
          <tr key={model.model_name}>
            <th scope="row">{translate(modelNameLabel(model.model_name))}</th>
            <td>{translate(comparison(model))}</td>
            <td className="fqp-mono">{model.paired_market_samples}</td>
            <td className="fqp-mono">{model.n}</td>
            <td><StatusText model={model} /></td>
            <td className="fqp-mono">{model.n ? model.avg_brier.toFixed(4) : '—'}</td>
            <td className="fqp-mono">{model.n ? model.avg_logloss.toFixed(4) : '—'}</td>
            <td className="fqp-mono">{signed(model.brier_improvement_vs_market)}</td>
            <td className="fqp-mono">{model.brier_improvement_ci_low == null || model.brier_improvement_ci_high == null ? '—' : `${model.brier_improvement_ci_low.toFixed(4)} ~ ${model.brier_improvement_ci_high.toFixed(4)}`}</td>
            <td className="fqp-mono">{signed(model.avg_market_probability_move)}</td>
            <td className="fqp-mono">{signed(model.avg_closing_edge)}</td>
            <td className="fqp-mono">{model.avg_odds_clv == null ? translate('暂未采集') : signed(model.avg_odds_clv)}</td>
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}

function RecentPicks({ sample }: { sample?: ModelPerformanceSample }) {
  const { translate } = useLanguage();
  const { total, hits, pair } = pickCounts(sample, 20);
  if (!pair) return <span>{hits !== null && total < 40
    ? <>{translate('还需比赛场数')} {40 - total}</> : translate('暂无分组统计')}</span>;
  return <span>
    {pair.difference === 0 ? translate('命中场数持平') : <>
      {translate(pair.difference > 0 ? '多猜对' : '少猜对')} {Math.abs(pair.difference)} {translate('场')}
    </>}
    <small>{pair.previous}/20 → {pair.recent}/20 · {translate('截至')} {sample?.last_date}</small>
  </span>;
}

function ProbabilityTrend({ model }: { model: EvalModelSummary }) {
  const { translate } = useLanguage();
  const trend = model.paired_trend;
  if (!trend || model.model_name === 'market_baseline' ||
      !Number.isSafeInteger(model.paired_market_samples) || model.paired_market_samples < 40 ||
      !Number.isSafeInteger(model.n) || model.n < model.paired_market_samples) return null;
  const { start, end, previous_model, recent_model, previous_market, recent_market } = trend;
  if (![start, end].every(date => /^\d{4}-\d{2}-\d{2}$/.test(date) && Number.isFinite(Date.parse(date))) ||
      start > end || ![previous_model, recent_model, previous_market, recent_market]
        .every(score => Number.isFinite(score) && score >= 0 && score <= 2)) return null;

  // Compare at the displayed precision, including when both sides improve equally.
  const gain = (before: number, after: number) => Math.round(before * 10000) - Math.round(after * 10000);
  const own = gain(previous_model, recent_model);
  const relative = own - gain(previous_market, recent_market);
  return <details className="model-probability-trend">
    <summary>
      <span className="model-trend-label">{translate('近 40 场概率变化')}</span>
      <span>{translate(own > 0 ? '概率误差下降' : own < 0 ? '概率误差上升' : '概率误差持平')} · {translate(
        relative > 0 ? '相对市场有改善' : relative < 0 ? '相对市场有退步' : '相对市场无变化')}</span>
    </summary>
    <p>{start} – {end} · {translate('最近 40 场双方都有记录的比赛，按开赛时间分为前后各 20 场。与首选统计可能是不同的比赛，不受时间筛选影响。')}</p>
    <p>{translate('概率误差越小越好。这里同时看主胜、平局、客胜的概率。')}</p>
    <p>{translate('模型')} {previous_model.toFixed(4)} → {recent_model.toFixed(4)}
      {' · '}{translate('市场')} {previous_market.toFixed(4)} → {recent_market.toFixed(4)}</p>
    <p>{translate('相对变化看模型和市场的误差差值。即使模型误差下降，市场降得更多时，模型相对表现仍会退步。')}</p>
    <LeagueTrend trend={trend} />
  </details>;
}

export default function ModelEvaluationPanel({ models, loading, error, onRetry, history, days, historyLoading }: ModelEvaluationPanelProps) {
  const { translate } = useLanguage();
  const ready = history?.status === 'ok' && !history.stale && history.window === 20 && history.days === days;
  const samples = new Map(ready ? history.samples.filter(row => row.play_type === 'spf').map(row => [row.model_name, row]) : []);
  const formal = models.filter((model) => model.is_publishable)
    .sort((left, right) => (right.brier_improvement_vs_market ?? -Infinity) - (left.brier_improvement_vs_market ?? -Infinity));
  const observing = models.filter((model) => !model.is_publishable)
    .sort((left, right) => right.n - left.n || left.avg_brier - right.avg_brier);

  return (
    <Card title={translate('胜平负模型表现')} className="model-evaluation-panel">
      {loading ? <div className="model-panel-state">{translate('加载中...')}</div> : error ? (
        <div className="model-panel-error" role="alert"><span>{translate(error)}</span><button type="button" className="fqp-btn fqp-btn-secondary" onClick={onRetry}>{translate('重试')}</button></div>
      ) : models.length === 0 ? <div className="model-panel-state">{translate('暂无已结算评估数据')}</div> : (
        <>
          <ComparisonOverview models={models} />
          <ul className="model-verdicts">
            {[...formal, ...observing].map(model => (
              <li key={model.model_name}>
                <strong>{translate(modelNameLabel(model.model_name))}</strong>
                <div>
                  <small>{translate('全部比赛 · 概率比较')}</small>
                  <span>{translate(comparison(model))}</span>
                  <small>{model.n} {translate('场已评估')} · {model.paired_market_samples} {translate('场可比较')}</small>
                </div>
                {days && <div>
                  <small>{translate('近期首选命中')} · {translate('近')} {days} {translate('天')}</small>
                  {ready ? <RecentPicks sample={samples.get(model.model_name)} /> :
                  <span>{translate(historyLoading ? '加载中...' : history?.stale ? '近期统计已过期' : '暂无分组统计')}</span>}
                </div>}
                <ProbabilityTrend model={model} />
              </li>
            ))}
          </ul>
          {days && <p className="model-reading-note">{translate('首选是预测概率最高的赛果。箭头表示前 20 场到最近 20 场的命中变化，短期起伏不能说明模型能力改变。')}</p>}
          <p className="model-reading-note">{translate('至少 100 场可比较且误差差异明确时才标出哪方更准。少于 1000 场时仍需观察，误差小也不保证盈利。')}</p>
          <details className="model-observation-zone">
            <summary>{translate('查看评估方法与详细指标')}</summary>
      <div className="model-evaluation-note">
        <p>{translate('同一模型对同一场比赛只计一次。只有同时记录了市场误差的比赛才能用于比较。')}</p>
        <p>{translate('比较的是概率误差（Brier），越小越好。改善值的 95% 置信区间包含 0 时，差异尚不明确。')}</p>
        <p>{translate('市场概率变化、模型收盘优势与赔率 CLV 分开呈现；当前未采集赔率 CLV。')}</p>
      </div>
          <section aria-labelledby="formal-ranking-title">
            <div className="model-section-heading"><h3 id="formal-ranking-title">{translate('达标模型')}</h3><span>{translate('至少 100 场独立已结算比赛')}</span></div>
            {formal.length > 0 ? <MetricsTable models={formal} label={translate('达标模型指标')} /> : <div className="model-panel-state">{translate('目前没有达到正式评估门槛的模型')}</div>}
          </section>
          <details className="model-observation-zone">
            <summary>{translate('观察区')} <span>{observing.length}</span></summary>
            <p>{translate('观察区不参与最佳模型结论，避免小样本偶然波动造成误导。')}</p>
            <MetricsTable models={observing} label={translate('观察区模型指标')} />
          </details>
          </details>
        </>
      )}
    </Card>
  );
}
