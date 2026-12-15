import type { OddsMovementPoint } from '../../core/types';

export const spFormat = new Intl.NumberFormat('zh-CN', { useGrouping: false, minimumFractionDigits: 2, maximumFractionDigits: 4 });

type Snapshot = { point: OddsMovementPoint; time: number };
type Range = { first: Snapshot; last: Snapshot };
export const SPF_COLUMNS = [
  { code: 'h', label: '主胜' }, { code: 'd', label: '平局' }, { code: 'a', label: '客胜' },
];

export function buildOptionRanges(data: readonly OddsMovementPoint[], playType: string) {
  const options = new Map<string, { latest: Range; lines: Map<number | null, Range> }>();
  for (const point of data) {
    const time = Date.parse(point.snapshot_time);
    const snapshot = { point, time };
    const line = playType === 'rqspf' ? point.handicap ?? null : null;
    const existing = options.get(point.option_code);
    const range = existing?.lines.get(line) ?? { first: snapshot, last: snapshot };
    if (time < range.first.time || (time === range.first.time && point.snapshot_id > range.first.point.snapshot_id)) range.first = snapshot;
    if (isLater(snapshot, range.last)) range.last = snapshot;
    if (existing) {
      existing.lines.set(line, range);
      if (isLater(range.last, existing.latest.last)) existing.latest = range;
    } else {
      options.set(point.option_code, { latest: range, lines: new Map([[line, range]]) });
    }
  }

  return new Map(Array.from(options, ([code, { latest }]) => [code, latest]));
}

function isLater(candidate: Snapshot, reference: Snapshot) {
  return candidate.time > reference.time
    || (candidate.time === reference.time && candidate.point.snapshot_id > reference.point.snapshot_id);
}

export function change(first: number, last: number) {
  // SP is stored to four decimal places; compare integer units at the tier boundaries.
  const opening = Math.round(first * 10_000);
  const delta = Math.round(last * 10_000) - opening;
  if (!delta) return { direction: 'flat', strength: 0, label: '持平' };
  const scaledDelta = Math.abs(delta) * 100;
  const magnitude = scaledDelta / opening;
  return {
    direction: delta > 0 ? 'up' : 'down',
    strength: scaledDelta >= opening * 15 ? 3 : scaledDelta >= opening * 5 ? 2 : 1,
    label: `${delta > 0 ? '↑' : '↓'} ${magnitude < 0.1 ? '<0.1' : magnitude.toFixed(1)}%`,
  };
}

export function summarizeOdds(series: readonly OddsMovementPoint[], play: string) {
  const ranges = buildOptionRanges(series, play);
  let largest: { label: string; first: Snapshot; last: Snapshot; movement: ReturnType<typeof change>; magnitude: number } | undefined;
  for (const [code, { first, last }] of ranges) {
    if (first.time === last.time || (play === 'rqspf' && !Number.isFinite(last.point.handicap))) continue;
    const movement = change(first.point.sp_value, last.point.sp_value);
    const magnitude = Math.abs(last.point.sp_value - first.point.sp_value) / first.point.sp_value;
    if (largest && largest.magnitude >= magnitude) continue;
    const label = (play === 'spf' && SPF_COLUMNS.find(item => item.code === code)?.label) || last.point.option_name || code;
    const line = last.point.handicap;
    largest = { label: play === 'rqspf' && line != null ? `${label}（主队 ${line > 0 ? '+' : ''}${line} 球）` : label,
      first, last, movement, magnitude };
  }

  let outlook = '';
  if (play === 'spf' && series.length) {
    const quotes = SPF_COLUMNS.flatMap(({ code, label }) => {
      const last = ranges.get(code)?.last;
      return last ? [{ label, time: last.time, value: last.point.sp_value }] : [];
    });
    if (quotes.length !== 3 || quotes.some(item => item.time !== quotes[0].time)) {
      outlook = '三项赔率不齐或记录时间不同，暂不判断哪一项更受看好';
    } else {
      const lowest = Math.min(...quotes.map(item => item.value));
      const names = quotes.filter(item => item.value === lowest).map(item => item.label);
      outlook = names.length === 3 ? '末次三项赔率相同' :
        `末次赔率${names.length > 1 ? '并列' : ''}最低的是${names.join('、')}（${spFormat.format(lowest)}）`;
    }
  }
  return { largest, outlook };
}
