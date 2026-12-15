import type { TodayMatch } from '../core/types';
import { assessMatch } from '../features/analysis/assessMatch';
import Card from '../shared/components/Card';
import './MonitoringOverview.css';

export default function MonitoringOverview({ matches }: { matches: TodayMatch[] | null }) {
  const issues = matches?.map(assessMatch).filter(row => row.notes.length) ?? [];
  const missingOdds = matches?.filter(match => match.odds_count === 0).length;
  const missingSnapshot = matches?.filter(match => match.snapshot_time === null).length;
  return (
    <Card title="今天的赛前资料齐了吗？" className="monitor-overview">
      <strong>{!matches ? '今日赛程读取失败，暂时无法判断。'
        : !matches.length ? '今日赛程暂无比赛，请核对赛程是否已更新。'
        : `今天开赛 ${matches.length} 场，${issues.length} 场需核对`}</strong>
      {!!matches?.length && <>
        <p>{matches.length - issues.length} 场有官方赔率记录，且赛前 各类资料均有记录。</p>
        {!!issues.length && <p>需核对的比赛中，{missingOdds} 场没有官方赔率，{missingSnapshot} 场尚未生成资料。其他缺项和记录时间可逐场查看。</p>}
      </>}
      <p>按北京时间统计。任务运行成功不能保证每场资料齐全，资料有记录也不代表已生成预测。</p>
      <nav aria-label="核对今日数据">
        <a href="#/analysis?section=features">逐场核对资料</a>
        <a href="#/matches">查看赛程</a>
        <a href="#/analysis?section=pre_match">查看今日推荐</a>
      </nav>
    </Card>
  );
}
