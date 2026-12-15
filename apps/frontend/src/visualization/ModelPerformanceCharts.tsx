import { pickCounts } from './model/pickCounts';
import { useMemo } from 'react';
import { useLanguage } from '../app/LanguageContext';
import type { ModelPerformancePoint, ModelPerformanceSample } from '../core/types';
import { playTypeLabel } from '../shared/constants';
import { modelNameLabel } from '../shared/constants';
import { useTheme } from '../app/ThemeContext';
import ChartFrame from './core/ChartFrame';
import LightweightLineChart, { type LightweightLineSeries } from './timeseries/LightweightLineChart';
import { buildModelPerformanceSeries, type ModelPerformanceSeriesData } from './model/modelPerformanceData';
import { getModelLineVisual } from './model/modelVisuals';
import ModelSampleSufficiency from './model/ModelSampleSufficiency';
import {
  MODEL_PERFORMANCE_VIEWS,
  type PerformancePlayType,
} from '../pages/models/modelPerformanceViews';
import './ModelPerformanceCharts.css';

const MIN_TREND_DATES = 8;
const PERCENT_RANGE = [0, 100] as const;
const MODEL_CHART_HEIGHT = 500;

interface ModelPerformanceChartsProps {
  points: ModelPerformancePoint[];
  samples: ModelPerformanceSample[];
  days: number;
  modelNames: string[];
  selectedModels: string[];
  playType: PerformancePlayType;
  window: number;
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
  onPlayTypeChange: (playType: PerformancePlayType) => void;
}

function addModelVisuals(series: ModelPerformanceSeriesData[]): LightweightLineSeries[] {
  return series.map((item) => ({ id: item.id, name: item.name, data: item.data, ...getModelLineVisual(item.id) }));
}

function downloadCsv(series: ModelPerformanceSeriesData[], playType: string) {
  const lines = ['date,model,hit_rate_percent,sample_size'];
  for (const item of series) for (const point of item.data) lines.push(`${point.time},${item.id},${point.value},${point.sampleSize}`);
  const url = URL.createObjectURL(new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8' }));
  const anchor = document.createElement('a'); anchor.href = url; anchor.download = `model-performance-${playType}.csv`; anchor.click(); URL.revokeObjectURL(url);
}

function AccessibleSeriesTable({ series }: { series: ModelPerformanceSeriesData[] }) {
  const { translate } = useLanguage();
  return (
    <details className="model-chart-data">
      <summary>{translate('查看图表数据')}</summary>
      <div className="model-metrics-table-wrap"><table className="model-metrics-table"><thead><tr><th>{translate('模型')}</th><th>{translate('日期')}</th><th>{translate('滚动命中率')}</th><th>{translate('滚动样本')}</th></tr></thead><tbody>{series.flatMap((item) => item.data.map((point) => <tr key={`${item.id}-${point.time}`}><th scope="row">{item.name}</th><td>{point.time}</td><td>{point.value.toFixed(1)}%</td><td>{point.sampleSize}</td></tr>))}</tbody></table></div>
    </details>
  );
}

function viewLabel(playType: PerformancePlayType, translate: (text: string) => string) {
  return playType === 'all'
    ? translate('跨玩法概览')
    : translate(playTypeLabel(playType));
}

export default function ModelPerformanceCharts({ points, samples, days, modelNames, selectedModels, playType, window, loading = false, error, onRetry, onPlayTypeChange }: ModelPerformanceChartsProps) {
  const { theme } = useTheme();
  const { language, translate } = useLanguage();
  const ready = !loading && !error;
  const selected = useMemo(() => new Set(selectedModels), [selectedModels]);
  const chartData = useMemo(() => buildModelPerformanceSeries(points.filter((point) => selected.has(point.model_name)), playType).map((item) => ({ ...item, name: translate(modelNameLabel(item.id)) })), [points, playType, selected, translate]);
  const renderSeries = useMemo(() => addModelVisuals(chartData), [chartData, theme]);
  const dateCount = Math.max(0, ...chartData.map((item) => item.dateCount));
  const title = playType === 'all' ? viewLabel(playType, translate) : `${viewLabel(playType, translate)} · ${translate('模型对比')}`;
  const ariaLabel = language === 'en' ? `${title} rolling hit-rate comparison` : `${title}滚动命中率对比`;

  return (
    <section aria-labelledby="model-performance-trend-title" className="model-performance-section">
      <header className="model-performance-heading">
        <div><h2 id="model-performance-trend-title">{translate('模型表现曲线')}</h2><p>{translate('命中率仅作辅助趋势；正式结论以 Brier、Log Loss 与校准表现为主。')}</p></div>
        {ready && chartData.length > 0 && <button type="button" className="fqp-btn fqp-btn-secondary" onClick={() => downloadCsv(chartData, playType)}>{translate('导出 CSV')}</button>}
      </header>
      {ready && <ModelSampleSufficiency samples={samples.filter(sample => selected.has(sample.model_name))} modelNames={modelNames.filter((model) => selected.has(model))} days={days} />}
      <div className="model-chart-tabs" role="tablist" aria-label={translate('模型表现图表')}>
        {MODEL_PERFORMANCE_VIEWS.map((view) => (
          <button
            type="button"
            role="tab"
            id={`model-performance-tab-${view}`}
            aria-selected={playType === view}
            aria-controls="model-performance-chart-panel"
            className={playType === view ? 'is-active' : ''}
            key={view}
            onClick={() => onPlayTypeChange(view)}
          >
            {viewLabel(view, translate)}
          </button>
        ))}
      </div>
      {error ? <div className="model-panel-error fqp-card" role="alert"><span>{translate(error)}</span>{onRetry && <button type="button" className="fqp-btn fqp-btn-secondary" onClick={onRetry}>{translate('重试')}</button>}</div> : (
        <div id="model-performance-chart-panel" role="tabpanel" aria-labelledby={`model-performance-tab-${playType}`}>
          {ready && chartData.length > 0 && <>
            <p className="model-reading-note">
              {translate('每场每种玩法只看模型赛前认为最可能的结果，实际推荐和票单另计。')}
              {playType === 'all' ? translate('同一场可计多次，各玩法难度不同，汇总不比较升降。') : <>
                {translate('按比赛日期和编号排序，对比相邻两组，每组')} {window} {translate('场。短期升降不能证明模型能力改变。')}
              </>}
            </p>
            <ul className="model-verdicts">
              {chartData.map(item => {
                const sample = samples.find(row => row.model_name === item.id && row.play_type === playType);
                const { total, hits, pair } = pickCounts(sample, window);
                const change = pair ? pair.difference * 100 / window : 0;
                return <li key={item.id}>
                  <div><strong>{item.name}</strong>{sample && <small>{sample.first_date} – {sample.last_date}</small>}</div>
                  <span>{hits !== null ? <>
                    {translate('全期命中')} {hits}/{total} · {(100 * hits / total).toFixed(1)}%
                    <small>{translate('猜错')} {total - hits} {translate('次预测')}</small>
                  </> : translate('暂无全期统计')}</span>
                  {playType !== 'all' && <span>{pair ? <>
                    {(100 * pair.previous / window).toFixed(1)}% → {(100 * pair.recent / window).toFixed(1)}% · {change > 0 ? '+' : ''}{change.toFixed(1)} {translate('个百分点')}
                    <small>{translate('前一组命中')} {pair.previous}/{window} · {translate('最近一组命中')} {pair.recent}/{window}</small>
                  </> : hits !== null && total < 2 * window ? <>
                    {translate('样本不足，先观察')}
                    <small>{translate('还需比赛场数')} {2 * window - total}</small>
                  </> : translate('暂无分组统计')}</span>}
                </li>;
              })}
            </ul>
          </>}
          <ChartFrame title={title} subtitle={`${translate('最近')} ${window} ${translate('次预测的滚动命中率')} · ${dateCount} ${translate('个结算日期')} · %`} controls={dateCount > 0 && dateCount < MIN_TREND_DATES ? <span className="model-performance-sample-warning">{translate('样本日期不足')}</span> : undefined} height={MODEL_CHART_HEIGHT} loading={loading} empty={!loading && renderSeries.length === 0} emptyReason={translate('暂无已结算模型预测')}>
            <LightweightLineChart series={renderSeries} ariaLabel={ariaLabel} height={MODEL_CHART_HEIGHT} valuePrecision={1} valueSuffix="%" valueRange={PERCENT_RANGE} />
            <AccessibleSeriesTable series={chartData} />
          </ChartFrame>
        </div>
      )}
    </section>
  );
}
