import { useCallback, useMemo, useState } from 'react';
import { api } from '../../core/apiClient';
import type { OddsMovementPoint, OfficialMatchOddsOverview } from '../../core/types';
import useManualEvidence from '../../pages/useManualEvidence';
import ReadEvidenceStatus from '../../pages/ReadEvidenceStatus';
import OddsSnapshotHeatmap from '../../pages/odds/OddsSnapshotHeatmap';
import { REFERENCE_BRANDS } from '../../pages/odds/referenceBrands';
import { playTypeLabel } from '../../shared/constants';
import { formatMatchTime } from '../../shared/utils';
import { kickoffValue } from '../command-center/activeMatches';
import { OddsSeriesChart } from '../../visualization';
import './WarRoom.css';

type PlayType = 'spf' | 'rqspf' | 'bf' | 'zjq' | 'bqc';
const PLAY_TYPES: PlayType[] = ['spf', 'rqspf', 'bf', 'zjq', 'bqc'];
const CAPTURE_STATUS: Record<string, string> = {
  running: '采集中', complete: '采集完整', partial: '部分缺失',
  not_offered: '官方未开售', failed: '采集失败', pending: '待首次采集',
};

function validateOverview(value: OfficialMatchOddsOverview, matchId: number) {
  if (!value || value.status !== 'ok' || value.match_id !== matchId || !value.plays) {
    throw new Error('赔率响应与当前比赛不一致');
  }
  for (const play of PLAY_TYPES) {
    const points = value.plays[play];
    if (!Array.isArray(points) || points.some(point => point.play_type !== play
      || !Number.isSafeInteger(point.snapshot_id) || point.snapshot_id <= 0
      || typeof point.option_code !== 'string' || typeof point.option_name !== 'string'
      || typeof point.snapshot_time !== 'string' || !Number.isFinite(Date.parse(point.snapshot_time))
      || !Number.isFinite(point.sp_value) || point.sp_value <= 0
      || (point.handicap != null && !Number.isFinite(point.handicap)))) {
      throw new Error('赔率记录格式异常');
    }
  }
  return value;
}

function separateHandicapLines(points: OddsMovementPoint[]): OddsMovementPoint[] {
  return points.map(point => {
    const line = point.handicap;
    const lineLabel = line == null ? '盘口未知' : `${line > 0 ? '+' : ''}${line} 球`;
    return {
      ...point,
      option_code: `${point.option_code}@${lineLabel}`,
      option_name: `${point.option_name}（主队 ${lineLabel}）`,
      handicap: null,
      play_type: 'rqspf_lines',
    };
  });
}

export default function OfficialOddsPanel({ matchId, kickoff }: { matchId: number; kickoff: string }) {
  const [play, setPlay] = useState<PlayType>('spf');
  const fetcher = useCallback(async () => validateOverview(await api.official.matchOddsOverview(matchId), matchId), [matchId]);
  const resource = useManualEvidence(fetcher);
  const matchPhase = kickoffValue(kickoff) <= Date.now() ? '比赛已开球' : '赛前';
  const points = resource.data?.plays?.[play] || [];
  const displayPoints = play === 'rqspf' ? separateHandicapLines(points) : points;
  const references = resource.data?.reference_1x2 || {};
  const sourceRows = useMemo(() => [
    { id: 'sporttery', label: '中国体彩', snapshots: displayPoints },
    ...(play === 'spf' ? REFERENCE_BRANDS.map(brand => ({
      ...brand,
      reference: references[brand.id],
    })) : []),
  ], [displayPoints, play, references]);
  const latestTime = points.reduce<string | undefined>((latest, point) => (
    !latest || Date.parse(point.snapshot_time) > Date.parse(latest) ? point.snapshot_time : latest
  ), undefined);
  const availableReferenceCount = REFERENCE_BRANDS.filter(brand => {
    const quotes = references[brand.id];
    return quotes?.opening.some(value => value != null) || quotes?.latest.some(value => value != null);
  }).length;
  const capture = resource.data?.capture_status;

  return <section className="wr-odds-panel" aria-label="单场官方赔率与市场对照">
    <header className="wr-odds-heading">
      <div>
        <h2>官方赔率与市场对照</h2>
        <p>仅读取当前比赛。体彩首末快照和第三方报价分开显示。</p>
      </div>
      {capture && <span className="wr-odds-capture" data-status={capture.status}>
        体彩采集：{CAPTURE_STATUS[capture.status] || capture.status}
      </span>}
    </header>
    <ReadEvidenceStatus resource={resource} label="刷新赔率" note="单场赔率快照与已保存的第三方报价" />
    {resource.error && <p className="wr-inline-error" role="alert">赔率读取失败；如已有上次结果，页面仍保留该结果。</p>}
    {resource.data?.reference_unavailable && <p className="wr-odds-note" role="status">第三方赔率参考暂不可用，体彩官方赔率仍可查看。</p>}
    {resource.data && <>
      <nav className="wr-odds-tabs" role="tablist" aria-label="体彩赔率玩法">
        {PLAY_TYPES.map(item => <button key={item} type="button" role="tab" aria-selected={play === item}
          onClick={() => setPlay(item)}>{playTypeLabel(item)}</button>)}
      </nav>
      <div className="wr-odds-explainer">
        <span>{matchPhase} · 赔率记录均按北京时间展示。</span>
        <span>比较口径：同一选项的首笔 → 最新一笔，展示赔率变化和幅度。</span>
        <span>历史中间点为等间隔抽样；最新快照不代表已核实的停售赔率。</span>
        {play === 'rqspf' && <span>不同让球数分开比较，不跨盘口计算变化。</span>}
        {latestTime && <span>本玩法最新记录：{formatMatchTime(latestTime)}（北京）</span>}
      </div>
      {play === 'spf' && <div className="wr-odds-coverage">第三方胜平负有报价 {availableReferenceCount} / {REFERENCE_BRANDS.length} 家；各来源采集时间可能不同。</div>}
      {points.length ? <>
        <OddsSnapshotHeatmap sources={sourceRows} playType={play === 'rqspf' ? 'rqspf_lines' : play} historical={false} />
        <div className="wr-odds-chart">
          <OddsSeriesChart data={points} playType={play} title={`中国体彩 · ${playTypeLabel(play)}走势`}
            subtitle={play === 'rqspf' ? '不同让球数分别绘制，不跨盘口连线' : '每个选项保留首末记录，中间点等间隔抽样'} />
        </div>
      </> : <p className="wr-odds-empty">该玩法暂无可核实的官方赔率快照。</p>}
      {capture?.failure_reason && <p className="wr-odds-note">最近一次采集记录：{capture.failure_reason}</p>}
      {play === 'spf' && <p className="wr-odds-note">第三方数据来自本地已保存的市场参考记录，不与体彩快照合并，也不作为购买决定。</p>}
    </>}
  </section>;
}
