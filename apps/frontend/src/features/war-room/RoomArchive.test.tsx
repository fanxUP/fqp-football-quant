import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import RoomArchive from './RoomArchive';
import { api } from '../../core/apiClient';

vi.mock('../../core/apiClient', () => ({ api: { features: vi.fn(), predictions: vi.fn() } }));
it('loads only requested records, reuses them and rejects a foreign snapshot', async () => {
  vi.mocked(api.features).mockResolvedValue({ snapshots: [{ match_id: 8 }] } as never);
  vi.mocked(api.predictions).mockResolvedValue({ predictions: [] } as never);
  render(<RoomArchive roster={{data:null, error:null, loading:true, receivedAt:null, refresh:vi.fn()}} matchId={9} kickoff="2026-12-31T20:00:00"/>);
  expect(api.features).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('赛前资料'));
  await screen.findByText(/特征快照与所选比赛不一致/);
  expect(api.predictions).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('预测与原报价'));
  await screen.findByText('暂无模型预测');
  fireEvent.click(screen.getByText('赛前资料'));
  expect(api.features).toHaveBeenCalledTimes(1);
});
