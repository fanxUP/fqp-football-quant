import { useLocalSettings } from '../shared/hooks/useLocalSettings';
import DailyGuide from './DailyGuide';
import PageHeader from '../shared/components/PageHeader';
import { BusinessDay } from '../features/command-center/BusinessDay';
import { useLiveStatus } from '../features/command-center/LiveStatus';

export default function DashboardPage() {
  const live = useLiveStatus();
  const today = live.today.error ? null : live.today.data;
  const stake = today?.kpis.find(item => item.key === 'ai_stake_today')?.value ?? null;
  const { settings } = useLocalSettings();
  const budget = Number.isFinite(settings.dailyBudget) && settings.dailyBudget >= 0 ? settings.dailyBudget : null;
  return (
    <div className="daily-home">
      <PageHeader title="今日概览" subtitle={today?.businessDate ? `体彩业务日 ${today.businessDate}` : undefined} />
      {live.health.error && <p role="alert">服务连接异常，部分数据可能无法更新。{live.health.error}</p>}
      {live.today.error && <p role="alert">今日统计读取失败，暂时无法确认最新数量。
        <button className="fqp-btn fqp-btn-secondary" onClick={() => void live.today.refresh()}>重试</button>
      </p>}
      {today?.businessDate ? <BusinessDay today={today.businessDate} windowData={today.sales} /> : <DailyGuide />}
      <div className="cc-panel">
        <strong>今日模拟投入 ¥{stake ?? '—'}</strong>
        <p>本机每日预算 ¥{budget ?? '—'}</p>
        {budget !== null && budget > 0 && stake !== null &&
          <progress aria-label="模拟投入占本机预算比例" value={stake} max={budget} />}
        <div><a className="cc-detail-link" href="#/agents">自动任务与执行记录 →</a></div>
      </div>
    </div>
  );
}
