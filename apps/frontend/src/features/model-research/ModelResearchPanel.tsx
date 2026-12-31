import { preciseMatchTime } from '../../shared/utils';
import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { api } from '../../core/apiClient';
import type { Prediction, PredictionGroupFeatureContext } from '../../core/types';
import useManualEvidence from '../../pages/useManualEvidence';
import { modelNameLabel, optionLabel, playTypeLabel } from '../../shared/constants';
import {
  checkedResearchPredictions, compareOutputs, comparisonReason,
  evidenceReason, groupPredictions, metric,
} from './research';
import ResearchPredictionList from './ResearchPredictionList';
import './ModelResearchPanel.css';

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value);
}
function hasExactKeys(value: Record<string, unknown>, keys: string[]) {
  const actual=Object.keys(value).sort();
  const expected=keys.slice().sort();
  return actual.length===expected.length && actual.every((key,index)=>key===expected[index]);
}
function checkedPredictionGroupContext(
  value: PredictionGroupFeatureContext,
  expected: {groupId:string;matchId:number;modelVersionId:number;playType:string;predictTime:string;featureSnapshotId:number|null},
): PredictionGroupFeatureContext {
  if (!isRecord(value)
    || !hasExactKeys(value,['group_id','run_id','match_id','model_version_id','play_type','predict_time','context_status','feature_context'])
    || value.group_id!==expected.groupId
    || typeof value.run_id!=='string'
    || value.match_id!==expected.matchId
    || value.model_version_id!==expected.modelVersionId
    || value.play_type!==expected.playType
    || value.predict_time!==expected.predictTime
    || !['recorded','not_recorded','invalid_integrity'].includes(String(value.context_status))) throw new Error('预测组上下文身份或范围不匹配');
  if (value.context_status!=='recorded') {
    if (value.feature_context!==null) throw new Error('未验证上下文不应返回特征元数据');
    return value as unknown as PredictionGroupFeatureContext;
  }
  const context=value.feature_context;
  if (!isRecord(context)
    || !hasExactKeys(context,['schema_version','match_id','model_version_id','predict_time','legacy_feature_snapshot_id','observation_batch','consumption'])
    || context.schema_version!=='prediction-feature-context/v1'
    || context.match_id!==expected.matchId
    || context.model_version_id!==expected.modelVersionId
    || context.predict_time!==expected.predictTime
    || context.legacy_feature_snapshot_id!==expected.featureSnapshotId
    || context.consumption!=='context_only_not_used_for_probability') throw new Error('预测组特征上下文未通过身份校验');
  const batch=context.observation_batch;
  if (!isRecord(batch)
    || !hasExactKeys(batch,['id','cutoff_id','cutoff_as_of','builder_version','feature_schema_version','status','content_hash','required_fields_count','feature_fields_count','value_fields_count','unknown_fields_count','newest_attempt_id','newest_attempt_status','selection_reason','metadata_integrity'])
    || !['complete','no_complete_batch','read_failed'].includes(String(batch.status))
    || [batch.required_fields_count,batch.feature_fields_count,batch.value_fields_count,batch.unknown_fields_count].some(n=>typeof n!=='number'||!Number.isSafeInteger(n)||n<0)
    || (batch.status==='complete'&&(typeof batch.id!=='number'||batch.id<=0||typeof batch.cutoff_as_of!=='string'||typeof batch.content_hash!=='string'||!/^[0-9a-f]{64}$/.test(batch.content_hash)))
    || (batch.status!=='complete'&&batch.id!==null)) throw new Error('预测组批次摘要格式无效');
  return value as PredictionGroupFeatureContext;
}
function ReadStatus({label,resource}:{label:string;resource:{loading:boolean;error:string|null;receivedAt:number|null;refresh:()=>unknown}}) {
  return <div className="mr-read-status"><span>{label} · {resource.loading?'读取中':resource.error?(resource.receivedAt?'读取失败，保留上次成功证据':'读取失败，尚无成功证据'):'已读取'}{resource.receivedAt?` · 本地接收 ${new Date(resource.receivedAt).toLocaleString('zh-CN',{hour12:false})}`:''}</span><button type="button" disabled={resource.loading} onClick={()=>void resource.refresh()}>刷新{label}</button>{resource.error&&<p role="alert">{label}读取失败：{resource.error}</p>}</div>;
}
const NO_PREDICTIONS: Prediction[] = [];
const SIGNAL_LABELS = {
  market_baseline: '市场赔率基准',
  market_fallback: '市场回退',
  non_independent_score_projection: '市场派生比分',
  independent_signal: '独立预测',
};

function PredictionReading({ row }: { row: Prediction }) {
  const model = metric(row.model_probability, true);
  const market = metric(row.market_probability, true);
  const source = row.research_evidence?.signal_kind;
  const gap = model === '—' || market === '—' ? null
    : Math.round(Number.parseFloat(model) * 10) - Math.round(Number.parseFloat(market) * 10);
  const note = source === 'market_fallback' ? '这条预测直接沿用市场概率。'
    : source === 'market_baseline' ? '这是市场赔率换算出的基准概率。'
    : source === 'non_independent_score_projection' ? '比分由市场数据推算，不能当作独立预测。'
    : gap === null ? '概率记录不完整，无法比较。'
    : gap === 0 ? '按显示精度，两者概率相同。'
    : `模型比市场${gap > 0 ? '高' : '低'} ${(Math.abs(gap) / 10).toFixed(1)} 个百分点。`;
  return <section className="mr-reading" aria-label="当前预测" aria-live="polite">
    <a href={`#/war-room/${row.match_id}`}>{row.home_team} — {row.away_team}</a>
    <h3>{playTypeLabel(row.play_type)} · {optionLabel(row.play_type, row.option_code)}
      {row.research_evidence?.market_variant && ` · ${row.research_evidence.market_variant}`}</h3>
    <span>{modelNameLabel(row.model_name)} · {preciseMatchTime(row.predict_time)}</span>
    <dl>
      <div><dt>预测概率</dt><dd>{model}</dd></div>
      <div><dt>市场概率</dt><dd>{market}</dd></div>
    </dl>
    <strong>{note}</strong>
    {row.research_evidence?.valid_prematch === false && <p role="status">这条存档记录未通过赛前校验。</p>}
    <p>这里只看所选结果的概率，不能据此判断能否盈利。</p>
  </section>;
}

export default function ModelResearchPanel({ predictions, loading, error, receivedAt, onRefresh }: {
  predictions: Prediction[];
  loading: boolean;
  error: string | null;
  receivedAt: number | null;
  onRefresh: () => void;
}) {
  const [historical, setHistorical] = useState(false);
  const [history, setHistory] = useState<{ rows: Prediction[] | null; loading: boolean; error: string | null }>({ rows: null, loading: false, error: null });
  const [predictionIds, setPredictionIds] = useState<{ current: number | null; history: number | null }>({ current: null, history: null });
  const rows = historical ? history.rows ?? NO_PREDICTIONS : predictions;
  const scope = historical ? 'history' : 'current';
  const predictionId = predictionIds[scope];
  const groups = useMemo(() => groupPredictions(rows, !historical), [rows, historical]);
  const selected = rows.find(row => row.id === predictionId) ?? groups[0]?.rows[0];
  const selectedGroupId = selected?.research_evidence?.prediction_group_id ?? null;

  useEffect(() => {
    if (predictionId !== null && !rows.some(row => row.id === predictionId)) {
      setPredictionIds(previous => previous[scope] === predictionId ? { ...previous, [scope]: null } : previous);
    }
  }, [rows, predictionId, scope]);
  const distinctRows = groups.flatMap(group => group.rows);
  const comparison = selected ? compareOutputs(selected, distinctRows) : null;
  const reasons = selected ? [...new Set(distinctRows
    .filter(row => row.id !== selected.id && row.match_id === selected.match_id)
    .map(row => comparisonReason(selected, row)).filter((reason): reason is string => !!reason))] : [];
  const choosePrediction = (id: number) => {
    setPredictionIds(previous => ({ ...previous, [scope]: id }));
  };

  async function searchHistory(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (history.loading) return;
    const form = new FormData(event.currentTarget);
    const id = Number(form.get('prediction_id')) || undefined;
    const versionId = Number(form.get('model_version_id')) || undefined;
    const predictTime = String(form.get('predict_time') || '') || undefined;
    if (!id && !versionId && !predictTime) {
      setHistory(previous => ({ ...previous, error: '填写预测 ID、模型版本 ID 或预测时刻。' }));
      return;
    }
    if ([id, versionId].some(value => value !== undefined && (!Number.isSafeInteger(value) || value <= 0))) {
      setHistory(previous => ({ ...previous, error: '预测 ID 和模型版本 ID 必须为正整数。' }));
      return;
    }
    setHistory(previous => ({ ...previous, loading: true, error: null }));
    try {
      const results = checkedResearchPredictions(await api.researchPredictions({
        prediction_id: id, model_version_id: versionId, predict_time: predictTime,
      }));
      setHistory({ rows: results, loading: false, error: null });
      setPredictionIds(previous => ({ ...previous, history: id && results.some(row => row.id === id) ? id : null }));
    } catch (reason) {
      setHistory(previous => ({ ...previous, loading: false, error: reason instanceof Error ? reason.message : '读取失败' }));
    }
  }

  return <section className="mr-panel" aria-labelledby="model-research-title">
    <h2 id="model-research-title">查看单场预测</h2>
    <ReadStatus label="预测记录" resource={{ loading, error, receivedAt, refresh: onRefresh }} />
    <p><a href="#/backtest">查看历史盈亏和资金回撤</a> · <a href="#/analysis?section=models">查看模型分析</a></p>
    <div className="mr-modes" aria-label="预测记录范围">
      <button type="button" aria-pressed={!historical} onClick={() => setHistorical(false)}>近期预测</button>
      <button type="button" aria-pressed={historical} onClick={() => setHistorical(true)}>历史预测</button>
    </div>
    {historical ? <>
      <form className="mr-history" aria-label="查询历史预测" onSubmit={searchHistory}>
        <label className="mr-field">预测 ID<input name="prediction_id" type="number" min="1" step="1" /></label>
        <label className="mr-field">模型版本 ID<input name="model_version_id" type="number" min="1" step="1" /></label>
        <label className="mr-field">预测时刻（北京时间）<input name="predict_time" type="datetime-local" /></label>
        <button type="submit" disabled={history.loading}>{history.loading ? '查询中' : '查询历史'}</button>
      </form>
      <p>按预测 ID 可打开整组原始选项。按版本或时刻查找时，最多列出 50 条有效记录所对应的完整预测组。</p>
      {history.error && <p role="alert">历史预测读取失败。{history.error}</p>}
    </> : <p>选择模型，再展开比赛选择一个结果。这里最多显示近期 6 场比赛。</p>}
    <div className="mr-layout">
      <div>
        <ResearchPredictionList key={String(historical)} groups={groups} selectedId={selected?.id} onSelect={choosePrediction} />
        {rows.length === 0 && (historical
          ? history.rows && <p role="status">未找到符合条件的历史预测</p>
          : <p role="status">{loading ? '正在读取预测记录' : error ? '预测证据未知，请重试' : '暂无预测记录'}</p>)}
      </div>
      <div>
        {selected && <PredictionReading row={selected} />}
        {selected && comparison && <section className="mr-comparison" aria-labelledby="mr-comparison-title">
          <h3 id="mr-comparison-title">其他模型怎么看这个结果？</h3>
          <p>只比较同一场比赛、同一玩法和选项，且预测时间、特征和赔率记录一致的模型。</p>
          {comparison.rows.length > 0 ? <div className="mr-table-scroll"><table aria-label="同口径模型概率"><thead><tr><th>模型</th><th>记录/版本</th><th>最终概率</th></tr></thead><tbody>{comparison.rows.map(row =>
            <tr key={row.id}><th>{modelNameLabel(row.model_name)}</th><td><button type="button" onClick={() => choosePrediction(row.id)}>#{row.id} / {row.research_evidence?.model_version}</button></td><td>{metric(row.model_probability, true)}</td></tr>,
          )}</tbody></table></div> : <p role="status">不可比较：{evidenceReason(selected) || '缺少至少两个模型的唯一同口径输出'}。</p>}
          {comparison.conflicts.length > 0 && <p role="status">同口径有多条记录：{comparison.conflicts.map(modelNameLabel).join('、')}。可在预测组中查看各自的原始证据。</p>}
          {reasons.length > 0 && <p>其他已获取记录的不可比原因：{reasons.join('；')}。</p>}
        </section>}
        {selected && <div className="mr-table-scroll">
          <p>原始预测 #{selected.id} · {modelNameLabel(selected.model_name)} · 版本 {selected.research_evidence?.model_version ?? '未知'}（#{selected.research_evidence?.model_version_id ?? '未知'}） · {selected.research_evidence?.signal_kind ? SIGNAL_LABELS[selected.research_evidence.signal_kind] : '预测来源未记录'}</p>
          <table aria-label="选中预测指标"><thead><tr><th>原始概率</th><th>最终概率</th><th>市场概率</th><th>EV</th><th>置信度</th></tr></thead><tbody><tr><td>{metric(selected.raw_model_probability, true)}</td><td>{metric(selected.model_probability, true)}{selected.feature_adjusted && <small className="model-feature-adjusted">特征已修正</small>}</td><td>{metric(selected.market_probability, true)}</td><td>{metric(selected.ev)}</td><td>{metric(selected.confidence, true)}</td></tr></tbody></table>
        </div>}
        {selected && selectedGroupId && <StoredInputs
          key={JSON.stringify([selectedGroupId, selected.match_id, selected.play_type, selected.predict_time,
            selected.research_evidence?.model_version_id, selected.research_evidence?.feature_snapshot_id])}
          row={selected} groupId={selectedGroupId} />}
      </div>
    </div>
  </section>;
}

function StoredInputs({ row, groupId }: { row: Prediction; groupId: string }) {
  const [opened, setOpened] = useState(false);
  return <details className="mr-run-context" onToggle={event => {
    if (event.currentTarget.open) setOpened(true);
  }}>
    <summary>查看预测时保存的数据记录</summary>
    {opened && <InputRecord row={row} groupId={groupId} />}
  </details>;
}

function InputRecord({ row, groupId }: { row: Prediction; groupId: string }) {
  const { data, loading, error, refresh } = useManualEvidence(async () =>
    checkedPredictionGroupContext(await api.predictionGroupFeatureContext(groupId), {
      groupId, matchId: row.match_id, playType: row.play_type, predictTime: row.predict_time,
      modelVersionId: row.research_evidence?.model_version_id ?? 0,
      featureSnapshotId: row.research_evidence?.feature_snapshot_id ?? null,
    }));
  if (loading) return <p role="status">正在读取保存的记录…</p>;
  if (error || !data) return <p role="alert">读取失败，{error} <button onClick={refresh}>重试</button></p>;
  if (data.context_status === 'invalid_integrity') return <p role="alert">预测组完整性校验失败，无法展示记录。</p>;
  if (!data.feature_context) return <p>该预测组未记录输入批次。</p>;
  const batch = data.feature_context.observation_batch;
  return <>
    <p>特征快照 #{data.feature_context.legacy_feature_snapshot_id ?? '未知'} ·
      <span>{batch.status === 'complete' ? `P104 批次 #${batch.id}` : batch.status === 'read_failed' ? '批次读取失败' : '无完整批次'}</span></p>
    <p>仅为输入上下文记录，未参与本次概率计算。</p>
  </>;
}
