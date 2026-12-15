import { CURRENT_METHODOLOGY_VERSION } from './BacktestComparison';
import { validDay } from './BacktestPeriods';

const unused = ['league_ids', 'risk_levels', 'confidence_min', 'model_ids', 'vote_directions', 'ev_max'];
const known = new Set([...unused, 'methodology_version', 'name', 'description', 'play_types', 'model_names',
  'walk_forward', 'train_window_days', 'test_window_days', 'step_days', 'stake_per_bet',
  'time_start', 'time_end', 'odds_min', 'odds_max', 'ev_min', 'min_model_prob', 'signal_strength']);
const date = (v: unknown): v is string | null => v === null || (typeof v === 'string' && !v.startsWith('0000') && validDay(v));
const odds = (v: unknown) => v === null || (typeof v === 'number' && v > 1 && v <= 1e6);

// The two percentage inputs accept hundredths of a percentage point.
function percentage(n: number) {
  const value = Math.round(n * 10000) / 100;
  return value / 100 === n ? String(value) : null;
}

export function reuseConditions(c?: Record<string, unknown> | null) {
  if (c?.methodology_version !== CURRENT_METHODOLOGY_VERSION) return '计算版本不同或未记录';
  if (!Array.isArray(c.play_types) || c.play_types.length !== 1 || c.play_types[0] !== 'spf')
    return '新建回测只支持胜平负';
  // Scheduled runs save 365/365/30, but whole-period calculations never use windows.
  const windows = [c.train_window_days, c.test_window_days, c.step_days];
  const compatibleWindows = c.walk_forward === false
    ? windows.every(n => typeof n === 'number' && Number.isInteger(n) && n > 0 && n <= 36500)
    : c.train_window_days === 365 && c.test_window_days === 90 && c.step_days === 90;
  if (Object.keys(c).some(k => !known.has(k)) || unused.some(k => c[k] !== null)
    || c.stake_per_bet !== 1 || !compatibleWindows)
    return '有额外条件或缺少设置，当前表单无法完整还原';
  const names = c.model_names;
  if (!Array.isArray(names) || !names.length || names.length > 100
    || names.some(n => typeof n !== 'string' || !n || n.length > 200 || n.trim() !== n || /[,，\r\n]/.test(n)))
    return '无法还原原来的模型名单';
  const signalStrength = c.signal_strength;
  if (!date(c.time_start) || !date(c.time_end)
    || (c.time_start && c.time_end && (c.time_start > c.time_end
      || Date.parse(c.time_end) - Date.parse(c.time_start) > 36500 * 86400000))
    || !odds(c.odds_min) || !odds(c.odds_max) || (c.odds_min && c.odds_max && c.odds_min > c.odds_max)
    || typeof c.walk_forward !== 'boolean' || typeof c.min_model_prob !== 'number'
    || (signalStrength !== 'strong' && signalStrength !== 'weak' && signalStrength !== 'all')
    || c.min_model_prob < 0 || c.min_model_prob > (signalStrength === 'weak' ? .4 : 1)
    || (c.ev_min !== null && (typeof c.ev_min !== 'number' || c.ev_min < -1 || c.ev_min > 1e6)))
    return '日期、赔率或概率等条件缺失或无效';
  const evMin = c.ev_min === null ? '' : percentage(c.ev_min);
  const minModelProb = percentage(c.min_model_prob);
  if (evMin === null || minModelProb === null) return '百分比精度超出表单范围';
  return {
    modelNames: names.join(', '), timeStart: c.time_start ?? '', timeEnd: c.time_end ?? '',
    oddsMin: String(c.odds_min ?? ''), oddsMax: String(c.odds_max ?? ''), evMin, minModelProb,
    signalStrength, walkForward: c.walk_forward,
  };
}
