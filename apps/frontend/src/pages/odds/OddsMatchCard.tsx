import { useState } from 'react';
import type { OddsMovementMatch } from '../../core/types';
import { spFormat, type summarizeOdds } from './oddsMovement';
import { formatMatchTime } from '../../shared/utils';
import { OddsSeriesChart } from '../../visualization';
import ChartFrame from '../../visualization/core/ChartFrame';
import OddsSnapshotHeatmap from './OddsSnapshotHeatmap';
import { REFERENCE_BRANDS } from './referenceBrands';

const CAPTURE_LABELS: Record<string, string> = {
  running: '采集中', complete: '采集完整', partial: '部分缺失',
  not_offered: '官方未开售', failed: '采集失败',
};

interface OddsMatchCardProps {
  match: OddsMovementMatch;
  summary: ReturnType<typeof summarizeOdds>;
  playType: string;
  playLabel: string;
  historical: boolean;
}

export default function OddsMatchCard({ match, summary: { largest, outlook }, playType, playLabel, historical }: OddsMatchCardProps) {
  const [showHistory, setShowHistory] = useState(false);
  const references = REFERENCE_BRANDS.filter(brand => match.reference_1x2?.[brand.id]).length;
  const start = formatMatchTime(largest?.first.point.snapshot_time);
  const end = formatMatchTime(largest?.last.point.snapshot_time);
  const capture = match.capture_status;
  const captureText = capture ? CAPTURE_LABELS[capture.status] || capture.status : '待首次采集';
  const kickoff = formatMatchTime(match.kickoff_time).slice(0, 16);
  const latest = match.series.reduce((time, point) => Math.max(time, Date.parse(point.snapshot_time)), -Infinity);
  const anomalyCount = match.anomalies.length;
  const title = `[${match.official_match_code}] ${match.home_team_name} VS ${match.away_team_name}`;
  const subtitle = `${match.league_name} · 开赛 ${kickoff} · ${playLabel} · ${captureText}`;
  const sources = [
    { id: 'sporttery', label: '中国体彩', snapshots: match.series },
    ...(playType === 'spf'
      ? REFERENCE_BRANDS.map(brand => ({ ...brand, reference: match.reference_1x2?.[brand.id] }))
      : []),
  ];
  return (
    <article aria-label={`${match.official_match_code} ${match.home_team_name} 对 ${match.away_team_name}`}>
      <ChartFrame
        title={title}
        subtitle={`${subtitle}${anomalyCount ? ` · 检出 ${anomalyCount} 次异常波动` : ''}`}
        controls={<div className="be-match-meta"><a href={`#/matches/${match.id}`}>查看赛事详情</a></div>}
      >
        {match.series.length > 0 && <div className="odds-reading">
          <strong>{!largest ? '暂无同一选项的两次可比记录' : largest.movement.direction === 'flat'
            ? '可比较的选项首末赔率均持平'
            : <>体彩变化最大 · {largest.label} {spFormat.format(largest.first.point.sp_value)} → {spFormat.format(largest.last.point.sp_value)} <span>（{largest.movement.label}）</span></>}</strong>
          {outlook && <span>{outlook}</span>}
          {largest && largest.movement.strength > 0 && <small>北京时间 <time>{start}</time> 至 <time>{start.slice(0, 10) === end.slice(0, 10) ? end.slice(11) : end}</time></small>}
        </div>}
        {playType === 'spf' ? <section className="odds-reference-panel" aria-label="第三方赔率对照">
          <header className="odds-reference-heading">
            <div>
              <h4>第三方赔率对照</h4>
              <p>球探存档的胜平负首末报价；不同公司的采集时间可能不同。无数据时保留公司行并标注暂无快照。</p>
            </div>
            <span className="odds-reference-coverage">有报价 {references} / {REFERENCE_BRANDS.length} 家</span>
          </header>
          <OddsSnapshotHeatmap sources={sources} playType={playType} historical={historical} />
        </section> : match.series.length > 0 && <OddsSnapshotHeatmap sources={sources} playType={playType} historical={historical} />}
        {match.series.length > 0 ? <>
          <p className="be-note">体彩最新记录（北京）：{formatMatchTime(new Date(latest).toISOString())}</p>
          <details className="odds-heat-history" onToggle={event => setShowHistory(event.currentTarget.open)}>
            <summary>查看历史走势</summary>
            {showHistory && <OddsSeriesChart data={match.series} playType={playType} title="历史走势" subtitle={playLabel} />}
          </details>
        </> : <p className="be-note">中国体彩：{capture?.failure_reason || `该比赛暂无${playLabel}赔率记录`}</p>}
      </ChartFrame>
    </article>
  );
}
