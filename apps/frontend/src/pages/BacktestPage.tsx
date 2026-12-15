/** Backtest Center — 回测实验室页面。
 *
 * 功能：
 *   1. 回测运行列表（历史记录）
 *   2. 新建回测表单（模型选择、时间范围、过滤器）
 *   3. 回测详情（指标仪表盘、资金曲线、模型对比）
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../core/apiClient';
import type { BacktestRun, BacktestWindow, BacktestResult, DashboardBacktestEquityItem } from '../core/types';
import { PageHeader, Card, DataTable, LoadingSpinner } from '../shared/components';
import { modelNameLabel } from '../shared/constants';
import { formatTimestamp } from '../shared/utils';
import useReadOnlyResource from '../features/command-center/useReadOnlyResource';
import ReadEvidenceStatus from './ReadEvidenceStatus';
import BacktestCheck from './BacktestCheck';
import { simulatedProfit } from './BacktestPeriods';
import BacktestComparison, { CURRENT_METHODOLOGY_VERSION, runConditions } from './BacktestComparison';
import { reuseConditions } from './backtestReuse';
import './BusinessEvidence.css';
import BacktestPerformanceCharts from '../visualization/backtest/BacktestPerformanceCharts';

// —— 类型 ——

interface BacktestFormState {
  modelNames: string;
  timeStart: string;
  timeEnd: string;
  oddsMin: string;
  oddsMax: string;
  evMin: string;
  minModelProb: string;
  signalStrength: string;
  walkForward: boolean;
  submitting: boolean;
  error: string | null;
  success: string | null;
}

const DEFAULT_FORM: BacktestFormState = {
  modelNames: '',
  timeStart: '',
  timeEnd: '',
  oddsMin: '',
  oddsMax: '',
  evMin: '',
  minModelProb: '35',
  signalStrength: 'strong',
  walkForward: true,
  submitting: false,
  error: null,
  success: null,
};

function methodologyVersion(config: Record<string, unknown> | null | undefined): number {
  const version = config?.methodology_version;
  return typeof version === 'number' ? version : 1;
}

// —— 组件 ——

export default function BacktestPage() {
  const fetchRuns = useCallback(async () => {
    const data = await api.backtests.list({ limit: 30 });
    if (!Array.isArray(data.runs) || data.runs.length > 30 || !Number.isSafeInteger(data.total) || data.total < data.runs.length
      || data.runs.some(r => !Number.isSafeInteger(r.id) || r.id <= 0 || typeof r.name !== 'string' || typeof r.status !== 'string')
      || new Set(data.runs.map(r => r.id)).size !== data.runs.length) throw new Error('回测列表格式不正确');
    return data;
  }, []);
  const runResource = useReadOnlyResource(fetchRuns);
  const runs = runResource.data?.runs ?? [];
  const loading = runResource.loading;
  const loadRuns = runResource.refresh;
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState('');
  const [method, setMethod] = useState('');
  const [page, setPage] = useState(1);
  const [rerun, setRerun] = useState<{ source: number; result: number } | null>(null);
  const [compared, setCompared] = useState<number[]>([]);
  const filteredRuns = runs.filter(r => (!status || r.status === status)
    && (!method || (method === 'current' ? methodologyVersion(r.config) >= CURRENT_METHODOLOGY_VERSION : methodologyVersion(r.config) < CURRENT_METHODOLOGY_VERSION))
    && `${r.id} ${r.name} ${runConditions(r.config)} ${r.config?.model_names ?? ""}`.toLowerCase().includes(search.trim().toLowerCase()));
  const pageCount = Math.max(1, Math.ceil(filteredRuns.length / 10));
  const currentPage = Math.min(page, pageCount);
  const visibleRuns = filteredRuns.slice((currentPage - 1) * 10, currentPage * 10);
  const [selectedRun, setSelectedRun] = useState<number | null>(null);
  const [selectedRunRecord, setSelectedRunRecord] = useState<BacktestRun | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [detailAt, setDetailAt] = useState<number | null>(null);
  const [allResults, setResults] = useState<BacktestResult[]>([]);
  const [windows, setWindows] = useState<BacktestWindow[]>([]);
  const currentDetail = React.useMemo(() => selectedRunRecord
    ? { run: selectedRunRecord, windows, results: allResults } : null, [selectedRunRecord, windows, allResults]);
  const results = allResults.filter(r => r.window_index === null);
  const [form, setForm] = useState<BacktestFormState>(DEFAULT_FORM);
  const [reuse, setReuse] = useState<{ id: number; completed: boolean; original: BacktestFormState; draft: BacktestFormState } | null>(null);
  const formPanel = useRef<HTMLFormElement>(null);
  useEffect(() => {
    if (reuse) {
      formPanel.current?.focus({ preventScroll: true });
      formPanel.current?.scrollIntoView?.({ block: 'start' });
    }
  }, [reuse]);
  const minimum = Number(form.minModelProb || '35');
  const weak = form.signalStrength === 'weak';
  const lower = weak ? 30 : form.signalStrength === 'strong' ? 40 : 0;
  const probability = minimum > lower ? `至少 ${minimum}%` : lower ? `超过 ${lower}%` : '不限概率';
  const invalid = form.timeStart && form.timeEnd && form.timeStart > form.timeEnd
    ? '开始日期不能晚于结束日期，请调整日期。'
    : weak && minimum > 40 ? '这个范围最高为 40%，请调低最低模型概率或切换范围。'
    : [form.oddsMin, form.oddsMax].some(value => value && Number(value) <= 1) ? '赔率必须大于 1。'
    : form.oddsMin && form.oddsMax && Number(form.oddsMin) > Number(form.oddsMax)
      ? '最低赔率不能高于最高赔率，请调整赔率范围。'
    : form.modelNames.trim() && !form.modelNames.replace(/[,，\s]/g, '') ? '请填写模型名称或清空该项。' : '';
  const models = form.modelNames.split(/[,，]/).map(name => name.trim()).filter(Boolean);
  const describe = (f: BacktestFormState) => ({
    模型: f.modelNames.split(/[,，]/).map(n => n.trim()).filter(Boolean).join('、') || '全部启用模型',
    开始日期: f.timeStart || '不限', 结束日期: f.timeEnd || '不限',
    概率范围: f.signalStrength === 'strong' ? '超过 40%' : f.signalStrength === 'weak' ? '超过 30% 至 40%' : '全部',
    最低模型概率: Number(f.minModelProb || '35') + '%',
    最低赔率: f.oddsMin ? Number(f.oddsMin) : '不限', 最高赔率: f.oddsMax ? Number(f.oddsMax) : '不限',
    最低预期收益率: f.evMin ? Number(f.evMin) + '%' : '不限',
    统计方式: f.walkForward ? '按时段检查' : '整段合计',
  });
  const previous: Record<string, string | number> = reuse ? describe(reuse.original) : {};
  const changes = reuse ? Object.entries(describe(form)).filter(([key, value]) => previous[key] !== value) : [];
  const conditions = [
    '胜平负', models.join('、') || '全部启用模型', probability + (weak ? '，且不超过 40%' : ''),
    form.oddsMin && `赔率至少 ${form.oddsMin}`, form.oddsMax && `赔率最高 ${form.oddsMax}`,
    form.evMin && `预期收益率至少 ${form.evMin}%`, form.walkForward ? '按时段检查' : '整段合计',
  ].filter(Boolean).join(' · ');
  const [equityData, setEquityData] = useState<DashboardBacktestEquityItem[]>([]);
  const [equityLoading, setEquityLoading] = useState(false);
  const [equityError, setEquityError] = useState<string | null>(null);
  const [equityAt, setEquityAt] = useState<number | null>(null);
  const requestVersion = useRef(0);
  const curveVersion = useRef(0);
  const activeId = useRef<number | null>(null);
  useEffect(() => () => { requestVersion.current += 1; curveVersion.current += 1; }, []);

  const loadCurve = useCallback(async (runId: number, version: number) => {
    const curve = ++curveVersion.current;
    setEquityLoading(true);
    setEquityError(null);
    try {
      const response = await api.dashboard.backtestEquity({ run_id: runId });
      const emptyResponse = response as unknown as { empty?: boolean; empty_reason?: string };
      if (emptyResponse.empty_reason === '无法读取回测视图') throw new Error(emptyResponse.empty_reason);
      if (!response.data && emptyResponse.empty !== true) throw new Error('窗口趋势格式不正确');
      const rows = response.data?.series ?? [];
      if (!Array.isArray(rows) || rows.some(row => row.run_id !== runId || Object.values(row).some(value => typeof value === 'number' && !Number.isFinite(value)))) throw new Error('窗口趋势与所选运行不一致');
      if (version !== requestVersion.current || curve !== curveVersion.current) return;
      setEquityData(rows);
      setEquityAt(Date.now());
    } catch (failure) {
      if (version === requestVersion.current && curve === curveVersion.current) setEquityError(failure instanceof Error ? failure.message : '窗口趋势数据加载失败');
    } finally {
      if (version === requestVersion.current && curve === curveVersion.current) setEquityLoading(false);
    }
  }, []);

  const detailPanel = useRef<HTMLDivElement>(null);
  const loadDetail = useCallback(async (runId: number) => {
    const version = ++requestVersion.current;
    curveVersion.current += 1;
    const changed = activeId.current !== runId;
    activeId.current = runId;
    setSelectedRun(runId);
    if (changed) requestAnimationFrame(() => detailPanel.current?.scrollIntoView?.({ block: 'start' }));
    if (changed) {
      setSelectedRunRecord(null); setResults([]); setWindows([]); setDetailAt(null);
      setEquityData([]); setEquityAt(null);
    }
    setDetailLoading(true); setDetailError(null); setEquityError(null); setEquityLoading(false);
    try {
      const data = await api.backtests.get(runId);
      if (data.run?.id !== runId) throw new Error('回测详情与所选运行不一致');
      if (!Array.isArray(data.results) || data.results.some(row => !row || typeof row.model_name !== 'string'
        || !Number.isSafeInteger(row.n_bets) || row.n_bets < 0
        || [row.roi, row.hit_rate, row.max_drawdown_pct, row.total_profit].some(v => v != null && !Number.isFinite(v))
        || (row.max_drawdown_pct != null && row.max_drawdown_pct < 0)
        || Object.values(row).some(value => typeof value === 'number' && !Number.isFinite(value)))) throw new Error('回测指标格式不正确');
      if (version !== requestVersion.current) return;
      setSelectedRunRecord(data.run);
      setResults(data.results);
      setWindows(Array.isArray(data.windows) ? data.windows : []);
      setDetailAt(Date.now());
      void loadCurve(runId, version);
    } catch (failure) {
      if (version === requestVersion.current) setDetailError(failure instanceof Error ? failure.message : '加载回测详情失败');
    } finally {
      if (version === requestVersion.current) setDetailLoading(false);
    }
  }, [loadCurve]);

  // —— 提交新建回测 ——
  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (invalid || form.submitting) return;
    setRerun(null);
    setForm((f) => ({ ...f, submitting: true, error: null, success: null }));

    const body: Record<string, unknown> = {
      signal_strength: form.signalStrength,
      walk_forward: form.walkForward,
      min_model_prob: minimum / 100,
    };

    if (models.length) body.model_names = models;
    if (form.timeStart) body.time_start = form.timeStart;
    if (form.timeEnd) body.time_end = form.timeEnd;
    if (form.oddsMin) body.odds_min = parseFloat(form.oddsMin);
    if (form.oddsMax) body.odds_max = parseFloat(form.oddsMax);
    if (form.evMin) body.ev_min = parseFloat(form.evMin) / 100;

    try {
      const result = await api.backtests.create(body);
      if (result.status === 'skipped') throw new Error('已有回测正在运行，本次没有启动。请稍后再试。');
      if (result.status === 'error' && result.error === 'no models to test') throw new Error('没有启用的模型，请先检查模型设置。');
      if (result.status === 'no_data' || (result.status === 'ok' && result.total_bets === 0)) {
        setForm(f => ({ ...f, submitting: false, error: '没有符合条件的模拟记录，请扩大日期范围或放宽筛选条件。' }));
        await loadRuns();
        return;
      }
      if (result.status !== 'ok' || !result.run_id || !Number.isSafeInteger(result.run_id) || result.run_id < 1 || result.run_id === reuse?.id) throw new Error('未能确认回测结果，请先刷新回测列表核对。');
      setForm(f => ({ ...f, submitting: false, success: `回测 #${result.run_id} 已完成` }));
      if (reuse?.completed) setRerun({ source: reuse.id, result: result.run_id });
      await Promise.all([loadRuns(), loadDetail(result.run_id)]);
    } catch (err) {
      setForm((f) => ({
        ...f,
        submitting: false,
        error: (err as Error).message || '提交失败',
      }));
    }
  };

  // —— 指标渲染 ——
  const fmtPct = (v: number | null | undefined) =>
    v != null && Number.isFinite(v) ? `${(v * 100).toFixed(2)}%` : '—';
  const fmtNum = (v: number | null | undefined, decimals = 2) =>
    v != null && Number.isFinite(v) ? v.toFixed(decimals) : '—';

  const statusLabel = (s: string) => {
    const map: Record<string, string> = {
      pending: '等待中', running: '运行中', completed: '已完成',
      failed: '失败', cancelled: '已取消',
    };
    return map[s] || s;
  };

  const statusClass = (s: string) => {
    if (s === 'completed') return 'fqp-status-ok';
    if (s === 'running') return 'fqp-status-warn';
    if (s === 'failed') return 'fqp-status-err';
    return '';
  };

  const selectedRunIsLegacy = selectedRunRecord != null
    && methodologyVersion(selectedRunRecord.config) < CURRENT_METHODOLOGY_VERSION;

  // —— 渲染 ——
  return (
    <div className="be-page">
      <PageHeader
        title="历史回测"
        subtitle="用赛前赔率模拟过去的选择。同一场比赛的不同玩法分别计次。历史结果不能保证未来表现。"
      />

      <ReadEvidenceStatus resource={runResource} label="刷新回测列表" note={`已获取 ${runs.length} / 最多 30 条 · 数据库共 ${runResource.data?.total ?? '—'} 条 · 筛选 ${filteredRuns.length} 条；可见时每30秒刷新`} />

      <Card title="新建回测" entranceDelay={300}>
        <form ref={formPanel} tabIndex={-1} aria-label="新建回测" onSubmit={handleSubmit} className="fqp-form bt-form">
          {reuse && <div className="period-reading">
            <strong>沿用回测 #{reuse.id} 的条件</strong>
            <div>已填入当时的模型名单。数据或模型版本可能有更新。点击“开始回测”才会另建记录。</div>
            <div>{reuse.completed ? '完成后自动对照两次结果。' : '原记录未完成，本次只展示新结果。'}</div>
            <div className="be-actions">
              <button type="button" disabled={form.submitting || !changes.length} onClick={() => setForm(reuse.original)}>恢复历史条件</button>
              <button type="button" disabled={form.submitting} onClick={() => { setForm(reuse.draft); setReuse(null); }}>返回原草稿</button>
            </div>
          </div>}
          <fieldset className="bt-setup" disabled={form.submitting} onChange={() => setForm(f => ({ ...f, error: null, success: null }))}>
            <legend>想看看哪类预测过去能否盈利？</legend>
            <div className="bt-choices">
              {[
                ['strong', '35', '模型估计超过 40%'],
                ['weak', '30', '超过 30%，不超过 40%'],
                ['all', '0', '不限预测概率'],
              ].map(([signalStrength, minModelProb, title]) => (
                <button key={signalStrength} type="button"
                  aria-pressed={form.signalStrength === signalStrength && minimum <= (signalStrength === 'strong' ? 40 : Number(minModelProb))}
                  onClick={() => setForm(f => ({ ...f, signalStrength, minModelProb, error: null, success: null }))}>
                  {title}
                </button>
              ))}
            </div>
            <p className="be-note">每个模型每场只模拟一个胜平负选项。先按条件筛选，再选预期收益率最高的一项，可能与概率最高的一项不同。</p>
            <strong>检查哪段时间？</strong>
            <div className="bt-choices">
              {[30, 90, 365].map(days => (
                <button key={days} type="button" onClick={() => {
                  const day = (ago: number) => new Date(Date.now() + (8 - ago * 24) * 3600000).toISOString().slice(0, 10);
                  setForm(f => ({ ...f, timeStart: day(days), timeEnd: day(1), error: null, success: null }));
                }}>近 {days} 天</button>
              ))}
              <button type="button" onClick={() => setForm(f => ({ ...f, timeStart: '', timeEnd: '', error: null, success: null }))}>不限日期</button>
            </div>
            <p className="be-note">快捷日期截至北京时间昨天。也可手动填写，留空的一端不限。按比赛业务日期筛选，包含首尾两天。</p>
          <div className="fqp-form-row">
            <div className="fqp-form-group">
              <label htmlFor="bt-time-start">开始日期</label>
              <input id="bt-time-start"
                type="date"
                value={form.timeStart}
                onChange={(e) => setForm((f) => ({ ...f, timeStart: e.target.value }))}
              />
            </div>
            <div className="fqp-form-group">
              <label htmlFor="bt-time-end">结束日期</label>
              <input id="bt-time-end"
                type="date"
                value={form.timeEnd}
                onChange={(e) => setForm((f) => ({ ...f, timeEnd: e.target.value }))}
              />
            </div>
          </div>

          <details>
            <summary>调整模型、概率和赔率范围</summary>
            <div className="fqp-form-row">
              <div className="fqp-form-group">
                <label htmlFor="bt-model-names">模型名称（逗号分隔，留空=全部活跃）</label>
                <input id="bt-model-names"
                  type="text"
                  value={form.modelNames}
                  onChange={(e) => setForm((f) => ({ ...f, modelNames: e.target.value }))}
                  placeholder="market_baseline, maher_poisson, dixon_coles, elo_rating"
                />
              </div>
              <div className="fqp-form-group">
                <label htmlFor="bt-signal-strength">信号强度</label>
                <select id="bt-signal-strength"
                  value={form.signalStrength}
                  onChange={(e) => setForm((f) => ({ ...f, signalStrength: e.target.value }))}
                >
                  <option value="strong">强信号（超过 40%）</option>
                  <option value="weak">弱信号（超过 30%，最高 40%）</option>
                  <option value="all">全部</option>
                </select>
              </div>
            </div>

            <div className="fqp-form-row">
              <div className="fqp-form-group">
                <label htmlFor="bt-odds-min">最低赔率</label>
                <input id="bt-odds-min"
                  type="number" step="any" min="1" max="1000000"
                  value={form.oddsMin}
                  onChange={(e) => setForm((f) => ({ ...f, oddsMin: e.target.value }))}
                  placeholder="1.5"
                />
              </div>
              <div className="fqp-form-group">
                <label htmlFor="bt-odds-max">最高赔率</label>
                <input id="bt-odds-max"
                  type="number" step="any" min="1" max="1000000"
                  value={form.oddsMax}
                  onChange={(e) => setForm((f) => ({ ...f, oddsMax: e.target.value }))}
                  placeholder="5.0"
                />
              </div>
              <div className="fqp-form-group">
                <label htmlFor="bt-ev-min">最低预期收益率（%）</label>
                <input id="bt-ev-min"
                  type="number" step="0.01" min="-100"
                  value={form.evMin}
                  onChange={(e) => setForm((f) => ({ ...f, evMin: e.target.value }))}
                  placeholder="例如 2 表示 2%"
                />
              </div>
              <div className="fqp-form-group">
                <label htmlFor="bt-model-prob">最低模型概率（%）</label>
                <input id="bt-model-prob"
                  type="number" step="0.01" min="0" max="100" placeholder="35"
                  value={form.minModelProb}
                  onChange={(e) => setForm((f) => ({ ...f, minModelProb: e.target.value }))}
                />
              </div>
            </div>

            <div className="fqp-form-row">
              <div className="fqp-form-group">
                <label>
                  <input
                    type="checkbox"
                    checked={form.walkForward}
                    onChange={(e) => setForm((f) => ({ ...f, walkForward: e.target.checked }))}
                  />{' '}
                  滚动时间窗（不重训模型）
                </label>
                <div className="fqp-muted" style={{ marginTop: '6px', fontSize: '12px' }}>
                  开启后，从最早可用比赛日期往后第 366 天开始统计，每段 90 天，每次移动 90 天。跨度不足 366 天时改算整段。
                </div>
              </div>
            </div>

          </details>
          <div className="period-reading" aria-live="polite">
            {reuse && <div>
              <strong>与回测 #{reuse.id} 相比{changes.length ? `，改了 ${changes.length} 项` : '，条件未变'}</strong>
              {changes.map(([key, value]) => <div key={key}>{key}从 {previous[key]} 改为 {value}</div>)}
            </div>}
            <strong>本次条件</strong>
            <div>{form.timeStart || '最早可用日期'} 至 {form.timeEnd || '最新可用日期'}</div>
            <div>{conditions}</div>
            {form.walkForward && <div>可用比赛日期相隔不足 366 天时算整段，否则前 366 天不计入结果。</div>}
            {invalid && <div className="fqp-error-msg">{invalid}</div>}
          </div>
          </fieldset>
          <button type="submit" className="fqp-btn fqp-btn-primary" disabled={form.submitting || !!invalid}>
            {form.submitting ? '运行中...' : '开始回测'}
          </button>

          {form.error && <p role="alert" className="fqp-error-msg">{form.error}</p>}
          {form.success && <p className="fqp-success-msg">{form.success}</p>}
        </form>
      </Card>

      {/* Selected run owns independent detail and window evidence. */}
      <div ref={detailPanel} style={{ scrollMarginTop: 80 }}>
        {selectedRun && (
          <Card title={`回测详情 #${selectedRun}`} >
            <ReadEvidenceStatus label="刷新回测详情" resource={{ data: selectedRunRecord, loading: detailLoading, error: detailError, receivedAt: detailAt, refresh: () => loadDetail(selectedRun) }} note={`回测 #${selectedRun}的存档结果`} />
            {rerun?.result === selectedRun && currentDetail && !detailLoading && !detailError && (
              <BacktestComparison key={rerun.source + '-' + selectedRun} first={rerun.source} second={selectedRun}
                current={currentDetail} />
            )}
            {detailLoading && !selectedRunRecord ? (
              <LoadingSpinner />
            ) : !selectedRunRecord ? null : results.length === 0 ? (
              <p className="fqp-muted">暂无该回测的聚合结果</p>
            ) : (
              <div>
                {selectedRunIsLegacy && (
                  <div
                    role="alert"
                    style={{
                      marginBottom: 16,
                      padding: '12px 14px',
                      borderRadius: 8,
                      color: 'var(--fqp-warning)',
                      background: 'rgba(255,193,7,0.08)',
                      border: '1px solid rgba(255,193,7,0.28)',
                    }}
                  >
                    旧口径结果仅供归档。请使用当前 V{CURRENT_METHODOLOGY_VERSION} 口径重新回测，按预测时点对应的盘口评估。
                  </div>
                )}

                <p>模拟盈亏按回测资金单位记录，每投入 100 元的盈亏按收益率（ROI）折算。不同模型可能选中不同的比赛。</p>
                {results.map(row => (
                  <section className="be-model-result" key={row.model_name}>
                    <strong>{modelNameLabel(row.model_name)}</strong>
                    {row.n_bets > 0 ? (
                      <BacktestCheck key={selectedRun} row={row} rows={allResults} windows={windows}
                        current={methodologyVersion(selectedRunRecord.config) === CURRENT_METHODOLOGY_VERSION}
                        stake={selectedRunRecord.config?.stake_per_bet}>
                        <dl className="be-totals">
                          <div><dt>全程模拟净盈亏</dt><dd>{simulatedProfit(row.total_profit)}</dd></div>
                          <div><dt>每投入 100 元</dt><dd>{row.roi == null ? '—' : row.roi === 0 ? '持平' :
                            `${row.roi > 0 ? '赚' : '亏'} ${fmtNum(Math.abs(row.roi) * 100)} 元`}</dd></div>
                          <div><dt>从资金高点最多跌了</dt><dd>{row.max_drawdown_pct == null ? '—' : fmtNum(row.max_drawdown_pct) + '%'}</dd></div>
                          <div><dt>最长连续亏损</dt><dd>{Number.isSafeInteger(row.longest_losing_streak) && row.longest_losing_streak >= 0 && row.longest_losing_streak <= row.n_bets ? row.longest_losing_streak + ' 次' : '—'}</dd></div>
                        </dl>
                        <p>模拟 {row.n_bets} 次，命中 {row.n_wins} 次。最大跌幅按每次模拟后的资金计算，可能跨越多次亏损。</p>
                      </BacktestCheck>
                    ) : <p>没有符合条件的模拟记录，暂时无法判断表现。</p>}
                  </section>
                ))}
                <details>
                  <summary>查看完整指标和风险说明</summary>
                    {!selectedRunIsLegacy && <p className="be-note">初筛条件为至少 1,000 次模拟、收益率为正、最大回撤低于 30%、命中率高于 30%。</p>}
                    <p className="be-note">最大回撤指资金从高点到随后低点的最大跌幅。Brier 分数和对数损失衡量预测概率与赛果的偏差，越低越好。夏普比率衡量承担波动换来的收益，盈利因子是总盈利与总亏损绝对值之比。</p>
                  <DataTable
                    columns={[
                      {
                        key: 'model_name', title: '模型', width: '190px',
                        render: (_: unknown, row: BacktestResult) => modelNameLabel(row.model_name),
                      },
                      { key: 'n_bets', title: '投注数', width: '80px' },
                      { key: 'n_wins', title: '命中', width: '80px' },
                      {
                        key: 'hit_rate', title: '命中率', width: '80px',
                        render: (_: unknown, row: BacktestResult) => row.n_bets ? fmtPct(row.hit_rate) : '—',
                      },
                      {
                        key: 'roi', title: '收益率', width: '80px',
                        render: (_: unknown, row: BacktestResult) => (
                          <span style={{ color: (row.roi ?? 0) >= 0 ? '#10b981' : '#ef4444' }}>
                            {row.n_bets ? fmtPct(row.roi) : '—'}
                          </span>
                        ),
                      },
                      {
                        key: 'total_profit', title: '模拟盈亏', width: '90px',
                        render: (_: unknown, row: BacktestResult) => (
                          <span style={{ color: row.total_profit >= 0 ? '#10b981' : '#ef4444' }}>
                            {fmtNum(row.total_profit)}
                          </span>
                        ),
                      },
                      { key: 'avg_odds', title: '平均赔率', width: '70px', render: (_: unknown, row: BacktestResult) => fmtNum(row.avg_odds) },
                      { key: 'brier_score', title: 'Brier', width: '80px', render: (_: unknown, row: BacktestResult) => fmtNum(row.brier_score, 4) },
                      { key: 'log_loss', title: '对数损失', width: '80px', render: (_: unknown, row: BacktestResult) => fmtNum(row.log_loss, 4) },
                      { key: 'clv', title: '预测概率优势', width: '120px', render: (_: unknown, row: BacktestResult) => fmtNum(row.clv, 4) },
                      {
                        key: 'max_drawdown_pct', title: '最大回撤', width: '90px',
                        render: (_: unknown, row: BacktestResult) => (
                          <span style={{ color: '#ef4444' }}>{row.n_bets && row.max_drawdown_pct != null ? fmtNum(row.max_drawdown_pct, 1) + '%' : '—'}</span>
                        ),
                      },
                      {
                        key: 'longest_losing_streak', title: '最长连亏', width: '80px',
                      },
                      { key: 'sharpe_ratio', title: '夏普比率', width: '80px', render: (_: unknown, row: BacktestResult) => fmtNum(row.sharpe_ratio) },
                      {
                        key: 'profit_factor', title: '盈利因子', width: '90px',
                        render: (_: unknown, row: BacktestResult) => fmtNum(row.profit_factor),
                      },
                    ]}
                    rows={results}
                    loading={false}
                    emptyText="暂无回测结果"
                  />

                  <p>预测概率优势为模型概率减去推荐时市场概率；当前回测未采集真实收盘赔率 CLV。</p>

                </details>

                <ReadEvidenceStatus label="刷新窗口趋势" resource={{ data: equityAt === null ? null : equityData, loading: equityLoading, error: equityError, receivedAt: equityAt, refresh: () => loadCurve(selectedRun, requestVersion.current) }} note={`回测 #${selectedRun} 按测试时段展示，不能当作每日余额`} />
                <BacktestPerformanceCharts
                  results={results.filter(row => row.n_bets > 0)}
                  windowRows={equityData}
                  loading={equityAt === null && equityLoading}
                  error={equityAt === null ? equityError : null}
                />
              </div>
            )}
          </Card>
        )}

      </div>
      {/* 回测历史列表 */}
      <Card title="回测历史">
        <div className="be-toolbar">
          <label>搜索回测记录<input type="search" value={search} onChange={e => { setSearch(e.target.value); setPage(1); }} /></label>
          <label>运行状态<select value={status} onChange={e => { setStatus(e.target.value); setPage(1); }}><option value="">全部状态</option>{Array.from(new Set(['pending', 'running', 'completed', 'failed', 'cancelled', ...runs.map(r => r.status), ...(status ? [status] : [])])).map(value => <option key={value} value={value}>{statusLabel(value)}</option>)}</select></label>
          <label>回测口径<select value={method} onChange={e => { setMethod(e.target.value); setPage(1); }}><option value="">全部口径</option><option value="current">当前口径</option><option value="legacy">旧口径</option></select></label>
          <button type="button" onClick={() => { setSearch(''); setStatus(''); setMethod(''); setPage(1); }}>清空回测筛选</button>
        </div>
        <p className="be-note">筛选仅覆盖本次获取的最近30条；全局总数来自数据库计数。</p>
        <div className="be-actions">
          <strong>选两条已完成的记录对照盈亏（{compared.length}/2）</strong>
          {compared.map(id => <button key={id} onClick={() => setCompared(ids => ids.filter(n => n !== id))}>移除 #{id}</button>)}
        </div>
        {compared.length === 2 && <BacktestComparison key={compared.join('-')} first={compared[0]} second={compared[1]} />}
        {loading ? <LoadingSpinner /> : !visibleRuns.length ? (
          <p>{runResource.error && !runResource.data ? "回测列表读取失败，请刷新" : runs.length ? "未找到符合筛选的回测，请清空筛选" : "暂无回测记录，请创建新的回测"}</p>
        ) : visibleRuns.map(row => {
          const checked = compared.includes(row.id);
          const saved = reuseConditions(row.config);
          const version = methodologyVersion(row.config);
          return <article className="bt-history" key={row.id} aria-current={selectedRun === row.id}>
            <div>
              <div className="be-match-meta">
                <span>#{row.id}</span><strong>{row.name}</strong>
                <span className={statusClass(row.status)}>{statusLabel(row.status)}</span>
                <span>{version >= CURRENT_METHODOLOGY_VERSION ? '当前 V' + version : '旧口径'}</span>
                <span>创建于 {formatTimestamp(row.created_at)}</span>
              </div>
              <div>{runConditions(row.config)}</div>
              {typeof saved === 'string' && <div className="be-note">无法沿用 · {saved}</div>}
            </div>
            <div className="be-actions">
              {typeof saved !== 'string' && <button disabled={form.submitting} aria-label={`沿用回测 #${row.id} 的条件`}
                onClick={() => {
                  const original = { ...DEFAULT_FORM, ...saved };
                  setReuse({ id: row.id, completed: row.status === 'completed', original, draft: reuse?.draft ?? { ...form, error: null, success: null } });
                  setForm(original);
                }}>沿用条件</button>}
              <button aria-pressed={checked} aria-label={`对照回测 #${row.id}`}
                disabled={!checked && (row.status !== 'completed' || compared.length >= 2)}
                onClick={() => setCompared(ids => checked ? ids.filter(n => n !== row.id) : [...ids, row.id])}>
                {checked ? '取消对照' : '加入对照'}
              </button>
              <button onClick={() => loadDetail(row.id)}>查看</button>
            </div>
          </article>;
        })}
        <div className="be-pagination">
          <button type="button" aria-label="上一页回测" disabled={currentPage === 1} onClick={() => setPage(currentPage - 1)}>上一页</button>
          <span>{currentPage} / {pageCount} 页</span>
          <button type="button" aria-label="下一页回测" disabled={currentPage === pageCount} onClick={() => setPage(currentPage + 1)}>下一页</button>
        </div>
      </Card>
    </div>
  );
}
