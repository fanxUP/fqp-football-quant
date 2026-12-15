import { useEffect, useState } from 'react';
import { useLanguage } from '../../app/LanguageContext';
import { useLiveStatus } from './LiveStatus';
import { formatTime, freshness } from './presentation';
import type { ReadOnlyResource } from './useReadOnlyResource';

export default function GlobalStatusBar({ onDashboard = false }: { onDashboard?: boolean }) {
  const { today, health, pipeline } = useLiveStatus();
  const { language } = useLanguage();
  const t = (zh: string, en: string) => language === 'en' ? en : zh;
  const [now, setNow] = useState(Date.now);
  const [refreshing, setRefreshing] = useState(false);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(timer);
  }, []);

  function issue(resource: ReadOnlyResource<unknown>) {
    if (resource.loading) return t('读取中', 'Loading');
    if (resource.error) return resource.data ? t('刷新失败，显示上次结果', 'Refresh failed, previous result') : t('读取失败', 'Unavailable');
    return freshness(resource.receivedAt, now) === '响应已过期' ? t('结果已过期', 'Outdated') : '';
  }
  const available = health.data?.status === 'ok' && !issue(health);
  const predictions = today.data?.kpis.find(row => row.key === 'predicted_match_count')?.value;
  const alerts = pipeline.data?.alerts;
  const running = pipeline.data?.running;
  const monitorIssue = issue(pipeline);
  const todayIssue = issue(today);
  const retry = async () => {
    setRefreshing(true);
    try {
      await Promise.all([today.refresh(), pipeline.refresh(), health.refresh()]);
      setNow(Date.now());
    } finally {
      setRefreshing(false);
    }
  };

  return <div className="cc-global-status" role="group" aria-label={t('全局系统状态', 'System status')}>
    <span className={`cc-service ${available ? 'cc-service-ok' : ''}`}><i aria-hidden="true" />
      {available ? t('服务已连接', 'Connected') : health.loading ? t('正在连接', 'Connecting') : t('连接待确认', 'Connection unconfirmed')}
    </span>
    <a href="#/data-health" className={monitorIssue || alerts == null || alerts > 0 ? 'cc-needs-check' : ''}>
      {t('数据与任务', 'Monitoring')} · {alerts == null ? (monitorIssue || t('暂无记录', 'No records'))
        : <>{alerts ? t(`${alerts} 条告警`, `${alerts} alerts`) : t('暂无告警', 'No alerts')}
          {monitorIssue && `（${monitorIssue}）`}</>}
    </a>
    {(!onDashboard || todayIssue) && <a href="#/analysis?section=pre_match">
      {today.data?.businessDate || t('业务日未知', 'Date unknown')} · {predictions == null
        ? t('预测场数未知', 'Count unknown') : t(`已预测 ${predictions} 场`, `${predictions} matches predicted`)}
      {todayIssue && <span className="cc-needs-check">（{todayIssue}）</span>}
    </a>}
    <details>
      <summary>{t('状态详情', 'Details')}</summary>
      <div>
        <a href="#/agents">{t('运行中的任务', 'Running jobs')} · {running ?? '—'}{monitorIssue && `（${monitorIssue}）`}</a>
        <div>{t('总览来源', 'Overview source')} · {today.data?.source ?? '—'}</div>
        <div>{t('总览生成时间（北京时间）', 'Overview generated (Beijing)')} · {formatTime(today.data?.responseTime)}</div>
        <div>{t('生成时间不代表采集时间。已预测场数包含非在售比赛，不代表有可用推荐。', 'Generation time differs from collection time. Counts include matches off sale and do not guarantee recommendations.')}</div>
      </div>
    </details>
    {(!available && !health.loading || todayIssue && !today.loading || monitorIssue && !pipeline.loading) &&
      <button type="button" disabled={refreshing} onClick={retry}>{refreshing ? t('刷新中', 'Refreshing') : t('重新检测', 'Retry')}</button>}
  </div>;
}
