import { useLanguage } from '../app/LanguageContext';
import { useLiveStatus } from '../features/command-center/LiveStatus';
import './DailyGuide.css';

const tasks = [
  ['记选择', '模拟选号，不会出票', '#/betting?tab=bet-slip'],
  ['查赛果', '按体彩业务日查比分', '#/matches?scope=history'],
  ['做复盘', '看实票盈亏和模型表现', '#/reports'],
];

export default function DailyGuide() {
  const { translate, language } = useLanguage();
  const { today } = useLiveStatus();
  const count = (key: string) => today.error ? '—' : today.data?.kpis.find(item => item.key === key)?.value ?? '—';
  const en = language === 'en';
  return (
    <nav aria-label={translate('比赛与复盘指南')}>
      <div className="daily-summary" aria-busy={today.loading}>
        <a href="#/matches">
          {en ? 'On sale today' : '今日在售'}
          <strong>{count('match_count')}{en ? '' : ' 场'}</strong>
          <b>{translate('找比赛')} →</b>
        </a>
        <a href="#/analysis?section=pre_match">
          {en ? 'Predicted today' : '今日已预测'}
          <strong>{count('predicted_match_count')}{en ? '' : ' 场'}</strong>
          <small>{en ? 'Includes closed sales' : '含已停售比赛'}</small>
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
