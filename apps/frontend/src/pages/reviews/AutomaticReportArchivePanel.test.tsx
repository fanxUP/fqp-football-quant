import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AutomaticReportArchivePanel from './AutomaticReportArchivePanel';

const apiMocks = vi.hoisted(() => ({ archive: vi.fn() }));

vi.mock('../../core/apiClient', () => ({
  api: { reportAutomation: { archive: apiMocks.archive } },
}));

describe('AutomaticReportArchivePanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    apiMocks.archive.mockResolvedValue({
      task: { id: 21, providerCode: 'openai', model: 'gpt-5-mini', response: '复盘结论', reviewedAt: null },
    });
  });

  it('shows only the archived automatic report and its manual-verification boundary', async () => {
    render(<AutomaticReportArchivePanel sourceType="post_daily" sourceRef="2026-08-09" />);

    expect(await screen.findByText('自动赛后报告')).toBeInTheDocument();
    expect(screen.getByText('复盘结论')).toBeInTheDocument();
    expect(screen.getByText('模型输出仅供人工核验')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '前往AI 分析助手核验' })).toHaveAttribute('href', '#/agent-workspace');
    expect(apiMocks.archive).toHaveBeenCalledWith('post_daily', '2026-08-09');
  });

  it('keeps a quiet pending state when this report has no automatic archive', async () => {
    apiMocks.archive.mockResolvedValueOnce({ task: null });
    render(<AutomaticReportArchivePanel sourceType="post_monthly" sourceRef="2026-08" />);

    await waitFor(() => expect(apiMocks.archive).toHaveBeenCalled());
    expect(screen.getByText('本期暂无自动赛后报告')).toBeInTheDocument();
  });

  it('shows an explicit error when the archive request fails', async () => {
    apiMocks.archive.mockRejectedValueOnce(new Error('network'));
    render(<AutomaticReportArchivePanel sourceType="post_daily" sourceRef="2026-08-09" />);

    expect(await screen.findByRole('alert')).toHaveTextContent('network');
    expect(screen.queryByText('本期暂无自动赛后报告')).not.toBeInTheDocument();
  });
  it('retries and keeps this period text on refresh failure', async () => {
    apiMocks.archive.mockRejectedValueOnce(new Error('归档读取失败'));
    render(<AutomaticReportArchivePanel sourceType="post_daily" sourceRef="2026-08-09" />);
    await screen.findByRole('alert'); fireEvent.click(screen.getByRole('button',{name:'刷新自动报告归档'}));
    await screen.findByText('复盘结论'); apiMocks.archive.mockRejectedValueOnce(new Error('网络失败'));
    fireEvent.click(screen.getByRole('button',{name:'刷新自动报告归档'}));
    expect(await screen.findByRole('alert')).toHaveTextContent('仍显示上次的结果，可能已过时');
    expect(screen.getByText('复盘结论')).toBeInTheDocument();
  });
  it('clears old-period text when new period fails', async () => {
    const {rerender}=render(<AutomaticReportArchivePanel sourceType="post_daily" sourceRef="2026-08-09" />);
    await screen.findByText('复盘结论'); apiMocks.archive.mockRejectedValueOnce(new Error('新报告失败'));
    rerender(<AutomaticReportArchivePanel sourceType="post_monthly" sourceRef="2026-09" />);
    await screen.findByRole('alert'); expect(screen.queryByText('复盘结论')).not.toBeInTheDocument();
  });
  it('rejects mismatched source identity and marks legacy missing references', async () => {
    apiMocks.archive.mockResolvedValueOnce({task:{id:21,response:'错误期间',sourceType:'post_daily',sourceRef:'2026-08-08'}});
    const {rerender}=render(<AutomaticReportArchivePanel sourceType="post_daily" sourceRef="2026-08-09" />);
    expect(await screen.findByRole('alert')).toHaveTextContent('报告归档与所选期间不一致');
    expect(screen.queryByText('错误期间')).not.toBeInTheDocument();
    rerender(<AutomaticReportArchivePanel sourceType="post_monthly" sourceRef="2026-09" />);
    expect(await screen.findByText(/历史归档缺少来源字段/)).toBeInTheDocument();
  });
  it('successful empty clears the last archive without scheduling generation', async () => {
    render(<AutomaticReportArchivePanel sourceType="post_daily" sourceRef="2026-08-09" />);
    await screen.findByText('复盘结论'); apiMocks.archive.mockResolvedValueOnce({task:null});
    fireEvent.click(screen.getByRole('button',{name:'刷新自动报告归档'}));
    await screen.findByText('本期暂无自动赛后报告'); expect(screen.queryByText('复盘结论')).not.toBeInTheDocument();
  });

  it('ignores late text from an unmounted previous-period query', async () => {
    let resolve!: (v:unknown)=>void; apiMocks.archive.mockReturnValueOnce(new Promise(r=>{resolve=r;}));
    const {rerender}=render(<AutomaticReportArchivePanel sourceType="post_daily" sourceRef="2026-08-08" />);
    rerender(<AutomaticReportArchivePanel sourceType="post_daily" sourceRef="2026-08-09" />);
    await screen.findByText('复盘结论'); resolve({task:{id:1,response:'迟到的旧报告'}});
    await waitFor(()=>expect(screen.queryByText('迟到的旧报告')).not.toBeInTheDocument());
    expect(screen.getByText('复盘结论')).toBeInTheDocument();
  });

  it('优先显示盈亏和核验项目，保留依据、核验备注和原文', async () => {
    const response = '## 一、已确认事实\n记录 3 场\n## 二、模型与市场\n样本有限\n## 三、结果与盈亏\n实票净亏 12 元\n## 四、异常与证据缺口\n缺一场赔率\n## 五、待人工核验\n核对结算日';
    apiMocks.archive.mockResolvedValueOnce({ task: {
      id: 42, response, prompt: '材料因长度限制已截断。', reviewedAt: '2026-08-10T10:00:00Z', reviewNote: '已对照票单',
      sourceType: 'post_weekly', sourceRef: '2026-08-03',
    } });
    render(<AutomaticReportArchivePanel sourceType="post_weekly" sourceRef="2026-08-03" />);
    expect(await screen.findByText('实票净亏 12 元')).toBeVisible();
    expect(screen.getByText('核对结算日')).toBeVisible();
    expect(screen.getByText(/已对照票单/)).toBeVisible();
    expect(screen.getByText(/只提供了部分材料/)).toBeVisible();
    expect(screen.getByText('记录 3 场')).not.toBeVisible();
    fireEvent.click(screen.getByText('本期有哪些记录'));
    expect(screen.getByText('记录 3 场')).toBeVisible();
    fireEvent.click(screen.getByText('查看 AI 报告原文'));
    expect(screen.getByText(/## 一、已确认事实/).textContent).toBe(response);
    expect(apiMocks.archive).toHaveBeenCalledTimes(1);
  });

  it('残缺报告完整保留原文，内容只作为文字显示', async () => {
    const response = '## 一、已确认事实\n<img src="example">\n## 二、模型与市场';
    apiMocks.archive.mockResolvedValueOnce({ task: { id: 22, response } });
    render(<AutomaticReportArchivePanel sourceType="post_daily" sourceRef="2026-08-09" />);
    expect((await screen.findByText(/<img/)).textContent).toBe(response);
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    expect(screen.queryByText('本期赚了还是亏了')).not.toBeInTheDocument();
  });
});
