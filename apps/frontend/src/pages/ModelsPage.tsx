import ArchiveEvaluation from './ArchiveEvaluation';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useLanguage } from '../app/LanguageContext';
import { api } from '../core/apiClient';
import type { EvalModelSummary, ModelPerformanceHistory, Prediction, PredictionSummary, PredictionSummaryMeta } from '../core/types';
import { ApiError } from '../core/types';
import PageHeader from '../shared/components/PageHeader';
import ModelPerformanceCharts from '../visualization/ModelPerformanceCharts';
import PredictionModelOverviewPanel from './PredictionModelOverviewPanel';
import ModelDiagnosticsPanel from './models/ModelDiagnosticsPanel';
import ModelEvaluationPanel from './models/ModelEvaluationPanel';
import ModelPerformanceToolbar from './models/ModelPerformanceToolbar';
import ModelStats from './models/ModelStats';
import type { PerformancePlayType } from './models/modelPerformanceViews';
import ModelResearchPanel from '../features/model-research/ModelResearchPanel';
import { checkedResearchPredictions } from '../features/model-research/research';
import useManualEvidence from './useManualEvidence';
import './ModelsPage.css';

const EMPTY_HISTORY: ModelPerformanceHistory = { status: 'ok', metric: 'rolling_hit_rate', window: 20, days: 365, points: [], samples: [] };
const EMPTY_RESEARCH: Prediction[] = [];

function summaryStatusText(meta: PredictionSummaryMeta | null, summary: PredictionSummary | null): string {
  if (meta === null) return '全量统计尚未读取。';
  if (meta.status === 'pending') return '全量统计尚未生成；暂不显示估算值。';
  if (meta.status === 'refreshing') return '全量统计正在分批刷新；当前完整摘要尚不可用，暂不显示部分数据。';
  if (meta.status === 'unavailable' || summary === null) return '暂无可用的全量预测统计快照；暂不显示估算值。';
  if (meta.status === 'live') return '当前为单场实时统计。';

  const dataTime = meta.data_as_of
    ? new Date(meta.data_as_of).toLocaleString('zh-CN', { hour12: false })
    : '时间未知';
  const ageMinutes = meta.age_seconds === null ? null : Math.floor(meta.age_seconds / 60);
  const ageText = ageMinutes === null ? '' : `，约 ${ageMinutes} 分钟前生成`;
  const staleText = meta.is_stale ? '，已过期' : '';
  if (meta.status === 'refresh_failed') {
    return `上次刷新失败，当前保留上次成功数据；数据截至 ${dataTime}${ageText}${staleText}。`;
  }
  if (meta.status === 'stale') return `数据截至 ${dataTime}${ageText}，已过期。`;
  return `数据截至 ${dataTime}${ageText}。`;
}

export default function ModelsPage() {
  const { translate } = useLanguage();
  const [summary, setSummary] = useState<PredictionSummary | null>(null);
  const [summaryMeta, setSummaryMeta] = useState<PredictionSummaryMeta | null>(null);
  const [summaryLoading, setSummaryLoading] = useState(false);
  const [summaryError, setSummaryError] = useState<string | null>(null);
  const summaryPending = useRef(false);
  const [evalModels, setEvalModels] = useState<EvalModelSummary[]>([]);
  const [performanceHistory, setPerformanceHistory] = useState<ModelPerformanceHistory>(EMPTY_HISTORY);
  const [days, setDays] = useState(365);
  const [playType, setPlayType] = useState<PerformancePlayType>('spf');
  const [manualSelection, setSelectedModels] = useState<string[]>([]);
  const [evalLoading, setEvalLoading] = useState(true);
  const [historyLoading, setHistoryLoading] = useState(true);
  const research = useManualEvidence(async () => checkedResearchPredictions(await api.researchPredictions()));
  const [evalError, setEvalError] = useState<string | null>(null);
  const [historyError, setHistoryError] = useState<string | null>(null);

  const loadSummary = useCallback(() => {
    if (summaryPending.current) return;
    summaryPending.current = true;
    setSummaryLoading(true); setSummaryError(null);
    api.predictions({ summary_only: true }).then((response) => {
      const value = response.summary;
      const meta = response.summary_meta;
      const validStatuses = ['ok', 'stale', 'refresh_failed', 'unavailable', 'pending', 'refreshing', 'live'];
      if (!meta || !validStatuses.includes(meta.status)
        || typeof meta.is_stale !== 'boolean'
        || (meta.age_seconds !== null && (!Number.isSafeInteger(meta.age_seconds) || meta.age_seconds < 0))
        || (meta.stale_after_seconds !== null && (!Number.isSafeInteger(meta.stale_after_seconds) || meta.stale_after_seconds < 0))
        || (meta.data_as_of !== null && typeof meta.data_as_of !== 'string')
        || (meta.last_success_at !== null && typeof meta.last_success_at !== 'string')
        || (meta.last_attempt_at !== null && typeof meta.last_attempt_at !== 'string')) {
        throw new ApiError(502, '全量统计状态格式不正确');
      }
      if (value === null) {
        if (response.total !== null || !['unavailable', 'pending', 'refreshing'].includes(meta.status)) {
          throw new ApiError(502, '全量统计格式或口径不正确');
        }
        setSummary(null);
        setSummaryMeta(meta);
        return;
      }
      if ([value.total, value.positive_ev_count, value.model_count].some(count => !Number.isSafeInteger(count) || count < 0)
        || response.total !== value.total || value.positive_ev_count > value.total || value.model_count > value.total
        || (value.avg_confidence !== null && (!Number.isFinite(value.avg_confidence) || value.avg_confidence < 0 || value.avg_confidence > 1))
        || (value.latest_predict_time !== null && typeof value.latest_predict_time !== 'string')
        || ['unavailable', 'pending'].includes(meta.status)) throw new ApiError(502, '全量统计格式或口径不正确');
      setSummary(value); setSummaryMeta(meta);
    }).catch(reason => setSummaryError(reason instanceof ApiError ? reason.message : '全量预测统计读取失败，请稍后重试'))
      .finally(() => { summaryPending.current = false; setSummaryLoading(false); });
  }, []);
  const loadEvaluation = useCallback(() => {
    setEvalLoading(true); setEvalError(null);
    api.analysis.evaluationSummary().then((response) => setEvalModels(response.status === 'ok' ? response.models : [])).catch(() => setEvalError('评估指标加载失败，请稍后重试')).finally(() => setEvalLoading(false));
  }, []);
  const historyRequest = useRef(0);
  const loadHistory = useCallback(() => {
    const request = ++historyRequest.current;
    setHistoryLoading(true); setHistoryError(null);
    api.analysis.performanceHistory({ window: 20, days }).then((history) => {
      if (request === historyRequest.current) setPerformanceHistory(history);
    }).catch((reason) => {
      if (request === historyRequest.current) setHistoryError(reason instanceof ApiError ? reason.message : '模型曲线加载失败');
    }).finally(() => {
      if (request === historyRequest.current) setHistoryLoading(false);
    });
  }, [days]);

  useEffect(() => { loadEvaluation(); }, [loadEvaluation]);
  useEffect(() => { loadHistory(); }, [loadHistory]);

  const predictions = research.data ?? EMPTY_RESEARCH;
  const modelNames = useMemo(() => [...new Set([
    ...evalModels.map((model) => model.model_name),
    ...performanceHistory.samples.map((sample) => sample.model_name),
    ...predictions.map((prediction) => prediction.model_name),
  ])], [evalModels, performanceHistory.samples, predictions]);

  const selectedModels = useMemo(() => {
    if (manualSelection.length) return manualSelection;
    const ranked = performanceHistory.samples
      .filter(sample => sample.play_type === playType)
      .sort((left, right) => right.total_samples - left.total_samples)
      .map(sample => sample.model_name);
    const candidates = ranked.length ? ranked : modelNames;
    return [...new Set(['market_baseline', ...candidates])]
      .filter(model => candidates.includes(model)).slice(0, 5);
  }, [manualSelection, modelNames, performanceHistory.samples, playType]);

  return (
    <div className="models-page">
      <PageHeader title="模型表现" subtitle="先看胜平负预测与市场相比谁的误差更小，再按玩法查看近期命中率。" />
      <details className="metric-guide">
        <summary>命中率、概率误差和回报率有什么区别？</summary>
        <p>命中率看猜对了多少。Brier 和 Log Loss 衡量概率预测的误差，同一批比赛中数值越低越好。Log Loss 对过于自信的错误惩罚更大。</p>
        <p>回报率（ROI）是净收益占投入的比例。命中率高也可能亏损。要看收益和资金从高点跌了多少，请查看历史回测。</p>
      </details>
      <ModelEvaluationPanel models={evalModels} loading={evalLoading} error={evalError} onRetry={loadEvaluation}
        history={!historyLoading && !historyError && performanceHistory.days === days ? performanceHistory : undefined}
        days={days} historyLoading={historyLoading} />
      <ArchiveEvaluation />
      <section aria-label={translate('近期命中率')}>
      <h2 className="models-page-section-title">{translate('近期命中率')}</h2>
      <ModelPerformanceToolbar days={days} modelNames={modelNames} selectedModels={selectedModels} onDaysChange={setDays} onSelectedModelsChange={setSelectedModels} />
      {!historyLoading && !historyError && performanceHistory.stale && <p role="status">模型曲线显示上次完成的数据，正在等待更新。{performanceHistory.refreshedAt ? `摘要更新时间：${new Date(performanceHistory.refreshedAt).toLocaleString('zh-CN', { hour12: false })}` : ''}</p>}
      <ModelPerformanceCharts points={performanceHistory.points} samples={performanceHistory.samples} days={performanceHistory.days} modelNames={modelNames} selectedModels={selectedModels} playType={playType} window={performanceHistory.window} loading={historyLoading} error={historyError} onRetry={loadHistory} onPlayTypeChange={setPlayType} />
      </section>
      <ModelDiagnosticsPanel modelNames={modelNames} source={{
        history: !historyLoading && performanceHistory.days === days ? performanceHistory : undefined,
        error: historyError !== null || (!historyLoading && performanceHistory.days !== days),
        retry: loadHistory,
      }} />
      <PredictionModelOverviewPanel />
      <section aria-label="全量预测统计">
        <button type="button" className="fqp-btn fqp-btn-secondary" onClick={loadSummary} disabled={summaryLoading}>加载全量预测统计</button>
        <p role="status" aria-atomic="true">{summaryStatusText(summaryMeta, summary)} 刷新最近研究记录不会更新此统计。</p>
        {summaryError && <p role="alert">{summaryError}{summary ? '；保留上次成功的全量统计。' : '；尚无成功统计，指标显示未知。'}</p>}
        <ModelStats summary={summary} loading={summaryLoading && summary === null} />
      </section>
      <ModelResearchPanel predictions={predictions} loading={research.loading} error={research.error} receivedAt={research.receivedAt} onRefresh={research.refresh} />
    </div>
  );
}
