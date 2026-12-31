import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import Sidebar from './Sidebar';

// ---- Mocks ----------------------------------------------------------------

let mockTheme = 'redline-quant';
const mockToggleTheme = vi.fn();
const mockNavigate = vi.fn();
const mockLogout = vi.fn();
let mockCurrentPath = '/';

vi.mock('../../app/ThemeContext', () => ({
  useTheme: () => ({ theme: mockTheme, toggleTheme: mockToggleTheme }),
}));

vi.mock('../AuthContext', () => ({
  useAuth: () => ({ user: 'admin', isLoading: false, login: vi.fn(), logout: mockLogout }),
}));

vi.mock('../../core/router', () => ({
  useRouter: () => ({ currentPath: mockCurrentPath, navigate: mockNavigate, params: {} }),
}));

// ---- Helpers --------------------------------------------------------------

function renderSidebar(isOpen = false, onClose?: () => void) {
  return render(<Sidebar isOpen={isOpen} onClose={onClose} />);
}

// ---- Tests ----------------------------------------------------------------

describe('Sidebar', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    mockTheme = 'redline-quant';
    mockCurrentPath = '/';
  });

  // ------------------------------------------------------------------
  // Static rendering
  // ------------------------------------------------------------------
  describe('rendering', () => {
    it('renders the brand logo', () => {
      renderSidebar();
      expect(screen.getByText('FQP')).toBeTruthy();
    });

    it('renders all navigation items in the sidebar', () => {
      renderSidebar();
      const labels = [
        '今日概览',
        '比赛列表',
        '联赛与赛事',
        '赔率走势',
        '投注中心',
        '今日推荐与分析',
        'AI 服务配置',
        'AI 分析助手',
        '模型表现',
        '历史回测',
        '传统足彩玩法',
        '系统监控',
        '系统设置',
        'AI 任务监控',
      ];

      for (const label of labels) {
        expect(screen.getByText(label)).toBeTruthy();
      }
    });

    it('renders the theme toggle button', () => {
      renderSidebar();
      expect(screen.getByText('切换极地浅色')).toBeTruthy();
    });

  });

  describe('navigation', () => {
    it('navigates when a nav item is clicked', async () => {
      const user = userEvent.setup();
      renderSidebar();
      await user.click(screen.getByText('今日概览'));
      expect(mockNavigate).toHaveBeenCalledWith('/');
    });

    it('keeps the six daily destinations in order and previews analysis tools', async () => {
      renderSidebar();
      expect(screen.getAllByRole('button').filter(item => item.matches('.fqp-nav-item')).map(item => item.textContent))
        .toEqual(['今日概览', '比赛列表', '单场作战室', '今日推荐与分析', '投注中心', '复盘与报告']);
      const analysis = screen.getByRole('button', { name: '深入分析' });
      expect(analysis).toHaveTextContent('联赛与赛事 · 赔率走势');
      await userEvent.click(analysis);
      expect(screen.getByRole('button', { name: 'AI 分析助手' })).toBeVisible();
      await userEvent.click(analysis);
      expect(screen.queryByRole('button', { name: 'AI 分析助手' })).toBeNull();
    });

    it('opens the current tool automatically when following a deep link', () => {
      mockCurrentPath = '/models';
      renderSidebar();
      expect(screen.getByRole('button', { name: '模型表现' })).toHaveAttribute('aria-current', 'page');
      expect(screen.queryByRole('button', { name: '赔率走势' })).toBeNull();
    });

    it('navigates to correct paths', async () => {
      const user = userEvent.setup();
      renderSidebar();

      expect(screen.queryByRole('button', { name: '历史回测' })).toBeNull();
      await user.click(screen.getByRole('button', { name: '深入分析' }));
      await user.click(screen.getByRole('button', { name: '专业研究' }));
      expect(screen.getByRole('button', { name: '历史回测' })).toBeVisible();
      await user.click(screen.getByRole('button', { name: '系统管理' }));
      const checks: [string, string][] = [
        ['今日概览', '/'],
        ['比赛列表', '/matches'],
        ['联赛与赛事', '/events'],
        ['赔率走势', '/odds'],
        ['投注中心', '/betting'],
        ['今日推荐与分析', '/analysis'],
        ['模型表现', '/models'],
        ['历史回测', '/backtest'],
        ['传统足彩玩法', '/pool'],
        ['系统监控', '/data-health'],
        ['AI 服务配置', '/model-providers'],
        ['AI 分析助手', '/agent-workspace'],
        ['赛前资料完整度', '/feature-snapshots'],
        ['复盘与报告', '/reports'],
        ['系统设置', '/settings'],
        ['AI 任务监控', '/agents'],
      ];

      for (const [label, path] of checks) {
        mockNavigate.mockClear();
        fireEvent.click(screen.getByText(label));
        expect(mockNavigate).toHaveBeenCalledWith(path);
      }
    });

    it('calls onClose after navigation when provided', async () => {
      const onClose = vi.fn();
      const user = userEvent.setup();
      renderSidebar(true, onClose);

      await user.click(screen.getByText('今日概览'));
      expect(mockNavigate).toHaveBeenCalledWith('/');
      expect(onClose).toHaveBeenCalledTimes(1);
    });

    it('does not throw when onClose is not provided', async () => {
      const user = userEvent.setup();
      renderSidebar(false);
      // Should not throw
      await user.click(screen.getByText('今日概览'));
    });
  });

  // ------------------------------------------------------------------
  // Active state
  // ------------------------------------------------------------------
  describe('active state', () => {
    it('marks current path as active', () => {
      mockCurrentPath = '/matches';
      renderSidebar();
      const matchItem = screen.getByText('比赛列表').closest('.fqp-nav-item');
      expect(matchItem?.classList.contains('active')).toBe(true);
    });

    it('does not mark inactive paths', () => {
      mockCurrentPath = '/matches';
      renderSidebar();
      const otherItem = screen.getByText('今日推荐与分析').closest('.fqp-nav-item');
      expect(otherItem?.classList.contains('active')).toBe(false);
    });

    it('handles root path exactly (not prefix-match everything)', () => {
      mockCurrentPath = '/matches';
      renderSidebar();
      const rootItem = screen.getByText('今日概览').closest('.fqp-nav-item');
      // '/' should not be active when currentPath is '/matches'
      expect(rootItem?.classList.contains('active')).toBe(false);
    });

    it('marks root active when currentPath is exactly /', () => {
      mockCurrentPath = '/';
      renderSidebar();
      const rootItem = screen.getByText('今日概览').closest('.fqp-nav-item');
      expect(rootItem?.classList.contains('active')).toBe(true);
    });
  });

  // ------------------------------------------------------------------
  // Theme toggle
  // ------------------------------------------------------------------
  describe('theme toggle', () => {
    it('calls toggleTheme when clicked', async () => {
      const user = userEvent.setup();
      renderSidebar();
      await user.click(screen.getByText('切换极地浅色'));
      expect(mockToggleTheme).toHaveBeenCalledTimes(1);
    });

    it('shows the light-theme target in a dark theme', () => {
      mockTheme = 'redline-quant';
      renderSidebar();
      expect(screen.getByText('切换极地浅色')).toBeTruthy();
    });

    it('shows the dark-theme target in the light theme', () => {
      mockTheme = 'polar-lab';
      renderSidebar();
      expect(screen.getByText('切换黑红主题')).toBeTruthy();
    });

    it('shows a decorative sun SVG in dark mode', () => {
      mockTheme = 'redline-quant';
      renderSidebar();
      const toggle = screen.getByText('切换极地浅色');
      expect(toggle.parentElement?.querySelector('svg path')?.getAttribute('d')).toContain('M12 7');
    });

    it('shows a decorative moon SVG in light mode', () => {
      mockTheme = 'polar-lab';
      renderSidebar();
      const toggle = screen.getByText('切换黑红主题');
      expect(toggle.parentElement?.querySelector('svg path')?.getAttribute('d')).toContain('M20 15');
    });
  });

  // ------------------------------------------------------------------
  // Mobile drawer
  // ------------------------------------------------------------------
  describe('mobile drawer (isOpen / onClose)', () => {
    it('has the fqp-sidebar class', () => {
      const { container } = renderSidebar();
      expect(container.querySelector('.fqp-sidebar')).toBeTruthy();
    });

    it('adds drawer-open class when isOpen=true', () => {
      const { container } = renderSidebar(true);
      expect(container.querySelector('.drawer-open')).toBeTruthy();
    });

    it('does not have drawer-open class when isOpen=false', () => {
      const { container } = renderSidebar(false);
      expect(container.querySelector('.drawer-open')).toBeFalsy();
    });
  });
});
