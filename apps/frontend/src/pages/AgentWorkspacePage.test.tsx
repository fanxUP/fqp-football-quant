import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import AgentWorkspacePage from './AgentWorkspacePage';

const { bindings, list, create } = vi.hoisted(() => ({ bindings: vi.fn(), list: vi.fn(), create: vi.fn() }));
vi.mock('../core/apiClient', () => ({
  api: { modelProviders: { bindings }, agentWorkspace: { list, create } },
}));

beforeEach(() => {
  list.mockResolvedValue({ tasks: [], pagination: { totalItems: 0, hasMore: false } });
  bindings.mockResolvedValue({ bindings: ['pre_match_interpretation_agent', 'review_agent', 'doc_agent'].map(agentCode => ({
    agentCode, agentName: agentCode, providerEnabled: true, providerTestStatus: 'passed', enabled: true,
  })) });
});

it('保留切换模板和助手前填写的材料，并显示真实调用次数', async () => {
  const user = userEvent.setup();
  render(<AgentWorkspacePage />);
  const material = await screen.findByLabelText(/粘贴分析材料/);
  await user.type(material, '赛前预测');
  await user.click(screen.getByText('检查证据'));
  await user.selectOptions(screen.getByLabelText(/选择助手/), 'doc_agent');
  expect(material).toHaveValue('赛前预测');
  expect(screen.queryByRole('option', { name: /pre_match_interpretation_agent/ })).toBeNull();
  await user.click(screen.getByRole('button', { name: '运行分析' }));
  expect(create).toHaveBeenCalledTimes(1);
  expect(create).toHaveBeenCalledWith(expect.objectContaining({ agentCode: 'doc_agent', prompt: expect.stringContaining('赛前预测') }));
});

it('归档读取失败不影响新分析', async () => {
  list.mockRejectedValueOnce(new Error());
  render(<AgentWorkspacePage />);
  expect(await screen.findByText('历史分析暂时无法读取。')).toBeVisible();
  expect(screen.getByLabelText(/选择助手/)).toBeVisible();
});

it('未配置时提供直接入口', async () => {
  bindings.mockResolvedValueOnce({ bindings: [] });
  render(<AgentWorkspacePage />);
  expect(await screen.findByRole('link', { name: '前往 AI 服务配置' })).toHaveAttribute('href', '#/model-providers');
});
