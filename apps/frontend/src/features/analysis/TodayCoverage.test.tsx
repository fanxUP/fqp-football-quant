import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import TodayCoverage from './TodayCoverage';

const today = vi.hoisted(() => vi.fn());

vi.mock('../../core/apiClient', () => ({ api: { matches: { today } } }));

describe('TodayCoverage', () => {
  const match = {
    match_id: 101, home_team_name: '甲队', away_team_name: '乙队', odds_count: 2,
    kickoff_time: '2026-12-12T20:00:00', snapshot_time: '2026-12-12T16:00:00',
    completeness: 100, dimension_status: {
      odds: 'available', team_mapping: 'available', team_profile: 'available', lineup: 'available',
      injury: 'available', rotation: 'available', travel: 'available', weather: 'available',
      motivation: 'available', tournament: 'available',
    },
  };

  it('按赛程列出无记录的比赛，区分缺少与部分覆盖，并可筛选跳转', async () => {
    today.mockResolvedValue({ matches: [
      match,
      { ...match, match_id: 102, home_team_name: '丙队', completeness: 80,
        dimension_status: { ...match.dimension_status, lineup: 'partial', injury: 'missing' } },
      { ...match, match_id: 103, odds_count: 0, snapshot_time: null, completeness: null, dimension_status: null },
    ] });
    render(<TodayCoverage />);
    expect(await screen.findByText('共 3 场，2 场需核对')).toBeInTheDocument();
    expect(screen.getByText(/缺少伤停。阵容仅有部分资料/)).toBeInTheDocument();
    expect(screen.getByText(/暂无官方赔率记录.*尚未生成资料/)).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('只看需核对'));
    expect(screen.queryByText(/各类资料均有记录/)).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: /丙队/ })).toHaveAttribute('href', '#/matches/102');
  });

  it('旧记录与开赛后记录不作为资料齐全的依据', async () => {
    today.mockResolvedValue({ matches: [
      { ...match, dimension_status: null },
      { ...match, match_id: 102, snapshot_time: '2026-12-12T12:00:00Z' },
    ] });
    render(<TodayCoverage />);
    expect(await screen.findByText('共 2 场，2 场需核对')).toBeInTheDocument();
    expect(screen.getByText(/暂无分类明细/)).toBeInTheDocument();
    expect(screen.getByText(/不能用来判断赛前情况/)).toBeInTheDocument();
  });

  it('刷新失败清除旧结论并支持重试', async () => {
    today.mockResolvedValueOnce({ matches: [match] }).mockRejectedValueOnce(new Error())
      .mockResolvedValueOnce({ matches: [] });
    render(<TodayCoverage />);
    await screen.findByText('共 1 场，0 场需核对');
    fireEvent.click(screen.getByText('刷新今日资料'));
    expect(await screen.findByRole('alert')).toHaveTextContent('今日赛程读取失败');
    expect(screen.queryByText(/0 场需核对/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('重试'));
    expect(await screen.findByText(/今日赛程中暂无比赛/)).toBeInTheDocument();
  });
});
