import SelectionArchive from '../../pages/SelectionArchive';
import { useState } from 'react';
import { api } from '../../core/apiClient';
import type { AgentDailyDecision } from '../../core/types';
import ReadEvidenceStatus from '../../pages/ReadEvidenceStatus';
import RecommendationHistory from '../../pages/RecommendationHistory';
import useReadOnlyResource from '../command-center/useReadOnlyResource';
import '../../pages/BusinessEvidence.css';
import './AgentDecisionTimeline.css';

const states = {
  waiting_prediction: ['等待预测', '还在等赛前预测，暂时没有最终决定。'],
  insufficient_conditions: ['条件不足', '目前未达到推荐要求，仍可能更新。'],
  collection_unavailable: ['体彩数据暂不可用', '暂时无法核对在售比赛。'],
  no_sellable_matches: ['暂无符合条件的在售比赛', '本次检查没有可选场次。'],
  purchased: ['已生成模拟票', '可按日期核对正式推荐和结算记录。'],
  abstained: ['已放弃', '当天决定不投入模拟资金。'],
  failed: ['执行失败', '系统未能完成决策，不能据此判断比赛是否值得选。'],
};

function Decision({ day }: { day: AgentDailyDecision }) {
  const [expanded, setExpanded] = useState(false);
  const observation = day.status === 'purchased' && day.decisionType === 'observation';
  const [label, meaning] = observation
    ? ['仅作训练观察', '这些模拟票用于观察，不计入正式推荐。']
    : states[day.status];
  const review = day.status === 'purchased' && !observation;
  return <div className="decision-day">
    <div className="decision-line">
      <time dateTime={day.decisionDate}>{day.decisionDate}</time>
      <strong>{label}</strong>
      <span>模拟投入 ¥{day.totalStake.toFixed(2)}</span>
    </div>
    <p>{meaning}</p>
    <div className="decision-line">
      <span>{day.reason?.trim() || '当天没有记录具体原因。'}</span>
      {review && <button className="fqp-btn fqp-btn-secondary" aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}>{expanded ? '收起明细' : '查看当天选了什么、猜对了吗'}</button>}
      {day.status === 'failed' && <a href="#/agents">查看任务记录</a>}
      {day.status === 'collection_unavailable' && <a href="#/data-health">检查数据状态</a>}
    </div>
    {!review && !observation && <SelectionArchive day={day.decisionDate} />}
    {expanded && review && <RecommendationHistory fixedDate={day.decisionDate} />}
  </div>;
}

export default function AgentDecisionTimeline() {
  const resource = useReadOnlyResource(() => api.competition.decisions(14));
  const [latest, ...older] = resource.data?.decisions ?? [];
  return <section className="fqp-card decision-history" aria-label="AI 每日决策">
    <h2>AI 每日决策</h2>
    <ReadEvidenceStatus resource={resource} label="刷新决策"
      note="最多显示最近 14 条记录，只涉及模拟资金。有存档时可按检查时间查看逐场原因。" />
    {latest ? <>
      <Decision key={latest.decisionDate} day={latest} />
      {older.length > 0 && <details>
        <summary>查看更早的 {older.length} 条决策</summary>
        {older.map(day => <Decision key={day.decisionDate} day={day} />)}
      </details>}
    </> : resource.data && <p>还没有决策记录。系统从北京时间 16:00 起检查赛前预测。</p>}
  </section>;
}
