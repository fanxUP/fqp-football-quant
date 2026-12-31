import RoomLink from '../../features/war-room/RoomLink';
import { useState } from 'react';
import { api } from '../../core/apiClient';
import { formatMatchTime } from '../../shared/utils';
import { modelNameLabel, optionLabel } from '../../shared/constants';
import { percent } from '../../features/command-center/presentation';
import Card from '../../shared/components/Card';
import useManualEvidence from '../useManualEvidence';
import ReadEvidenceStatus from '../ReadEvidenceStatus';

export default function MatchReview({ initialDate }: { initialDate: string }) {
  const [date, setDate] = useState(initialDate);
  const [open, setOpen] = useState(false);
  return <Card title="无票也能复盘">
    <details onToggle={event => setOpen(event.currentTarget.open)}>
      <summary>赛前胜平负与已确认赛果</summary>
      <label>体彩业务日 <input type="date" value={date} onChange={e => setDate(e.target.value)} /></label>
      {open && date && <ConfirmedMatches key={date} date={date} />}
    </details>
  </Card>;
}

function ConfirmedMatches({ date }: { date: string }) {
  const resource = useManualEvidence(async () => {
    const result = await api.reviews.matchCards(date);
    if (result.date !== date || !Array.isArray(result.cards) || result.total !== result.cards.length
      || new Set(result.cards.map(row => row.matchId)).size !== result.total)
      throw new Error('赛果日期或场次不一致');
    return result.cards.filter(row => row.result?.status === 'confirmed'
      && row.result.homeGoals != null && row.result.awayGoals != null);
  });
  return <>
    <ReadEvidenceStatus resource={resource} label="刷新赛果复盘" note="仅列已确认比分，展示预测绑定的原赔率，不计算票单盈亏。" />
    {resource.data?.length === 0 && <p>该日暂无已确认比分。</p>}
    {resource.data?.map(row => {
      const signals = row.modelSignals?.filter(s => s.playType === 'spf') ?? [];
      return <article key={row.matchId} className="review-result">
        <header>
          <strong>{row.homeTeamName} {row.result.homeGoals}–{row.result.awayGoals} {row.awayTeamName}</strong>
          <RoomLink official={row.matchId} review />
        </header>
        <details>
          <summary>核对赛前预测与原赔率</summary>
          {row.oddsComparisonStatus === 'cutoff_unknown' && <p>缺精确停售时间，无法严格核对收盘赔率。</p>}
          {!signals.length && <p>没有赛前胜平负记录。</p>}
          {signals.map(signal => <p key={JSON.stringify([signal.modelName, signal.optionCode])}>
            {modelNameLabel(signal.modelName)} · {signal.sourceCategory === 'baseline' ? '市场基线' :
              signal.sourceCategory === 'independent' ? '独立判断' :
              !signal.sourceCategory || signal.sourceCategory === 'unknown' ? '来源待核' : '非独立'} · {optionLabel('spf', signal.optionCode)}
            {signal.optionCode === row.result.spfResult && '（赛果）'} · {percent(signal.modelProbability)}
            <br />预测于 {formatMatchTime(signal.predictTime)} · {signal.predictionOdds != null && signal.predictionOddsTime
              ? `原赔率 ${signal.predictionOdds.toFixed(2)}（${formatMatchTime(signal.predictionOddsTime)}）` : '原报价缺失'}
          </p>)}
        </details>
      </article>;
    })}
  </>;
}
