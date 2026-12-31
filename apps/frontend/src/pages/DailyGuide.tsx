import { useLanguage } from '../app/LanguageContext';
import { useLiveStatus } from '../features/command-center/LiveStatus';
import './DailyGuide.css';

const tasks = [
  ['记选择', '模拟选号，不会出票', '#/betting?tab=bet-slip'],
  ['查赛果', '按体彩业务日查比分', '#/matches?scope=history'],
  ['做复盘', '看实票盈亏和模型表现', '#/reports'],
];

export default function DailyGuide({ total, day }: { total?: number | string; day?: string }) {
  const { translate, language } = useLanguage();
  const { today } = useLiveStatus();
  const count = (key: string) => today.error ? '—' : today.data?.kpis.find(item => item.key === key)?.value ?? '—';
  const en = language === 'en';
  return (
    <nav aria-label={translate('比赛与复盘指南')}>
      <div className="daily-summary" aria-busy={today.loading}>
        <a href="#/matches" onClick={e => {
          const section = document.getElementById('business-day');
          if (section && !e.ctrlKey && !e.metaKey && !e.shiftKey) {
            e.preventDefault();
            section.focus();
            section.scrollIntoView({ block: 'start' });
          }
        }}>
          {day ? (en ? 'Listed fixtures' : '业务日全部比赛') : (en ? 'Sales records' : '销售记录 · 待核时段')}
          {day && <small>{day}</small>}
          <strong>{total ?? count('match_count')}{en ? '' : ' 场'}</strong>
          <b>{translate('找比赛')} →</b>
        </a>
        <a href="#/analysis?section=pre_match">
          {en ? 'Predicted today' : '今日已预测'}
          <strong>{count('predicted_match_count')}{en ? '' : ' 场'}</strong>
          <small>{en ? 'Includes closed sales' : '含已停售比赛'}</small>
          <small>{en
            ? `Baseline only ${count('baseline_count')} · Independent ${count('independent_count')} · Derived/fallback ${count('non_independent_count')} · Unknown ${count('unknown_count')}`
            : `仅基线 ${count('baseline_count')} · 有独立判断 ${count('independent_count')} · 派生或回退 ${count('non_independent_count')} · 来源待核 ${count('unknown_count')}`}</small>
          <b>{translate('看预测')} →</b>
        </a>
        <a href="#/betting?tab=tickets">
          {en ? 'Pending simulations' : '模拟票待结算'}
          <strong>{count('pending_settlement_count')}{en ? '' : ' 张'}</strong>
          <small>{en ? 'All dates' : '所有日期'}</small>
          <b>{en ? 'Records' : '看记录'} →</b>
        </a>
      </div>
      <div className="daily-guide">
        {tasks.map(([title, hint, href]) => (
          <a key={href} href={href} title={translate(hint)}>{translate(title)}</a>
        ))}
      </div>
    </nav>
  );
}
