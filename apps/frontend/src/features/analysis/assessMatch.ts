import type { TodayMatch } from '../../core/types';
import { formatMatchTime } from '../../shared/utils';

const dimensions = {
  odds: '赔率', team_mapping: '球队身份', team_profile: '近期表现', lineup: '阵容',
  injury: '伤停',
};
const legacy = { rotation: '轮换', travel: '旅途', weather: '天气',
  motivation: '战意', tournament: '赛事背景',
};

export function dimensionNotes(status: TodayMatch['dimension_status']) {
  const historical = status && Object.keys(legacy).some(key => key in status);
  const entries = Object.entries(historical ? { ...dimensions, ...legacy } : dimensions);
  const labels = (state: string) => entries
    .filter(([key]) => status?.[key] === state)
    .map(([, name]) => name);
  const missing = labels('missing');
  const partial = labels('partial');
  const known = missing.length + partial.length + labels('available').length;
  const notes = [];
  if (missing.length) notes.push('缺少' + missing.join('、') + '。');
  if (partial.length) notes.push(partial.join('、') + '仅有部分资料。');
  if (known < entries.length) notes.push(known ? '其余项目状态未知。' : '暂无分类明细，无法确认具体缺项。');
  return notes;
}

export function assessMatch(match: TodayMatch) {
  const notes = [];
  if (match.odds_count === 0) notes.push('暂无官方赔率记录，无法核对市场概率。');
  if (match.snapshot_time === null) {
    notes.push('尚未生成资料，暂时无法核对赛前信息。');
  } else {
    notes.push(...dimensionNotes(match.dimension_status));
    if (match.snapshot_time && formatMatchTime(match.snapshot_time) >= formatMatchTime(match.kickoff_time)) {
      notes.push('最新记录在开赛时或之后生成，不能用来判断赛前情况。');
    }
  }
  return { match, notes };
}
