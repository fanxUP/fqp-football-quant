import { useEffect, useRef, useState } from 'react';
import { useRouter } from '../../core/router';
import { useTheme } from '../ThemeContext';
import { useLanguage } from '../LanguageContext';
import { shellText, sidebarGroupLabel, sidebarPanelLabel } from '../language';

function panel(panelCode: string, panelName: string, routePath: string, icon: string) {
  return { panelCode, panelName, routePath, icon };
}

const groups = [
  { name: '日常使用', collapsible: false, panels: [
    panel('today_dashboard', '今日概览', '/', '📊'),
    panel('war_room', '单场作战室', '/war-room', '◎'),
    panel('match_center', '比赛列表', '/matches', '⚽'),
    panel('deep_analysis', '今日推荐与分析', '/analysis', '🔬'),
    panel('betting_center', '投注中心', '/betting', '🎫'),
    panel('review_reports', '复盘与报告', '/reports', '🗂️'),
  ] },
  { name: '深入分析', collapsible: true, panels: [
    panel('event_center', '联赛与赛事', '/events', '🏆'),
    panel('odds_movement', '赔率走势', '/odds', '📉'),
    panel('agent_workspace', 'AI 分析助手', '/agent-workspace', '🧭'),
    panel('feature_snapshots', '赛前资料完整度', '/feature-snapshots', '📡'),
    panel('pool_lottery', '传统足彩玩法', '/pool', '🎫'),
  ] },
  { name: '专业研究', collapsible: true, panels: [
    panel('model_lab', '模型表现', '/models', '🧠'),
    panel('backtest_lab', '历史回测', '/backtest', '⏫'),
  ] },
  { name: '系统管理', collapsible: true, panels: [
    panel('data_health', '系统监控', '/data-health', '🗄️'),
    panel('codex_console', 'AI 任务监控', '/agents', '🤖'),
    panel('model_providers', 'AI 服务配置', '/model-providers', '🔌'),
    panel('settings', '系统设置', '/settings', '⚙️'),
  ] },
];

function activePanel(path: string, route: string) {
  if (route === '/betting' && ['/tickets', '/competition'].includes(path)) return true;
  if (route === '/analysis' && path.startsWith('/recommendations/')) return true;
  return path === route || (route !== '/' && path.startsWith(route + '/'));
}

interface SidebarProps {
  isOpen?: boolean;
  onClose?: () => void;
}


const ICON_PATHS: Record<string, string> = {
  '📊': 'M4 20V10h4v10m4 0V4h4v16m4 0V8h2v12M2 20h20',
  '⚽': 'M12 3 3 9v9l9 4 9-4V9L12 3Zm0 5 4 3-2 5h-4l-2-5 4-3Zm-9 1 5 2m8 0 5-2M3 18l7-2m4 0 7 2M12 3v5',
  '🏆': 'M7 3h10v8a5 5 0 0 1-10 0V3Zm0 2H3v3a4 4 0 0 0 4 4m10-7h4v3a4 4 0 0 1-4 4m-5 4v5m-5 0h10',
  '🎯': 'M12 3a9 9 0 1 0 9 9M12 7a5 5 0 1 0 5 5m-5 0 9-9m-5 0h5v5',
  '📤': 'M4 15v5h16v-5M12 16V3m-5 5 5-5 5 5',
  '📡': 'M12 3a9 9 0 1 0 9 9M12 7a5 5 0 1 0 5 5m-5 0 8-8m-8 8v.01',
  '📉': 'M3 5v15h18M5 8l5 5 4-3 7 7m-5 0h5v-5',
  '⏫': 'M3 5v15h18M5 16l5-5 4 3 7-7m-5 0h5v5',
  '🎫': 'M3 5h18v5a2 2 0 0 0 0 4v5H3v-5a2 2 0 0 0 0-4V5Zm12 0v3m0 3v2m0 3v3',
  '🧠': 'M12 3v18M12 5C7 0 3 5 5 9c-5 3-1 9 3 8 0 4 4 5 4 1m0-13c5-5 9 0 7 4 5 3 1 9-3 8 0 4-4 5-4 1',
  '🔬': 'M10 3h6v9h-6V3Zm-3 3h3m6 3 4 4v4H5m7-3v6m-6 1h13',
  '🗄️': 'M4 5h16v14H4V5Zm0 5h16m-16 5h16M7 7h2m-2 5h2m-2 5h2',
  '🧩': 'M3 3h6c-1 5 7 5 6 0h6v6c-5-1-5 7 0 6v6h-6c1-5-7-5-6 0H3v-6c5 1 5-7 0-6V3Z',
  '⚙️': 'M9 3h6l1 4 4 1v8l-4 1-1 4H9l-1-4-4-1V8l4-1 1-4Zm3 6a3 3 0 1 0 0 6 3 3 0 0 0 0-6Z',
  '🤖': 'M5 7h14v13H5V7Zm7-4v4M2 11v5m20-5v5M8 11v2m8-2v2m-7 4h6',
  '🗂️': 'M3 7h7l2-3h8v17H3V7Zm0 5h17m-13 4h4',
  '🔌': 'M8 3v5m8-5v5M6 8h12v4a6 6 0 0 1-12 0V8Zm6 10v5',
  '🧭': 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Zm4 5-2 6-6 2 2-6 6-2Z',
  '🧊': 'M4 7 12 3l8 4v10l-8 4-8-4V7Zm0 0 8 5 8-5m-8 5v9',
  '📰': 'M3 4h14v16H3V4Zm14 4h4v12h-4M6 8h8m-8 4h8m-8 4h3m2 0h3',
  '⏪': 'M12 5v14L3 12l9-7Zm9 0v14l-9-7 9-7Z',
  '🎱': 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Zm0 4a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5Zm0 5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5Z',
  '🔧': 'M15 3a5 5 0 0 0-6 6l-6 8a2.5 2.5 0 0 0 4 4l8-6a5 5 0 0 0 6-6l-4 4-4-4 4-4-2-2Z',
};
function SidebarIcon({ icon }: { icon: string }) {
  return <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"><path d={ICON_PATHS[icon] ?? 'M4 4h16v16H4V4Zm4 4h8v8H8V8Z'} /></svg>;
}

export default function Sidebar({ isOpen = false, onClose }: SidebarProps) {
  const { currentPath, navigate } = useRouter();
  const { theme, toggleTheme } = useTheme();
  const { language } = useLanguage();
  const text = shellText(language);
  const sidebarRef = useRef<HTMLElement>(null);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  useEffect(() => {
    if (!isOpen) return;
    const previous = document.activeElement as HTMLElement | null;
    const sidebar = sidebarRef.current;
    const focusable = () => Array.from(sidebar?.querySelectorAll<HTMLElement>('button, a, select, [tabindex="0"]') ?? []).filter((element) => !element.hasAttribute('disabled') && element.getClientRects().length > 0 && getComputedStyle(element).visibility !== 'hidden');
    const focusFrame = requestAnimationFrame(() => focusable()[0]?.focus());
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { event.preventDefault(); onClose?.(); }
      if (event.key !== 'Tab') return;
      const items = focusable();
      const first = items[0], last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
      if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
    };
    document.addEventListener('keydown', handleKey);
    return () => { cancelAnimationFrame(focusFrame); document.removeEventListener('keydown', handleKey); previous?.focus(); };
  }, [isOpen, onClose]);

  const handleNav = (path: string) => {
    navigate(path);
    onClose?.();
  };

  return (
    <aside id="fqp-navigation" ref={sidebarRef} className={`fqp-sidebar${isOpen ? ' drawer-open' : ''}`}>
      <div className="fqp-sidebar-logo">
        <span className="fqp-brand-mark" aria-hidden="true"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M4 19V5h16M4 11h11M8 17l4-4 3 2 5-7" /></svg></span>
        <span className="fqp-brand-name"><span>FQP</span><small>FOOTBALL INTELLIGENCE</small></span>
        <button type="button" className="fqp-sidebar-close" onClick={onClose} aria-label={language === 'en' ? 'Close menu' : '关闭菜单'}><svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="1.8"><path d="m6 6 12 12M6 18 18 6" /></svg></button>
      </div>
      <nav className="fqp-sidebar-nav">
        {groups.map(({ name: groupName, panels: groupPanels, collapsible }) => {
          const itemLabel = (item: ReturnType<typeof panel>) => sidebarPanelLabel(language, item.panelCode, item.panelName);
          const label = sidebarGroupLabel(language, groupName);
          const containsCurrent = groupPanels.some(item => activePanel(currentPath, item.routePath));
          const canCollapse = collapsible && groupPanels.length > 1 && !containsCurrent;
          const open = !canCollapse || expanded[groupName];
          return (
            <section key={groupName} className="fqp-nav-group" aria-label={label}>
              {canCollapse ? (
                <button type="button" className="fqp-nav-group-title nav-disclosure" aria-expanded={!!open}
                  onClick={() => setExpanded(prev => ({ ...prev, [groupName]: !open }))}>
                  <span>{label}
                    {!open && <small className="nav-preview" aria-hidden="true">{groupPanels.slice(0, 2).map(itemLabel).join(' · ')}{groupPanels.length > 2 && '…'}</small>}
                  </span>
                  <span aria-hidden="true">{open ? '−' : '+'}</span>
                </button>
              ) : <div className="fqp-nav-group-title">{label}</div>}
              <div hidden={!open}>
              {groupPanels.map((item) => {
                const isActive = activePanel(currentPath, item.routePath);
                return (
                  <button
                    type="button"
                    key={item.panelCode}
                    className={`fqp-nav-item${isActive ? ' active' : ''}`}
                    onClick={() => handleNav(item.routePath)}
                    aria-current={isActive ? 'page' : undefined}
                  >
                    <span className="fqp-nav-icon" aria-hidden="true">
                      <SidebarIcon icon={item.icon} />
                    </span>
                    <span>{itemLabel(item)}</span>
                  </button>
                );
              })}
              </div>
            </section>
          );
        })}
      </nav>

      {/* Theme toggle */}
      <button type="button" className="fqp-theme-toggle" onClick={toggleTheme}>
        <span className="fqp-nav-icon" aria-hidden="true"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6"><path d={theme === 'polar-lab' ? 'M20 15A9 9 0 0 1 9 4a9 9 0 1 0 11 11Z' : 'M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10ZM12 1v3m0 16v3M1 12h3m16 0h3M4 4l2 2m12 12 2 2M4 20l2-2M18 6l2-2'} /></svg></span>
        <span>{theme === 'polar-lab' ? text.darkTheme : text.lightTheme}</span>
      </button>
    </aside>
  );
}
