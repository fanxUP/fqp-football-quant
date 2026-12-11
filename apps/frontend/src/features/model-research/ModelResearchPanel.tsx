import { lazy, Suspense, useEffect, useMemo, useState, type FormEvent } from 'react';
import { api, type AgentModelBinding } from '../../core/apiClient';
import type { Prediction, PredictionGroupFeatureContext, PredictionModelOverview } from '../../core/types';
import SceneViewport from '../command-center/SceneViewport';
import useManualEvidence from '../../pages/useManualEvidence';
import { modelNameLabel, optionLabel, playTypeLabel } from '../../shared/constants';
import {
  activeBinding, bindingGraph, checkedResearchPredictions, compareOutputs, comparisonReason,
  evidenceReason, groupBindings, groupPredictions, metric, predictionGraph,
} from './research';
import ResearchPredictionList from './ResearchPredictionList';
import './ModelResearchPanel.css';
const ResearchScene = lazy(() => import('./ResearchScene'));

function checkedOverview(value: PredictionModelOverview) {
  if (!value || !Array.isArray(value.models) || value.models.length>200 || new Set(value.models.map(row=>row?.code)).size!==value.models.length || value.models.some(row=>!row||typeof row.code!=='string'||!row.code.trim())) throw new Error('模型目录身份或范围不正确');
  return value;
}
function checkedBindings(value: {bindings:AgentModelBinding[]}) {
  if (!value || !Array.isArray(value.bindings) || value.bindings.length>200 || new Set(value.bindings.map(row=>row?.agentCode)).size!==value.bindings.length || value.bindings.some(row=>!row||typeof row.agentCode!=='string'||!row.agentCode.trim()||typeof row.enabled!=='boolean'||typeof row.providerEnabled!=='boolean'||[row.providerCode,row.providerName,row.model,row.agentName].some(v=>v!=null&&typeof v!=='string'))) throw new Error('语言模型绑定身份或范围不正确');
  return value;
}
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
const NO_BINDINGS: AgentModelBinding[] = [];
const SIGNAL_LABELS = {
  market_baseline: '市场赔率基准',
  market_fallback: '市场回退',
  non_independent_score_projection: '市场派生比分',
  independent_signal: '独立预测',
};

export default function ModelResearchPanel({ predictions, loading, error, receivedAt, onRefresh }: {
  predictions: Prediction[];
  loading: boolean;
  error: string | null;
  receivedAt: number | null;
  onRefresh: () => void;
}) {
  const overview = useManualEvidence(async () => checkedOverview(await api.modelOverview()));
  const bindings = useManualEvidence(async () => checkedBindings(await api.modelProviders.bindings()));
  const [mode, setMode] = useState<'prediction' | 'llm'>('prediction');
  const [historical, setHistorical] = useState(false);
  const [history, setHistory] = useState<{ rows: Prediction[] | null; loading: boolean; error: string | null }>({ rows: null, loading: false, error: null });
  const [predictionIds, setPredictionIds] = useState<{ current: number | null; history: number | null }>({ current: null, history: null });
  const [bindingKey, setBindingKey] = useState<string | null>(null);
  const [includeInactive, setIncludeInactive] = useState(false);
  const [nodeKey, setNodeKey] = useState<string | null>(null);
  const [groupContext, setGroupContext] = useState<{ groupId: string | null; data: PredictionGroupFeatureContext | null; loading: boolean; error: string | null }>({ groupId: null, data: null, loading: false, error: null });
  const rows = historical ? history.rows ?? NO_PREDICTIONS : predictions;
  const scope = historical ? 'history' : 'current';
  const predictionId = predictionIds[scope];
  const groups = useMemo(() => groupPredictions(rows, !historical), [rows, historical]);
  const selected = rows.find(row => row.id === predictionId) ?? groups[0]?.rows[0];
  const selectedGroupId = selected?.research_evidence?.prediction_group_id ?? null;

  const allBindings = bindings.data?.bindings ?? NO_BINDINGS;
  const inactiveCount = allBindings.filter(binding => !activeBinding(binding) || !binding.providerCode || !binding.model).length;
  const { models, unconfigured } = useMemo(
    () => groupBindings(includeInactive ? allBindings : allBindings.filter(activeBinding)),
    [allBindings, includeInactive],
  );
  const chosenBindingKey = bindingKey && models.has(bindingKey) ? bindingKey : models.keys().next().value;
  const modelBindings = (chosenBindingKey && models.get(chosenBindingKey)) || NO_BINDINGS;

  const state = overview.data?.models.find(row => row.code === selected?.model_name);
  const graph = useMemo(
    () => mode === 'prediction' ? selected ? predictionGraph(selected, state) : { nodes: [], edges: [] } : bindingGraph(modelBindings),
    [mode, selected, state, modelBindings],
  );
  const node = graph.nodes.find(row => row.key === nodeKey)
    ?? graph.nodes.find(row => row.kind === 'output' || row.kind === 'llm')
    ?? graph.nodes[0];

  useEffect(() => {
    if (predictionId !== null && !rows.some(row => row.id === predictionId)) {
      setPredictionIds(previous => previous[scope] === predictionId ? { ...previous, [scope]: null } : previous);
    }
  }, [rows, predictionId, scope]);
  useEffect(() => {
    setNodeKey(current => graph.nodes.some(row => row.key === current) ? current : null);
  }, [graph]);

  useEffect(()=>{
    if(mode!=='prediction'||!selected||!selectedGroupId){setGroupContext({groupId:selectedGroupId,data:null,loading:false,error:null});return;}
    let current=true;
    setGroupContext({groupId:selectedGroupId,data:null,loading:true,error:null});
    const expected={groupId:selectedGroupId,matchId:selected.match_id,modelVersionId:selected.research_evidence?.model_version_id??0,playType:selected.play_type,predictTime:selected.predict_time,featureSnapshotId:selected.research_evidence?.feature_snapshot_id??null};
    api.predictionGroupFeatureContext(selectedGroupId)
      .then(value=>checkedPredictionGroupContext(value,expected))
      .then(data=>{if(current)setGroupContext({groupId:selectedGroupId,data,loading:false,error:null});})
      .catch(reason=>{if(current)setGroupContext({groupId:selectedGroupId,data:null,loading:false,error:reason instanceof Error?reason.message:'读取失败'});});
    return ()=>{current=false;};
  },[mode,selected?.id,selectedGroupId,selected?.match_id,selected?.play_type,selected?.predict_time,selected?.research_evidence?.model_version_id,selected?.research_evidence?.feature_snapshot_id]);

  const distinctRows = groups.flatMap(group => group.rows);
  const comparison = selected ? compareOutputs(selected, distinctRows) : null;
  const reasons = selected ? [...new Set(distinctRows
    .filter(row => row.id !== selected.id && row.match_id === selected.match_id)
    .map(row => comparisonReason(selected, row)).filter((reason): reason is string => !!reason))] : [];
  const selectedContext = groupContext.groupId === selectedGroupId ? groupContext : {
    groupId: selectedGroupId, data: null, loading: !!selectedGroupId, error: null,
  };
  const choosePrediction = (id: number) => {
    setPredictionIds(previous => ({ ...previous, [scope]: id }));
    setNodeKey(null);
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

  function changeScope(next: boolean) {
    setHistorical(next);
    setNodeKey(null);
  }

  return <section className="mr-panel" aria-labelledby="model-research-title">
    <header><div><span className="appearance-eyebrow">模型研究</span><h2 id="model-research-title">模型关系与证据</h2></div><p>节点大小与位置仅用于导航；概率、命中率、Brier、LogLoss 与样本保留二维展示。ROI 与回撤使用独立回测口径；本场景不合成覆盖率或排名。</p></header>
    <div className="mr-modes" aria-label="模型研究数据类型">
      <button type="button" aria-pressed={mode === 'prediction'} onClick={() => { setMode('prediction'); setNodeKey(null); }}>统计预测记录</button>
      <button type="button" aria-pressed={mode === 'llm'} onClick={() => { setMode('llm'); setNodeKey(null); }}>语言模型绑定</button>
    </div>
    <p><a href="#/backtest">查看回测 ROI 与回撤</a> · <a href="#/analysis?section=models">打开单场解释与特征分析</a></p>
    {mode === 'prediction' ? <>
      <ReadStatus label="预测记录" resource={{ loading, error, receivedAt, refresh: onRefresh }} />
      <ReadStatus label="模型目录" resource={overview} />
      <div className="mr-modes" aria-label="预测记录范围">
        <button type="button" aria-pressed={!historical} onClick={() => changeScope(false)}>近期预测</button>
        <button type="button" aria-pressed={historical} onClick={() => changeScope(true)}>历史预测</button>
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
      </> : <p>从近期有预测的最多 6 场比赛读取有效组，同组的原始选项可展开。</p>}
    </> : <ReadStatus label="语言模型绑定" resource={bindings} />}
    <div className="mr-layout">
      <div>
        {mode === 'prediction' ? <>
          <ResearchPredictionList key={String(historical)} groups={groups} selectedId={selected?.id} onSelect={choosePrediction} />
          {rows.length === 0 && (historical
            ? history.rows && <p role="status">未找到符合条件的历史预测</p>
            : <p role="status">{loading ? '正在读取预测记录' : error ? '预测证据未知，请重试' : '暂无预测记录'}</p>)}
        </> : <>
          {models.size > 0 && <label className="mr-field">研究语言模型
            <select value={chosenBindingKey ?? ''} onChange={event => { setBindingKey(event.target.value); setNodeKey(null); }}>
              {[...models].map(([key, agents]) => <option key={key} value={key}>{agents[0].providerName || agents[0].providerCode} · {agents[0].model}</option>)}
            </select>
          </label>}
          {modelBindings.length > 0 && <ul className="mr-agents" aria-label="使用此模型的 Agent">
            {modelBindings.map(binding => <li key={binding.agentCode}>{binding.agentName || binding.agentCode} · {activeBinding(binding) ? '启用' : '停用'}</li>)}
          </ul>}
          {!models.size && <p>{bindings.error ? '绑定证据未知' : bindings.loading ? '正在读取绑定' : inactiveCount ? '暂无启用绑定' : '暂无绑定配置'}</p>}
          {inactiveCount > 0 && <>
            <button type="button" aria-expanded={includeInactive} onClick={() => setIncludeInactive(current => !current)}>
              {includeInactive ? '收起' : '显示'}停用或未配置的绑定（{inactiveCount}）
            </button>
            {includeInactive && unconfigured.length > 0 && <ul className="mr-agents" aria-label="未配置模型的 Agent">
              {unconfigured.map(binding => <li key={binding.agentCode}>{binding.agentName || binding.agentCode} · 未配置</li>)}
            </ul>}
          </>}
        </>}
      </div>
      <div>
        <p className="mr-legend">方柱：预测模型/版本 · 扁块：快照、特征类别与输出 · 球形：语言模型 · 菱形：Agent · 虚线：当前配置说明 · 描边：已选择</p>
        {graph.nodes.length > 0 ? <SceneViewport subject="模型研究" fallback={<p>使用二维节点和预测记录继续研究</p>}>{(active, onFailure) => <Suspense fallback={<p>正在加载模型关系场景，二维研究可继续使用</p>}><ResearchScene graph={graph} selectedKey={node?.key ?? null} onSelect={key => { if (graph.nodes.some(row => row.key === key)) setNodeKey(key); }} active={active} onFailure={onFailure} /></Suspense>}</SceneViewport> : <p role="status">{mode === 'prediction' && selected ? `场景未加载：${evidenceReason(selected)}` : '缺少完整关联证据，使用二维记录查看'}</p>}
        <div className="mr-nodes" aria-label="二维关系节点">{graph.nodes.map(row => <button type="button" key={row.key} aria-pressed={row.key === node?.key} onClick={() => setNodeKey(row.key)}>{row.label}</button>)}</div>
        {node && <div className="mr-selection" role="status"><strong>已选择：{node.label}</strong><p>{node.detail}</p></div>}
        {selected && mode === 'prediction' && <>
          <p>原始预测 #{selected.id} · {modelNameLabel(selected.model_name)} · 版本 #{selected.research_evidence?.model_version_id ?? '未知'} · {selected.research_evidence?.signal_kind ? SIGNAL_LABELS[selected.research_evidence.signal_kind] : '预测来源未记录'}</p>
          {selected.research_evidence?.valid_prematch === false && <p role="status">这条存档记录未通过赛前校验。</p>}
          <p>当前模型目录版本 {state?.version ?? '未读取'} 仅作配置参考；历史预测使用记录中的真实版本。实际推荐与彩票策略关联：证据未提供。</p>
          <table aria-label="选中预测指标"><thead><tr><th>原始概率</th><th>最终概率</th><th>市场概率</th><th>EV</th><th>置信度</th></tr></thead><tbody><tr><td>{metric(selected.raw_model_probability, true)}</td><td>{metric(selected.model_probability, true)}</td><td>{metric(selected.market_probability, true)}</td><td>{metric(selected.ev)}</td><td>{metric(selected.confidence, true)}</td></tr></tbody></table>
        </>}
      </div>
    </div>
    {mode==='prediction'&&selected&&<section className="mr-run-context" aria-labelledby="mr-run-context-title"><h3 id="mr-run-context-title">本条预测的 run 输入引用</h3>{!selectedGroupId?<p role="status">该条预测没有 run-aware 预测组 ID，无法追溯 run 级观测批次；不以当前最新批次代替。</p>:selectedContext.loading?<p role="status">正在读取该预测组保存的输入上下文…</p>:selectedContext.error?<p role="alert">预测组上下文读取失败：{selectedContext.error}</p>:selectedContext.data?.context_status==='invalid_integrity'?<p role="alert">预测组完整性校验失败，已拒绝展示其输入上下文。</p>:selectedContext.data?.context_status==='not_recorded'?<p role="status">该预测组未记录 P107 run 级上下文（旧版 manifest）；不能据此推断是否使用了 P104。</p>:selectedContext.data?.feature_context?<><p>预测组 {selectedContext.data.group_id} · run {selectedContext.data.run_id} · 模型版本 #{selectedContext.data.model_version_id} · cutoff {selectedContext.data.predict_time}</p><dl className="mr-context-grid"><div><dt>旧特征快照</dt><dd>{selectedContext.data.feature_context.legacy_feature_snapshot_id?`#${selectedContext.data.feature_context.legacy_feature_snapshot_id}`:'未记录'}</dd></div><div><dt>P104 批次</dt><dd>{selectedContext.data.feature_context.observation_batch.status==='complete'?`P104 批次 #${selectedContext.data.feature_context.observation_batch.id}`:selectedContext.data.feature_context.observation_batch.status==='read_failed'?'读取失败':'无完整批次'}</dd></div><div><dt>批次 cutoff</dt><dd>{selectedContext.data.feature_context.observation_batch.cutoff_as_of??'—'}</dd></div><div><dt>批次状态 / Schema</dt><dd>{selectedContext.data.feature_context.observation_batch.status} · {selectedContext.data.feature_context.observation_batch.feature_schema_version??'—'}</dd></div><div><dt>字段计数</dt><dd>{selectedContext.data.feature_context.observation_batch.value_fields_count} 有值 / {selectedContext.data.feature_context.observation_batch.feature_fields_count} 已记录 / {selectedContext.data.feature_context.observation_batch.required_fields_count} 必需</dd></div><div><dt>存储 hash</dt><dd>{selectedContext.data.feature_context.observation_batch.content_hash?`${selectedContext.data.feature_context.observation_batch.content_hash.slice(0,12)}…（未在此重算）`:'—'}</dd></div></dl><p className="mr-context-boundary">仅为输入上下文记录，未参与本次概率计算。</p></>:null}</section>}
    {mode === 'prediction' && selected && comparison && <section className="mr-comparison" aria-labelledby="mr-comparison-title">
      <h3 id="mr-comparison-title">同口径输出对照</h3>
      <p>对照同赛事、玩法、原始选项、预测时刻、特征与赔率快照。</p>
      {comparison.rows.length > 0 ? <div className="mr-table-scroll"><table aria-label="同口径模型概率"><thead><tr><th>模型</th><th>记录/版本</th><th>最终概率</th></tr></thead><tbody>{comparison.rows.map(row =>
        <tr key={row.id}><th>{modelNameLabel(row.model_name)}</th><td><button type="button" onClick={() => choosePrediction(row.id)}>#{row.id} / {row.research_evidence?.model_version}</button></td><td>{metric(row.model_probability, true)}</td></tr>,
      )}</tbody></table></div> : <p role="status">不可比较：{evidenceReason(selected) || '缺少至少两个模型的唯一同口径输出'}。</p>}
      {comparison.conflicts.length > 0 && <p role="status">同口径有多条记录：{comparison.conflicts.map(modelNameLabel).join('、')}。可在预测组中查看各自的原始证据。</p>}
      {reasons.length > 0 && <p>其他已获取记录的不可比原因：{reasons.join('；')}。</p>}
    </section>}
  </section>;
}
