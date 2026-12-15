import PlayObservations, { type HistorySource } from './PlayObservations';
import ConditionView from './ConditionView';
import { useEffect, useRef, useState } from 'react';
import { useLanguage } from '../../app/LanguageContext';
import { api } from '../../core/apiClient';
import type { CalibrationData, ModelCompareData } from '../../core/types';
import MatchComparison, { score } from './MatchComparison';
import CalibrationSummary from './CalibrationSummary';
import Card from '../../shared/components/Card';
import { modelNameLabel } from '../../shared/constants';

type DiagnosticTab = 'calibration' | 'condition' | 'comparison' | 'combos';

interface ModelDiagnosticsPanelProps { modelNames: string[]; source?: HistorySource }

export default function ModelDiagnosticsPanel({ modelNames, source }: ModelDiagnosticsPanelProps) {
  const { language, translate } = useLanguage();
  const [tab, setTab] = useState<DiagnosticTab>('calibration');
  const conditionTab = useRef<HTMLButtonElement>(null);
  const [selection, setModelName] = useState('');
  const modelName = modelNames.includes(selection) ? selection : modelNames[0] ?? '';
  const [retry, setRetry] = useState(0);
  const [result, setResult] = useState<{ key: string; data: ModelDiagnosticsPanelData }>();
  const key = JSON.stringify([tab, modelName, retry]);

  useEffect(() => {
    if (tab === 'combos' || tab === 'condition' || (tab === 'calibration' && !modelName)) return;
    let active = true;
    const request = tab === 'calibration'
      ? api.analysis.calibration({ model_name: modelName })
      : api.analysis.modelCompare();
    request.then(data => {
      if (!active) return;
      if (data.status !== 'ok' || ('bins' in data && data.model_name !== modelName)) throw new Error();
      setResult({ key, data });
    }).catch(() => { if (active) setResult({ key, data: null }); });
    return () => { active = false; };
  }, [key, tab, modelName]);

  const tabs: Array<[DiagnosticTab, string]> = [['calibration', '预测概率准吗？'], ['condition', '不同情况下的误差'], ['comparison', '模型对比'], ['combos', '玩法观察']];
  return (
    <Card title={translate('模型诊断')} className="model-diagnostics-panel" action={<a className="model-diagnostics-link" href="#/analysis?section=models">{translate('打开单场解释与特征重要性')} →</a>}>
      <div className="model-diagnostics-tabs" role="tablist" aria-label={translate('模型诊断视图')}>
        {tabs.map(([key, label]) => <button ref={key === 'condition' ? conditionTab : undefined} type="button" role="tab" aria-selected={tab === key} className={tab === key ? 'is-active' : ''} onClick={() => setTab(key)} key={key}>{translate(label)}</button>)}
      </div>
      <div className="model-diagnostics-controls">
        {tab === 'calibration' && modelName && <label>{translate('模型')}<select value={modelName} onChange={(event) => setModelName(event.target.value)}>{modelNames.map((model) => <option value={model} key={model}>{translate(modelNameLabel(model))}</option>)}</select></label>}
      </div>
      {tab === 'combos' ? (source ? <PlayObservations {...source} /> : <p>{translate('暂无数据')}</p>) :
        tab === 'condition' ? <ConditionView initialModel={modelName} /> : tab === 'calibration' && !modelName ? <div className="model-panel-state">{translate('暂无可供比较的模型')}</div> : result?.key !== key ? <div className="model-panel-state">{translate('加载中...')}</div> : !result.data ? <div className="model-panel-error" role="alert"><span>{translate('诊断数据加载失败')}</span><button type="button" className="fqp-btn fqp-btn-secondary" onClick={() => setRetry(value => value + 1)}>{translate('重试')}</button></div> : (
        tab === 'calibration' ? <CalibrationSummary data={result.data as CalibrationData} onCompare={() => {
          setTab('condition');
          conditionTab.current?.focus();
        }} /> : <DiagnosticResult tab={tab} data={result.data} language={language} />
      )}
    </Card>
  );
}

function DiagnosticResult({ tab, data, language }: { tab: DiagnosticTab; data: ModelDiagnosticsPanelData; language: 'zh-CN' | 'en' }) {
  const { translate } = useLanguage();
  if (!data) return <div className="model-panel-state">{translate('暂无数据')}</div>;
  if (tab === 'comparison') {
    const comparison = data as ModelCompareData;
    if (!comparison.models.length) return <p>{translate('暂无可供比较的模型')}</p>;
    return <>
      <MatchComparison data={comparison} />
      <details className="comparison-details">
        <summary>{language === 'en' ? 'All matches per model (different coverage)' : '查看各模型的全部评估记录（比赛范围可能不同）'}</summary>
        <div className="model-metrics-table-wrap">
          <table className="model-metrics-table" aria-label={translate('模型横向对比')}>
            <thead><tr><th>{translate('模型')}</th><th>{translate('独立比赛')}</th><th>Brier ↓</th><th>Log Loss ↓</th><th>{translate('市场概率变化')}</th><th>{translate('模型收盘优势')}</th></tr></thead>
            <tbody>{[...comparison.models].sort((a, b) => a.name.localeCompare(b.name)).map(model =>
              <tr key={model.name}><th scope="row">{translate(modelNameLabel(model.name))}</th><td>{model.n_predictions}</td>
                <td>{score(model.brier)}</td><td>{score(model.log_loss)}</td><td>{score(model.market_probability_move)}</td><td>{score(model.closing_edge)}</td>
              </tr>)}</tbody>
          </table>
        </div>
      </details>
    </>;
  }
  return null;
}

type ModelDiagnosticsPanelData = CalibrationData | ModelCompareData | null;
