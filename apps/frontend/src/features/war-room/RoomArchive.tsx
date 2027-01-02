import { useState } from 'react';
import type { MatchDetailScores } from '../../core/types';
import { RoomFeatures, RoomPredictions } from '../../pages/MatchDetailPage';
import { ShapExplainTab } from '../../pages/models/MatchFactors';
import { RosterRecords, type RosterResource } from '../tactics/RosterEvidencePanel';
import HistoryReferencePanel from '../../shared/components/HistoryReferencePanel';
import OfficialOddsPanel from './OfficialOddsPanel';

const labels = {
  features: '赛前资料', predictions: '预测与原报价', odds: '赔率与市场',
  roster: '阵容与伤停', history: '历史参考', factors: '胜平负影响因素',
};
type Tab = keyof typeof labels;

export default function RoomArchive(props: { matchId: number; kickoff: string; roster: RosterResource; scores?: MatchDetailScores | null }) {
  const [active, select] = useState<Tab>();
  const [visited, visit] = useState<Tab[]>([]);
  return <>
    <div className="wr-version-strip">
      <span className="wr-version-label">原始资料</span>
      <nav className="wr-version-nav" aria-label="本场资料">
        {(Object.keys(labels) as Tab[]).map(tab => <button key={tab} aria-pressed={active === tab}
          onClick={() => {
            select(tab);
            visit(prev => prev.includes(tab) ? prev : [...prev, tab]);
          }}>{labels[tab]}</button>)}
      </nav>
      <a href={'#/matches/'+props.matchId}>比赛详情</a>
    </div>
    {visited.map(tab => <div key={tab} hidden={active !== tab}>
      {tab === 'features' && <RoomFeatures {...props}/>}
      {tab === 'predictions' && <RoomPredictions {...props}/>}
      {tab === 'odds' && <OfficialOddsPanel matchId={props.matchId} kickoff={props.kickoff}/>}
      {tab === 'roster' && <><p>补充来源单独展示，缺失记录不会覆盖球场上的已确认名单。</p><RosterRecords matchId={props.matchId} resource={props.roster}/></>}
      {tab === 'history' && <HistoryReferencePanel matchId={props.matchId}/>}
      {tab === 'factors' && <ShapExplainTab fixed initialMatchId={props.matchId}/>}
    </div>)}
  </>;
}
