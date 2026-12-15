import { useMemo, type CSSProperties } from 'react';
import type { OddsMarketReference, OddsMovementPoint } from '../../core/types';
import { arrangeScoreOdds } from '../../features/betting-terminal/scoreOddsLayout';
import { formatTimestamp } from '../../shared/utils';
import { buildOptionRanges, change, SPF_COLUMNS, spFormat } from './oddsMovement';
import './OddsSnapshotHeatmap.css';

const OPTION_ORDER: Record<string, string[]> = {
  spf: ['h', 'd', 'a'],
  rqspf: ['h', 'd', 'a'],
  zjq: ['0', '1', '2', '3', '4', '5', '6', '7'],
  bqc: ['33', '31', '30', '13', '11', '10', '03', '01', '00'],
};
type OddsSource = {
  id: string;
  label: string;
  snapshots?: readonly OddsMovementPoint[];
  reference?: OddsMarketReference;
};
function buildComparison(sources: readonly OddsSource[], playType: string) {
  const options = new Map<string, OddsMovementPoint>();
  const rows = sources.map(source => {
    const ranges = buildOptionRanges(source.snapshots ?? [], playType);
    for (const [code, { last }] of ranges) {
      if (!options.has(code)) options.set(code, last.point);
    }
    return { ...source, ranges, reference: playType === 'spf' ? source.reference : undefined };
  });
  const columns = playType === 'spf'
    ? SPF_COLUMNS
    : playType === 'bf'
    ? arrangeScoreOdds([...options.values()]).map(({ option, label }) => ({ code: option.option_code, label }))
    : [...new Set([...(OPTION_ORDER[playType] ?? []), ...options.keys()])].flatMap(code => {
      const option = options.get(code);
      return option ? [{ code, label: option.option_name || code }] : [];
    });
  return { columns, rows };
}

export function OddsHeatmapLegend({ historical }: { historical: boolean }) {
  return (
    <div className="odds-heat-legend">
      <div className="odds-heat-key">
        <strong>怎么看赔率</strong>
        <span className="odds-heat-cell" data-direction="down" data-strength="2">↓ 下调</span>
        <span className="odds-heat-cell" data-direction="flat">— 持平 / 无法比较</span>
        <span className="odds-heat-cell" data-direction="up" data-strength="2">↑ 上调</span>
      </div>
      <p>体彩赔率越低，通常表示该结果相对更受看好，不能据此判断能否命中。首笔记录 → {historical ? '最终赔率' : '最新赔率'}。颜色越深，首末变化幅度越大，分为&lt;5%、5% 至不足 15%、≥15%。{historical
        ? '体彩历史按小时采样，初始与最终取可用记录的首末。最终不代表已核实停售赔率。'
        : '中间的涨跌请展开历史走势查看。'}让球赔率只比较同一盘口。</p>
    </div>
  );
}

function OddsOptionCell({ opening, latest, openingTime, latestTime, handicap, showHandicap, latestLabel }: {
  opening: number | null;
  latest: number | null;
  openingTime?: string;
  latestTime?: string;
  handicap?: number | null;
  showHandicap: boolean;
  latestLabel: string;
}) {
  const hasLine = typeof handicap === 'number' && Number.isFinite(handicap);
  const unavailable = opening == null ? '缺初始值'
    : latest == null ? '缺末次值'
    : showHandicap && !hasLine ? '盘口未知'
    : openingTime && latestTime && Date.parse(openingTime) === Date.parse(latestTime) ? '仅一笔'
    : null;
  const movement = opening != null && latest != null && !unavailable
    ? change(opening, latest)
    : { direction: 'flat', strength: 0, label: unavailable };
  return (
    <td>
      {showHandicap && hasLine && <small className="odds-heat-line">{handicap > 0 ? '+' : ''}{handicap} 球</small>}
      <div className="odds-heat-pair">
        <span className="odds-heat-opening" title={openingTime && `初始快照：${formatTimestamp(openingTime)}`}>
          <span className="odds-heat-sr-only">初始赔率：</span>{opening == null ? '—' : spFormat.format(opening)}
        </span>
        <span className="odds-heat-arrow" aria-hidden="true">→</span>
        {latest == null ? <span className="odds-heat-missing"><span className="odds-heat-sr-only">缺末次赔率</span>—</span> : <div className="odds-heat-cell" data-direction={movement.direction} data-strength={movement.strength}
          title={latestTime && `末次快照：${formatTimestamp(latestTime)}`}>
          <span className="odds-heat-sr-only">{latestLabel}：</span>
          <strong>{spFormat.format(latest)}</strong>
          <span>{movement.label}</span>
        </div>}
      </div>
    </td>
  );
}

export default function OddsSnapshotHeatmap({ sources, playType, historical }: {
  sources: readonly OddsSource[];
  playType: string;
  historical: boolean;
}) {
  const { columns, rows } = useMemo(() => buildComparison(sources, playType), [sources, playType]);
  const latestLabel = historical ? '最终赔率' : '最新赔率';
  const columnCount = Math.max(1, columns.length);

  return (
    <div className="odds-heat-scroll" role="region" aria-label="各来源赔率对照，可横向滚动" tabIndex={0}>
      <table className="odds-heat-table" aria-label="赔率快照对照" style={{ '--odds-option-count': columnCount } as CSSProperties}>
        <colgroup><col className="odds-heat-source-col" />{columns.length ? columns.map(({ code }) => <col key={code} />) : <col />}</colgroup>
        <thead><tr><th scope="col">赔率来源</th>{columns.length ? columns.map(({ code, label }) => <th key={code} scope="col">{label}</th>) : <th scope="col">赔率</th>}</tr></thead>
        <tbody>{rows.map(({ id, label, ranges, reference }) => (
          <tr key={id}>
            <th scope="row">{label}</th>
            {!ranges.size && !reference ? <td colSpan={columnCount} className="odds-heat-missing">暂无快照</td> : columns.map(({ code }, index) => {
              const range = ranges.get(code);
              if (range) return <OddsOptionCell key={code} opening={range.first.point.sp_value} latest={range.last.point.sp_value}
                openingTime={range.first.point.snapshot_time} latestTime={range.last.point.snapshot_time}
                handicap={range.last.point.handicap} showHandicap={playType === 'rqspf'} latestLabel={latestLabel} />;
              const opening = reference?.opening?.[index] ?? null;
              const latest = reference?.latest?.[index] ?? null;
              return opening != null || latest != null
                ? <OddsOptionCell key={code} opening={opening} latest={latest} showHandicap={false} latestLabel="末次赔率" />
                : <td key={code} className="odds-heat-missing"><span aria-hidden="true">—</span><span className="odds-heat-sr-only">暂无快照</span></td>;
            })}
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}
