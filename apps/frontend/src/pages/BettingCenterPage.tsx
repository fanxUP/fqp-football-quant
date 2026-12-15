import { useEffect, useState } from 'react';
import './BettingCenterPage.css';
import PageHeader from '../shared/components/PageHeader';
import BettingTerminalPage from './BettingTerminalPage';
import TicketsPage from './TicketsPage';
import CompetitionPage from './CompetitionPage';
import { useLanguage } from '../app/LanguageContext';

type BettingTab = 'bet-slip' | 'tickets' | 'competition';

interface BettingCenterPageProps {
  initialTab?: BettingTab;
}

const TABS: Array<{ code: BettingTab; label: string; description: string }> = [
  { code: 'bet-slip', label: '模拟选号', description: '选比赛，算成本和可能的奖金' },
  { code: 'tickets', label: '票单记录', description: '按日期查找实票和模拟票' },
  { code: 'competition', label: '结算盈亏', description: '分开看实票和模拟票赚亏多少' },
];

function readTabFromHash(): BettingTab | null {
  const [, query = ''] = window.location.hash.split('?');
  const tab = new URLSearchParams(query).get('tab');
  return TABS.some((item) => item.code === tab) ? (tab as BettingTab) : null;
}

export default function BettingCenterPage({ initialTab = 'bet-slip' }: BettingCenterPageProps) {
  const { translate } = useLanguage();
  const [activeTab, setActiveTab] = useState<BettingTab>(() => readTabFromHash() ?? initialTab);

  useEffect(() => {
    const syncFromHash = () => {
      setActiveTab(readTabFromHash() ?? initialTab);
    };
    window.addEventListener('hashchange', syncFromHash);
    return () => window.removeEventListener('hashchange', syncFromHash);
  }, [initialTab]);

  const switchTab = (tab: BettingTab) => {
    setActiveTab(tab);
    window.location.hash = `/betting?tab=${tab}`;
  };

  return (
    <div className="betting-center-page">
      <PageHeader
        title={translate('投注中心')}
        actions={activeTab === 'competition'
          ? <a className="fqp-btn fqp-btn-secondary" href="#/reports">{translate('查看复盘与报告')}</a>
          : <a className="fqp-btn fqp-btn-secondary" href="#/matches?scope=history">{translate('查询比赛结果')}</a>}
        subtitle={translate('模拟票只扣虚拟余额，不会出票。线下已购的彩票请单独记录为实票。')}
      />

      <div
        className="betting-center-tabs"
        role="tablist"
        aria-label={translate('投注中心视图')}
      >
        {TABS.map((tab) => {
          const selected = tab.code === activeTab;
          return (
            <button
              key={tab.code}
              type="button"
              role="tab"
              aria-selected={selected}
              className="fqp-btn betting-center-tab"
              data-active={selected}
              onClick={() => switchTab(tab.code)}
            >
              <span className="betting-center-tab-label">
                {translate(tab.label)}
              </span>
              <span className="betting-center-tab-description">
                {translate(tab.description)}
              </span>
            </button>
          );
        })}
      </div>

      {activeTab === 'bet-slip' && <BettingTerminalPage />}
      {activeTab === 'tickets' && <TicketsPage />}
      {activeTab === 'competition' && <CompetitionPage />}
    </div>
  );
}
