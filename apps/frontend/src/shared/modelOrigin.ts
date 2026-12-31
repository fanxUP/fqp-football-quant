import type { PredictionResearchEvidence } from '../core/types';

type Origin = PredictionResearchEvidence['source_category'];
type Signal = {model_name: string; source_category?: Origin; research_evidence?: PredictionResearchEvidence};

export function origin(row: Signal) {
  const recorded = row.research_evidence?.source_category ?? row.source_category;
  if (recorded && !['unknown','independent'].includes(recorded)) return recorded;
  if (row.model_name === 'market_baseline') return 'baseline';
  return recorded ?? 'unknown';
}

export function originLabel(rows: Signal[]) {
  const sources = new Set(rows.map(origin));
  if (sources.size !== 1) return '来源混合或待核';
  return { baseline: '市场基线', independent: '独立判断', projection: '比分推算',
    derived: '市场衍生', fallback: '市场回退', unknown: '来源待核' }[origin(rows[0])];
}
