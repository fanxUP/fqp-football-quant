import { useState } from 'react';
import type { Prediction } from '../../core/types';
import { modelNameLabel, optionLabel, playTypeLabel } from '../../shared/constants';
import type { PredictionGroup } from './research';

const PAGE_SIZE = 10;

function containsPrediction(group: PredictionGroup, id: number | undefined) {
  return group.rows.some(row => row.id === id);
}

function PredictionOptions({ rows, selectedId, onSelect }: {
  rows: Prediction[];
  selectedId: number | undefined;
  onSelect: (id: number) => void;
}) {
  return (
    <div className="mr-options">
      {rows.map(row => (
        <button key={row.id} type="button" aria-pressed={row.id === selectedId} onClick={() => onSelect(row.id)}>
          {optionLabel(row.play_type, row.option_code)} · #{row.id}
        </button>
      ))}
    </div>
  );
}

export default function ResearchPredictionList({ groups, selectedId, onSelect }: {
  groups: PredictionGroup[];
  selectedId: number | undefined;
  onSelect: (id: number) => void;
}) {
  const [pagination, setPagination] = useState({ model: '', page: 0 });
  const modelNames = [...new Set(groups.map(group => group.rows[0].model_name))];
  const selection = groups.find(group => containsPrediction(group, selectedId)
    || group.fallbacks.some(fallback => containsPrediction(fallback, selectedId)));
  const model = selection?.rows[0].model_name ?? modelNames[0];
  const visibleGroups = groups.filter(group => group.rows[0].model_name === model);
  const pageCount = Math.ceil(visibleGroups.length / PAGE_SIZE);
  const page = pagination.model === model ? Math.min(pagination.page, pageCount - 1) : 0;
  const groupsOnPage = visibleGroups.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);
  if (!model) return null;

  return (
    <>
      <label className="mr-field">研究模型
        <select value={model} onChange={event => {
          const next = groups.find(group => group.rows[0].model_name === event.target.value);
          if (next) {
            setPagination({ model: event.target.value, page: 0 });
            onSelect(next.rows[0].id);
          }
        }}>
          {modelNames.map(name => <option key={name} value={name}>{modelNameLabel(name)}</option>)}
        </select>
      </label>
      <div className="mr-list" aria-label="研究预测组">
        {groupsOnPage.map(group => {
          const first = group.rows[0];
          const evidence = first.research_evidence;
          return (
            <details key={group.key} open={group === selection || undefined}>
              <summary>
                <strong>{first.home_team} — {first.away_team}</strong>
                <span>{playTypeLabel(first.play_type)}{evidence?.market_variant ? ` · ${evidence.market_variant}` : ''} · {first.predict_time}</span>
                <small>版本 {evidence?.model_version ?? '未知'} · {evidence?.prediction_group_id ? '预测组' : '旧记录'}</small>
              </summary>
              <PredictionOptions rows={group.rows} selectedId={selectedId} onSelect={onSelect} />
              {group.fallbacks.length > 0 && (
                <details className="mr-fallbacks" open={group.fallbacks.some(fallback => containsPrediction(fallback, selectedId)) || undefined}>
                  <summary>市场回退 · {new Set(group.fallbacks.map(fallback => fallback.rows[0].model_name)).size} 个模型</summary>
                  {group.fallbacks.map(fallback => (
                    <div key={fallback.key} className="mr-fallback">
                      <strong>{modelNameLabel(fallback.rows[0].model_name)}</strong>
                      <PredictionOptions rows={fallback.rows} selectedId={selectedId} onSelect={onSelect} />
                    </div>
                  ))}
                </details>
              )}
            </details>
          );
        })}
      </div>
      {pageCount > 1 && (
        <nav className="mr-controls" aria-label="预测组分页">
          <button type="button" disabled={page === 0} onClick={() => setPagination({ model, page: page - 1 })}>上一页</button>
          <span>{page + 1} / {pageCount}</span>
          <button type="button" disabled={page + 1 >= pageCount} onClick={() => setPagination({ model, page: page + 1 })}>下一页</button>
        </nav>
      )}
    </>
  );
}
