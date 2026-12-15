import type { Prediction } from '../../core/types';

export function checkedResearchPredictions(value: { predictions: Prediction[] }) {
  const rows = value?.predictions;
  if (!Array.isArray(rows) || rows.some(row => !row || !positive(row.id) || !positive(row.match_id)
    || [row.model_name, row.play_type, row.option_code, row.predict_time, row.home_team, row.away_team].some(item => typeof item !== 'string')
    || [row.raw_model_probability, row.model_probability, row.market_probability, row.fair_odds, row.ev, row.confidence]
      .some(item => item !== null && (typeof item !== 'number' || !Number.isFinite(item))))
    || new Set(rows.map(row => row.id)).size !== rows.length) throw new Error('预测记录身份或指标格式不正确');
  return rows;
}

export const CATEGORY_LABELS: Record<string, string> = {strength:'球队实力',lineup:'阵容',absence:'伤停',rest:'赛程与休息',travel:'旅行与地理',weather:'天气',motivation:'战意',tournament:'赛制'};
const positive = (value: unknown): value is number => Number.isSafeInteger(value) && Number(value)>0;
const text = (value: unknown): value is string => typeof value==='string' && !!value.trim();
function clock(value: unknown) {
  if (typeof value!=='string' || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?$/.test(value)) return null;
  const zoned = /(?:Z|[+-]\d{2}:\d{2})$/.test(value);
  const time = Date.parse(zoned ? value : `${value}Z`);
  return Number.isFinite(time) ? {time,zoned} : null;
}
function before(snapshot: unknown, prediction: unknown) {
  const a=clock(snapshot), b=clock(prediction);
  return !!a && !!b && a.zoned===b.zoned && a.time<=b.time;
}
export function evidenceReason(row: Prediction): string | null {
  const e=row.research_evidence;
  if (!positive(row.id) || !positive(row.match_id) || !text(row.model_name) || !text(row.play_type) || !text(row.option_code) || !clock(row.predict_time) || !e || !positive(e.model_version_id) || !text(e.model_version) || !text(e.model_type)) return '版本或预测身份的证据缺失';
  if (!positive(e.feature_snapshot_id) || !positive(e.odds_snapshot_id) || !text(e.feature_version) || !Array.isArray(e.feature_categories) || e.feature_categories.some(key=>!Object.prototype.hasOwnProperty.call(CATEGORY_LABELS,key))) return '特征或赔率快照证据缺失';
  if (!before(e.feature_snapshot_time,row.predict_time) || !before(e.odds_snapshot_time,row.predict_time)) return '快照时刻缺失、晚于预测或时区口径不同';
  return null;
}
export function comparisonReason(left: Prediction, right: Prediction): string | null {
  const missing=evidenceReason(left) || evidenceReason(right);
  if (missing) return missing;
  if (left.match_id!==right.match_id) return '赛事不同';
  if (left.play_type!==right.play_type) return '玩法不同';
  if (left.option_code!==right.option_code) return '原始选项不同';
  if (left.predict_time!==right.predict_time) return '预测时刻不同';
  const a=left.research_evidence!,b=right.research_evidence!;
  if (a.valid_prematch === false || b.valid_prematch === false) return '未通过赛前校验';
  if (a.market_variant != null && b.market_variant != null && a.market_variant !== b.market_variant) return '盘口不同';
  if (a.feature_snapshot_id!==b.feature_snapshot_id || a.feature_version!==b.feature_version || a.feature_snapshot_time!==b.feature_snapshot_time) return '特征快照不同';
  if (a.odds_snapshot_id!==b.odds_snapshot_id || a.odds_snapshot_time!==b.odds_snapshot_time) return '赔率快照不同';
  if ([left.model_probability,right.model_probability].some(p=>typeof p!=='number'||!Number.isFinite(p)||p<0||p>1)) return '概率缺失或非法';
  return null;
}
export function compareOutputs(selected: Prediction, rows: Prediction[]) {
  const matches=rows.filter(row=>!comparisonReason(selected,row));
  const seen = new Set<string>();
  const conflicts = new Set<string>();
  for (const row of matches) {
    if (seen.has(row.model_name)) conflicts.add(row.model_name);
    seen.add(row.model_name);
  }
  const unique = matches.filter(row => !conflicts.has(row.model_name));
  return { rows: unique.length >= 2 ? unique : [], conflicts: [...conflicts] };
}

export type PredictionGroup = { key: string; rows: Prediction[]; fallbacks: PredictionGroup[] };

function predictionGroupKey(row: Prediction) {
  const evidence = row.research_evidence;
  if (text(evidence?.prediction_group_id)) {
    return JSON.stringify([
      'group', evidence.prediction_group_id, row.model_name, evidence.model_version_id,
      row.match_id, row.play_type, row.predict_time, evidence.market_variant,
    ]);
  }
  if (row.play_type !== 'rqspf' && positive(evidence?.model_version_id) && clock(row.predict_time)) {
    return JSON.stringify([
      'legacy', row.model_name, evidence!.model_version_id, row.match_id, row.play_type,
      row.predict_time, evidence!.feature_snapshot_id,
    ]);
  }
  return `prediction:${row.id}`;
}

function marketIdentity(group: PredictionGroup, signal: 'market_baseline' | 'market_fallback') {
  const first = group.rows[0];
  const evidence = first.research_evidence;
  if (!evidence?.prediction_group_id || evidence.group_option_count !== group.rows.length
    || typeof evidence.market_variant !== 'string' || !clock(first.predict_time)) return null;

  const options = new Map<string, readonly [string, number, string, number]>();
  for (const row of group.rows) {
    const item = row.research_evidence;
    const probability = row.model_probability;
    if (!item || item.signal_kind !== signal || item.valid_prematch !== true
      || item.market_variant !== evidence.market_variant || item.model_version_id !== evidence.model_version_id
      || row.model_name !== first.model_name || row.match_id !== first.match_id
      || row.play_type !== first.play_type || row.predict_time !== first.predict_time
      || options.has(row.option_code) || !positive(item.odds_snapshot_id) || !item.odds_snapshot_time
      || !before(item.odds_snapshot_time, row.predict_time)
      || typeof probability !== 'number' || !Number.isFinite(probability) || probability < 0 || probability > 1) return null;
    options.set(row.option_code, [row.option_code, item.odds_snapshot_id!, item.odds_snapshot_time, probability]);
  }
  return JSON.stringify([first.match_id, first.play_type, first.predict_time, evidence.market_variant, [...options.keys()].sort().map(option => options.get(option))]);
}

export function groupPredictions(rows: Prediction[], foldMarket = true): PredictionGroup[] {
  const groups = new Map<string, PredictionGroup>();
  for (const row of rows) {
    const key = predictionGroupKey(row);
    const existing = groups.get(key);
    if (existing) existing.rows.push(row);
    else groups.set(key, { key, rows: [row], fallbacks: [] });
  }
  const all = [...groups.values()];
  if (!foldMarket) return all;

  const marketGroups = new Map<string, PredictionGroup | null>();
  for (const group of all) {
    if (group.rows[0].model_name !== 'market_baseline') continue;
    const identity = marketIdentity(group, 'market_baseline');
    if (identity) marketGroups.set(identity, marketGroups.has(identity) ? null : group);
  }
  return all.filter(group => {
    if (group.rows[0].model_name === 'market_baseline') return true;
    const identity = marketIdentity(group, 'market_fallback');
    const baseline = identity && marketGroups.get(identity);
    if (!baseline) return true;
    baseline.fallbacks.push(group);
    return false;
  });
}

export function metric(value: unknown, percent=false) { return typeof value==='number'&&Number.isFinite(value) && (!percent || (value>=0&&value<=1)) ? percent ? `${(value*100).toFixed(1)}%` : value.toFixed(4) : '—'; }
