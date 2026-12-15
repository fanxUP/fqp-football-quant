import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import AgentPanel from './AgentPanel';

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); vi.useRealTimers(); });

function mockFetch(override?: (url: string, init?: RequestInit) => Response | Promise<Response> | undefined) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const response = override?.(url, init);
    if (response) return response;
    if (url.includes('/api/agent-summary')) {
      return jsonResponse(overview);
    }
    return jsonResponse({ jobs: [], total: 0 });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

describe('AgentPanel', () => {
  it('renders the operations summary and scheduler heartbeat', async () => {
    mockFetch();
    render(<AgentPanel />);
    await waitFor(() => expect(screen.getByText('在线')).toBeInTheDocument());
    expect(screen.getByText('运行中的定时任务')).toBeInTheDocument();
    expect(screen.getByText(/心跳 2026-07-10 10:00:00/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: '定时执行超时'}));
    expect(await screen.findByText('暂无超时调度任务')).toBeInTheDocument();
  });

});

function jsonResponse(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });
}

const overview = {
  summary: { running_jobs: 1, failed_jobs_24h: 0, stale_jobs: 0 },
  scheduler: { running: true, heartbeat_at: '2026-07-10T10:00:00+08:00', pid: 123, pid_alive: true },
};

describe('AgentPanel request lifecycle', () => {
  it.each([401, 500])('reports summary HTTP %s as failure instead of a successful empty state', async status => {
    mockFetch(url => url === '/api/agent-summary' ? jsonResponse({ detail: '代理读取失败' }, status) : undefined);
    render(<AgentPanel />);
    expect(await screen.findByRole('alert')).toHaveTextContent('代理读取失败');
    expect(screen.queryByText('运行中的定时任务')).not.toBeInTheDocument();
  });

  it('retains the last successful summary when a refresh fails, then supports retry', async () => {
    let failing = false;
    const fetchMock = mockFetch(url => failing && url === '/api/agent-summary' ? jsonResponse({ detail: '暂不可用' }, 500) : undefined);
    render(<AgentPanel />);
    await screen.findByText('在线');
    failing = true;
    fireEvent.click(screen.getByRole('button', { name: '刷新代理概览' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('仍显示上次的结果，可能已过时');
    expect(screen.getByText('运行中的定时任务')).toBeInTheDocument();
    failing = false;
    fireEvent.click(screen.getByRole('button', { name: '刷新代理概览' }));
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    expect(fetchMock.mock.calls.filter(([url]) => url === '/api/agent-summary')).toHaveLength(3);
  });

  it('pauses hidden-page refresh and does not overlap initial, manual or focus reads', async () => {
    vi.useFakeTimers();
    let hidden = false;
    vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => hidden ? 'hidden' : 'visible');
    let resolve!: (response: Response) => void;
    const fetchMock = mockFetch(url => url === '/api/agent-summary' ? new Promise<Response>(r => { resolve = r; }) : undefined);
    await act(async () => { render(<AgentPanel />); });
    await act(async () => {
      window.dispatchEvent(new Event('focus'));
      await vi.advanceTimersByTimeAsync(31_000);
      fireEvent.click(screen.getByRole('button', { name: '刷新代理概览' }));
    });
    expect(fetchMock.mock.calls.filter(([url]) => url === '/api/agent-summary')).toHaveLength(1);
    await act(async () => { resolve(jsonResponse(overview)); });
    hidden = true;
    const count = fetchMock.mock.calls.length;
    await act(async () => {
      document.dispatchEvent(new Event('visibilitychange'));
      await vi.advanceTimersByTimeAsync(90_000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(count);
    hidden = false;
    await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
    expect(fetchMock.mock.calls.filter(([url]) => url === '/api/agent-summary')).toHaveLength(2);
    await act(async () => { resolve(jsonResponse(overview)); });
    cleanup();
    const finalCount = fetchMock.mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(60_000); window.dispatchEvent(new Event('focus')); });
    expect(fetchMock).toHaveBeenCalledTimes(finalCount);
  });

  it('renders successful job rows and preserves them after a network error', async () => {
    let fail = false;
    mockFetch(url => {
      if (url === '/api/ai-jobs?limit=100') {
        if (fail) return Promise.reject(new Error('网络断开'));
        return jsonResponse({ jobs: [{ id: 9, job_code: 'JOB-9', job_name: '采集', status: 'success', duration_ms: 0 }] });
      }
    });
    render(<AgentPanel />);
    fireEvent.click(screen.getByRole('button', { name: '定时执行' }));
    await screen.findByText('JOB-9');
    expect(screen.getByText('0.0s')).toBeInTheDocument();
    fail = true;
    fireEvent.click(screen.getByRole('button', { name: '刷新任务执行' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('网络断开');
    expect(screen.getByText('JOB-9')).toBeInTheDocument();
  });

  it('rejects malformed successful list data rather than displaying an empty list', async () => {
    mockFetch(url => url === '/api/ai-jobs?limit=100' ? jsonResponse({ jobs: null }) : undefined);
    render(<AgentPanel />);
    expect(await screen.findByRole('alert')).toHaveTextContent('响应格式不正确');
    expect(screen.queryByText('暂无符合条件的执行记录')).not.toBeInTheDocument();
  });
});

describe('执行结果与快捷筛选', () => {
  it('reads only the selected run and distinguishes zero predictions from absent evidence', async () => {
    const job = { id: 42, job_code: 'prediction', job_name: '生成预测', owner_agent: 'data_agent', status: 'failed', started_at: null, finished_at: null, duration_ms: null, retry_count: 1 };
    let output = true;
    const fetchMock = mockFetch(url => {
      if (url === '/api/ai-jobs?limit=100&status=failed') return jsonResponse({ jobs: [job] });
      if (url === '/api/ai-jobs/42') return jsonResponse({ ...job, has_error: true, input_refs: {}, output_refs: output ? { result: { predictions: 0 } } : {}, observed_at: new Date().toISOString(), trace_gap: '无关联记录' });
    });
    render(<AgentPanel />);
    fireEvent.click(await screen.findByRole('button', { name: /近 24 小时失败/ }));
    const button = await screen.findByText('查看结果');
    expect(fetchMock.mock.calls.some(([url]) => url === '/api/ai-jobs/42')).toBe(false);
    fireEvent.click(button);
    expect(await screen.findByText(/预测条数/)).toHaveTextContent('预测条数 · 0');
    expect(screen.getByText(/核对服务器日志/)).toHaveTextContent('#42');
    output = false;
    fireEvent.click(screen.getByText('刷新执行结果'));
    expect(await screen.findByText(/没有可展示的产出记录/)).toBeInTheDocument();
    expect(screen.queryByText(/预测条数/)).not.toBeInTheDocument();
  });
});
