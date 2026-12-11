/** Typed fetch wrapper for all FQP backend APIs. */

import { ApiError } from './types';
import type { ModuleCategory, SidebarPanel } from '../panelRegistry';
import type {
  Team,
  FeatureSnapshot,
  ObservedFeatureBatchSummary,
  Prediction,
  SimulationTicket,
  Settlement,
  SettlementSummary,
  DailyReview,
  WeeklyReview,
  MonthlyReview,
  ErrorAnalysis,
  ErrorSummary,
  PlayTypeWinRate,
  BacktestRun,
  BacktestWindow,
  BacktestResult,
  AgentTask, JobRun, AuditLog, ReviewGate, AgentSummary, AgentDefinition,
  SchedulerStatus, StaleJob, StaleTask, MatchDetailSections,
} from './types';

export interface RuntimeModule {
  moduleCode: string;
  moduleName: string;
  category: ModuleCategory;
  required: boolean;
  safeDisable: boolean;
  status: 'active' | 'inactive' | 'coming_soon' | 'disabled';
  disabled: boolean;
  dependsOn: string[];
  panels: string[];
}

export interface ModelProviderPreset {
  providerCode: string;
  displayName: string;
  protocol: string;
  defaultBaseUrl: string;
  defaultModel: string;
  recommendedModels: string[];
  capabilities: string[];
  documentationUrl: string;
  requiresApiKey: boolean;
  authMethods: ('api_key' | 'oauth' | 'none')[];
  oauthLabel: string | null;
  modelCount: number;
  engine: string;
}

export interface ModelProviderConnection {
  providerCode: string;
  displayName: string;
  baseUrl: string;
  defaultModel: string;
  enabled: boolean;
  hasApiKey: boolean;
  apiKeyMask: string | null;
  updatedAt: string | null;
  lastTestAt: string | null;
  lastTestStatus: 'passed' | 'failed' | null;
  lastTestMessage: string | null;
  requiresApiKey: boolean;
  authType: 'api_key' | 'oauth' | 'none';
  hasCredential: boolean;
  apiProtocol: string | null;
}

export interface ProviderModel {
  id: string; name: string; api: string; input: string[]; reasoning: boolean;
  contextWindow: number | null; maxTokens: number | null;
}

export interface ProviderLogin {
  loginId: string; providerCode: string;
  status: 'working' | 'waiting' | 'connected' | 'failed' | 'cancelled' | 'expired';
  expiresAt: number;
  events: { type: string; url?: string | null; message?: string; instructions?: string; userCode?: string; verificationUri?: string | null }[];
  prompt: { id: string; type: 'text' | 'secret' | 'manual_code' | 'select'; message: string; options: { id: string; label: string }[] } | null;
  provider: ModelProviderConnection | null;
}

export interface ProviderConfigPayload {
  providerCode: string; displayName?: string; baseUrl?: string; defaultModel: string;
  apiKey?: string; enabled: boolean; authType?: 'api_key' | 'oauth' | 'none';
  apiProtocol?: string; providerEnv?: Record<string, string>;
}

export interface AgentModelBinding {
  agentCode: string;
  agentName: string;
  providerCode: string | null;
  providerName: string | null;
  model: string | null;
  enabled: boolean;
  providerEnabled: boolean;
  providerTestStatus: 'passed' | 'failed' | null;
  updatedAt: string | null;
}

export interface ModelInvocationAudit {
  agentCode: string;
  providerCode: string | null;
  model: string | null;
  status: 'succeeded' | 'failed';
  promptLength: number;
  responseLength: number;
  durationMs: number;
  errorCode: string | null;
  createdAt: string | null;
}

export interface ReportAutomationState {
  enabled: boolean;
  agentCode: string;
  agentReady: boolean;
  providerName: string | null;
  model: string | null;
}

export interface AgentWorkspaceTask {
  id: number;
  title: string;
  agentCode: string;
  providerCode: string;
  model: string;
  reviewNote: string | null;
  prompt: string;
  response: string;
  reviewedAt: string | null;
  createdAt: string | null;
  comparisonId?: string | null;
  sourceType?: 'pre_match' | 'post_daily' | 'post_weekly' | 'post_monthly' | null;
  sourceRef?: string | null;
}

export interface ReportResearchMetrics {
  matchCount: number;
  signalCount: number;
  signalCoverageRate: number;
  evidenceCoverageRate: number;
  averageModelProbability: number | null;
  averageMarketProbability: number | null;
  averageEdge: number | null;
  averageEv: number | null;
}

export interface ReportResearchBreakdownRow {
  key: string;
  signalCount: number;
  matchCount: number;
  averageModelProbability: number | null;
  averageMarketProbability: number | null;
  averageEdge: number | null;
  averageEv: number | null;
}

export interface ReportResearchBreakdowns {
  models: ReportResearchBreakdownRow[];
  playTypes: ReportResearchBreakdownRow[];
  leagues: ReportResearchBreakdownRow[];
}

export interface ReportPerformanceMetrics {
  sampleCount: number;
  correctCount: number;
  hitRate: number | null;
  brierScore: number | null;
  logLoss: number | null;
  rps: number | null;
  clvSampleCount: number;
  averageClv: number | null;
  averageClosingEdge: number | null;
  averageClosingOdds: number | null;
  pricedSampleCount: number;
  unitStakeProfit: number;
  unitStakeRoi: number | null;
  calibrationError: number | null;
  maximumCalibrationError: number | null;
  maxLosingStreak: number;
  currentStreakType: 'win' | 'loss' | null;
  currentStreakCount: number;
  calibrationBins: Array<{
    lower: number;
    upper: number;
    sampleCount: number;
    averageProbability: number;
    actualRate: number;
  }>;
}

export interface ReportPerformanceBreakdownRow extends ReportPerformanceMetrics {
  key: string;
}

export interface ReportPerformanceBreakdowns {
  models: ReportPerformanceBreakdownRow[];
  playTypes: ReportPerformanceBreakdownRow[];
  leagues: ReportPerformanceBreakdownRow[];
}

export interface ReportEvidenceSummary {
  evidenceCount: number;
  coveredMatchCount: number;
  preMatchCount: number;
  postMatchCount: number;
  newsEvidenceCount: number;
  officialOrVerifiedCount: number;
  missingMatchCount: number;
}

export interface ReportErrorAnalysis {
  errorCount: number;
  byType: Array<{ code: string; label: string; count: number; suggestedAction: string }>;
}

export interface ReportStrategySummary {
  status: 'review_required' | 'observed';
  findings: string[];
  actions: string[];
  safetyNotice: string;
}

export interface ReportResearchSnapshot {
  sourceType: 'post_daily' | 'post_weekly' | 'post_monthly';
  sourceRef: string;
  schemaVersion: number;
  snapshotRevision?: number;
  interpretationRequiresRefresh?: boolean;
  researchMetrics: ReportResearchMetrics | null;
  researchBreakdowns?: ReportResearchBreakdowns | null;
  performanceMetrics?: ReportPerformanceMetrics | null;
  performanceBreakdowns?: ReportPerformanceBreakdowns | null;
  evidenceSummary?: ReportEvidenceSummary | null;
  errorAnalysis?: ReportErrorAnalysis | null;
  strategySummary?: ReportStrategySummary | null;
  upsetSummary?: { count?: number; severe_count?: number; rate?: number } | null;
  dailyReview?: Record<string, number | string | null> | null;
  aggregate?: Record<string, number | string | null> | null;
  dailyReportRefs?: string[];
}

export interface AgentWorkspaceTaskPage {
  offset: number;
  limit: number;
  totalItems: number;
  hasMore: boolean;
}

export interface AgentWorkspaceComparison {
  id: string;
  requestedAgentCodes: string[];
  requestedCount: number;
  succeededCount: number;
  failedCount: number;
  status: 'running' | 'completed';
  createdAt: string | null;
  completedAt: string | null;
  reviewNote: string | null;
  reviewedAt: string | null;
}

export interface AgentWorkspaceReviewEvent {
  id: number;
  action: 'confirmed' | 'revoked';
  reviewNote: string | null;
  createdAt: string | null;
}

// ---- Base request ----

const TIMEOUT_MS = 15_000;
const MODEL_PERFORMANCE_HISTORY_TIMEOUT_MS = 30_000;
const MODEL_INTERPRETATION_TIMEOUT_MS = 45_000;
const inFlightGetRequests = new Map<string, Promise<unknown>>();

function requestTimeoutFor(path: string): number {
  if (path.startsWith('/api/analysis/evaluation/history')) {
    return MODEL_PERFORMANCE_HISTORY_TIMEOUT_MS;
  }
  if (path.startsWith('/api/agent-interpretations/')) {
    return MODEL_INTERPRETATION_TIMEOUT_MS;
  }
  return TIMEOUT_MS;
}

async function readErrorMessage(res: Response): Promise<string> {
  const body = await res.text().catch(() => '');
  if (!body) return `HTTP ${res.status}`;

  try {
    const payload = JSON.parse(body) as { detail?: unknown; message?: unknown };
    const message = payload.detail ?? payload.message;
    if (typeof message === 'string' && message.trim()) return message;
    if (Array.isArray(message)) {
      return message
        .map((item) => (typeof item === 'string' ? item : JSON.stringify(item)))
        .join('；');
    }
  } catch {
    // Non-JSON upstream errors remain readable as plain text.
  }
  return body;
}

async function performRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), requestTimeoutFor(path));

  try {
    const res = await fetch(path, {
      ...init,
      signal: controller.signal,
      headers: {
        'Content-Type': 'application/json',
        ...init?.headers,
      },
    });
    if (!res.ok) {
      throw new ApiError(res.status, await readErrorMessage(res));
    }
    // Keep abort/normalization active until the complete JSON body is received.
    return await res.json();
  } catch (e) {
    if (e instanceof ApiError) throw e;
    if ((e as Error).name === 'AbortError') {
      throw new ApiError(0, '请求超时，请检查后端服务是否正常运行');
    }
    throw new ApiError(0, (e as Error).message || '网络请求失败');
  } finally {
    clearTimeout(timer);
  }
}

function request<T>(path: string, init?: RequestInit): Promise<T> {
  const method = (init?.method ?? 'GET').toUpperCase();
  if (method !== 'GET') return performRequest<T>(path, init);

  const existing = inFlightGetRequests.get(path) as Promise<T> | undefined;
  if (existing) return existing;

  const pending = performRequest<T>(path, init).finally(() => {
    if (inFlightGetRequests.get(path) === pending) {
      inFlightGetRequests.delete(path);
    }
  });
  inFlightGetRequests.set(path, pending);
  return pending;
}

async function uploadRequest<T>(path: string, formData: FormData): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 30_000);

  try {
    const res = await fetch(path, {
      method: 'POST',
      body: formData,
      signal: controller.signal,
    });
    if (!res.ok) {
      throw new ApiError(res.status, await readErrorMessage(res));
    }
    return res.json();
  } catch (e) {
    if (e instanceof ApiError) throw e;
    if ((e as Error).name === 'AbortError') {
      throw new ApiError(0, 'OCR 处理超时，请稍后重试');
    }
    throw new ApiError(0, (e as Error).message || '上传失败');
  } finally {
    clearTimeout(timer);
  }
}

function qs(params: Record<string, string | number | undefined>): string {
  const parts = Object.entries(params)
    .filter(([, v]) => v !== undefined && v !== null && v !== '')
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`);
  return parts.length ? '?' + parts.join('&') : '';
}

// ---- Typed endpoints ----

export interface OfficialOddsSnapshot {
  id: number;
  match_id: number;
  play_type: string;
  option_code: string;
  sp_value: number | null;
  handicap: number | null;
  snapshot_time: string;
  is_open: boolean;
  is_single_allowed: boolean;
}

export const api = {
  // Health
  health: () => request<{ status: string; service?: string }>('/health'),

  agentOperations: {
    summary: () => request<{ summary: AgentSummary }>('/api/agent-summary'),
    scheduler: () => request<{ scheduler: SchedulerStatus }>('/api/agent-scheduler-status'),
    list: () => request<{ agents: AgentDefinition[] }>('/api/agents'),
    tasks: (status?: string) => request<{ tasks: AgentTask[] }>(`/api/agent-tasks${qs({ limit: 100, status })}`),
    jobs: () => request<{ jobs: JobRun[] }>('/api/ai-jobs?limit=100'),
    staleJobs: () => request<{ jobs: StaleJob[] }>('/api/agent-stale-jobs?threshold_minutes=30&limit=100'),
    staleTasks: () => request<{ tasks: StaleTask[] }>('/api/agent-stale-tasks?threshold_minutes=60&limit=100'),
    gates: () => request<{ gates: ReviewGate[] }>('/api/agent-review-gates?limit=100'),
    audit: () => request<{ logs: AuditLog[] }>('/api/agent-audit-logs?limit=100'),
    resolveGate: (gateId: number, payload: { reviewer: string; status: 'approved' | 'rejected'; comment: string }) =>
      request<{ status: 'ok' | 'error'; error?: string }>(`/api/agent-review-gates/${gateId}/resolve`, {
        method: 'POST', body: JSON.stringify(payload),
      }),
  },

  // Runtime registry
  ui: {
    modules: () =>
      request<{ modules: RuntimeModule[]; categories: ModuleCategory[]; total: number }>(
        '/api/v1/modules',
      ),
    panels: (params?: { disabledModules?: string[] }) => {
      const search = new URLSearchParams();
      for (const moduleCode of params?.disabledModules ?? []) {
        search.append('disabledModules', moduleCode);
      }
      const query = search.toString();
      return request<{ panels: SidebarPanel[]; total: number }>(
        `/api/v1/ui/panels${query ? `?${query}` : ''}`,
      );
    },
    setModuleStatus: (moduleCode: string, payload: { disabled: boolean }) =>
      request<{ module: RuntimeModule; disabledModules: string[] }>(
        `/api/v1/modules/${encodeURIComponent(moduleCode)}/status`,
        {
          method: 'PATCH',
          body: JSON.stringify(payload),
        },
      ),
  },

  modelProviders: {
    catalog: () => request<{ providers: ModelProviderPreset[] }>('/api/model-providers/catalog'),
    list: () => request<{ providers: ModelProviderConnection[] }>('/api/model-providers'),
    save: (providerCode: string, payload: ProviderConfigPayload) => request<{ provider: ModelProviderConnection }>(`/api/model-providers/${encodeURIComponent(providerCode)}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
    models: (providerCode: string, q = '', offset = 0) => request<{ models: ProviderModel[]; total: number }>(
      `/api/model-providers/${encodeURIComponent(providerCode)}/models?q=${encodeURIComponent(q)}&offset=${offset}&limit=100`,
    ),
    login: (providerCode: string, payload: ProviderConfigPayload) => request<ProviderLogin>(
      `/api/model-providers/${encodeURIComponent(providerCode)}/login`, { method: 'POST', body: JSON.stringify(payload) },
    ),
    loginStatus: (loginId: string) => request<ProviderLogin>(`/api/model-providers/logins/${encodeURIComponent(loginId)}`),
    loginInput: (loginId: string, promptId: string, value: string) => request<ProviderLogin>(
      `/api/model-providers/logins/${encodeURIComponent(loginId)}/input`, { method: 'POST', body: JSON.stringify({ promptId, value }) },
    ),
    cancelLogin: (loginId: string) => request<ProviderLogin>(`/api/model-providers/logins/${encodeURIComponent(loginId)}`, { method: 'DELETE' }),
    disconnect: (providerCode: string) => request<{ status: string }>(
      `/api/model-providers/${encodeURIComponent(providerCode)}/credential`, { method: 'DELETE' },
    ),
    test: (providerCode: string) => request<{
      providerCode: string;
      status: 'passed' | 'failed';
      message: string;
      testedAt: string;
    }>(`/api/model-providers/${encodeURIComponent(providerCode)}/test`, { method: 'POST' }),
    bindings: () => request<{ bindings: AgentModelBinding[] }>('/api/model-providers/agent-bindings'),
    saveBinding: (agentCode: string, payload: { providerCode: string; enabled: boolean }) =>
      request<{ binding: AgentModelBinding }>(`/api/model-providers/agent-bindings/${encodeURIComponent(agentCode)}`, {
        method: 'PUT', body: JSON.stringify(payload),
      }),
    invokeBinding: (agentCode: string, prompt: string) => request<{
      agentCode: string; providerCode: string; model: string; content: string;
    }>(`/api/model-providers/agent-bindings/${encodeURIComponent(agentCode)}/invoke`, {
      method: 'POST', body: JSON.stringify({ prompt }),
    }),
    invocations: (limit = 30) => request<{ invocations: ModelInvocationAudit[]; total: number }>(
      `/api/model-providers/invocations?limit=${limit}`,
    ),
  },

  reportAutomation: {
    get: () => request<{ automation: ReportAutomationState }>('/api/report-automation'),
    save: (enabled: boolean) => request<{ automation: ReportAutomationState }>('/api/report-automation', {
      method: 'PUT', body: JSON.stringify({ enabled }),
    }),
    archive: (sourceType: 'post_daily' | 'post_weekly' | 'post_monthly', sourceRef: string) =>
      request<{ task: AgentWorkspaceTask | null }>(
        `/api/report-automation/archive/${sourceType}/${encodeURIComponent(sourceRef)}`,
      ),
    snapshot: (sourceType: 'post_daily' | 'post_weekly' | 'post_monthly', sourceRef: string) =>
      request<{ report: ReportResearchSnapshot | null }>(
        `/api/report-automation/snapshot/${sourceType}/${encodeURIComponent(sourceRef)}`,
      ),
  },

  newsIntelligence: {
    overview: () => request<{ overview: import('../features/news-intelligence/types').NewsIntelligenceOverview }>(
      '/api/news-intelligence/overview',
    ),
    articles: (params?: { matchId?: number; sourceLevel?: string; limit?: number; offset?: number }) =>
      request<{
        items: import('../features/news-intelligence/types').NewsArticleItem[];
        total: number;
        limit: number;
        offset: number;
      }>(`/api/news-intelligence/articles${qs({
        matchId: params?.matchId,
        sourceLevel: params?.sourceLevel,
        limit: params?.limit ?? 20,
        offset: params?.offset ?? 0,
      })}`),
    events: (params?: { matchId?: number; verificationStatus?: string; limit?: number; offset?: number }) =>
      request<{
        items: import('../features/news-intelligence/types').NewsEventItem[];
        total: number;
        limit: number;
        offset: number;
      }>(
        `/api/news-intelligence/events${qs({
          matchId: params?.matchId,
          verificationStatus: params?.verificationStatus,
          limit: params?.limit ?? 20,
          offset: params?.offset ?? 0,
        })}`,
      ),
    verifyEvent: (
      eventId: number,
      status: 'pending' | 'verified' | 'rejected',
      reviewNote?: string,
    ) => request<{
      event: { id: number; verificationStatus: string; reviewNote: string | null };
    }>(`/api/news-intelligence/events/${eventId}/verification`, {
      method: 'PATCH',
      body: JSON.stringify({ status, reviewNote }),
    }),
    sources: () => request<{
      sources: import('../features/news-intelligence/types').NewsSourceItem[];
      total: number;
    }>('/api/news-intelligence/sources'),
    setSourceEnabled: (sourceId: number, enabled: boolean) => request<{
      source: import('../features/news-intelligence/types').NewsSourceItem;
    }>(`/api/news-intelligence/sources/${sourceId}`, {
      method: 'PATCH',
      body: JSON.stringify({ enabled }),
    }),
    features: (params?: { matchId?: number; limit?: number; offset?: number }) => request<{
      items: import('../features/news-intelligence/types').NewsFeatureSnapshotItem[];
      total: number;
      limit: number;
      offset: number;
    }>(`/api/news-intelligence/features${qs({
      matchId: params?.matchId,
      limit: params?.limit ?? 20,
      offset: params?.offset ?? 0,
    })}`),
    experiments: () => request<{
      experiment: import('../features/news-intelligence/types').NewsShadowExperiment;
    }>(
      '/api/news-intelligence/experiments',
    ),
    release: () => request<{
      release: import('../features/news-intelligence/types').NewsReleaseState;
    }>('/api/news-intelligence/release'),
    promote: (approvalNote: string) => request<{
      release: import('../features/news-intelligence/types').NewsReleaseState;
    }>('/api/news-intelligence/release/promote', {
      method: 'POST',
      body: JSON.stringify({ approvalNote }),
    }),
    rollback: (rollbackNote: string) => request<{
      release: import('../features/news-intelligence/types').NewsReleaseState;
    }>('/api/news-intelligence/release/rollback', {
      method: 'POST',
      body: JSON.stringify({ rollbackNote }),
    }),
  },

  agentWorkspace: {
    list: ({ limit = 20, offset = 0, reviewStatus = 'all', query = '' }: {
      limit?: number; offset?: number; reviewStatus?: 'all' | 'pending' | 'reviewed'; query?: string;
    } = {}) => request<{ tasks: AgentWorkspaceTask[]; total: number; pagination: AgentWorkspaceTaskPage }>(
      `/api/agent-workspace/tasks?limit=${limit}&offset=${offset}&reviewStatus=${reviewStatus}&q=${encodeURIComponent(query)}`,
    ),
    create: (payload: { agentCode: string; title: string; prompt: string }) =>
      request<{ task: AgentWorkspaceTask }>('/api/agent-workspace/tasks', {
        method: 'POST', body: JSON.stringify(payload),
      }),
    compare: (payload: { agentCode: string; title: string; prompt: string; targetAgentCodes: string[] }) =>
      request<{ comparisonId: string; comparison: AgentWorkspaceComparison; tasks: AgentWorkspaceTask[]; failures: { agentCode: string; message: string }[] }>(
        '/api/agent-workspace/tasks/comparisons', { method: 'POST', body: JSON.stringify(payload) },
      ),
    comparison: (comparisonId: string) => request<{ comparisonId: string; comparison: AgentWorkspaceComparison | null; tasks: AgentWorkspaceTask[] }>(
      `/api/agent-workspace/tasks/comparisons/${encodeURIComponent(comparisonId)}`,
    ),
    setComparisonReview: (comparisonId: string, reviewNote: string) => request<{ comparison: AgentWorkspaceComparison }>(
      `/api/agent-workspace/tasks/comparisons/${encodeURIComponent(comparisonId)}`, { method: 'PATCH', body: JSON.stringify({ reviewNote }) },
    ),
    setReviewed: (taskId: number, reviewed: boolean, reviewNote?: string) =>
      request<{ task: AgentWorkspaceTask }>(`/api/agent-workspace/tasks/${taskId}`, {
        method: 'PATCH', body: JSON.stringify({ reviewed, reviewNote }),
      }),
    reviewHistory: (taskId: number) => request<{ events: AgentWorkspaceReviewEvent[] }>(
      `/api/agent-workspace/tasks/${taskId}/reviews`,
    ),
    remove: (taskId: number) => request<void>(`/api/agent-workspace/tasks/${taskId}`, { method: 'DELETE' }),
  },

  agentInterpretations: {
    preMatch: (matchId: number, focusQuestion = '') => request<{ task: AgentWorkspaceTask; agentCode: string; providerCode: string; model: string }>(
      `/api/agent-interpretations/pre-match/${matchId}`, { method: 'POST', body: JSON.stringify({ focusQuestion }) },
    ),
  },

  // Teams
  teams: (params?: { count_only?: boolean }) => request<{ teams: Team[]; total: number }>(`/api/teams${qs({ count_only: params?.count_only === undefined ? undefined : String(params.count_only) })}`),

  // Cold-result research
  upsets: {
    summary: (params?: { start_date?: string; end_date?: string }) =>
      request<import('../features/upsets/types').UpsetSummary>(
        `/api/upsets/summary${qs({ start_date: params?.start_date, end_date: params?.end_date })}`,
      ),
    list: (params?: import('../features/upsets/types').UpsetFilters & { limit?: number; offset?: number }) =>
      request<{ items: import('../features/upsets/types').UpsetListItem[]; total: number; limit: number; offset: number }>(
        `/api/upsets${qs({
          start_date: params?.start_date,
          end_date: params?.end_date,
          league_name: params?.league_name,
          level: params?.level,
          play_type: params?.play_type,
          user_involved: params?.user_involved === undefined ? undefined : String(params.user_involved),
          agent_involved: params?.agent_involved === undefined ? undefined : String(params.agent_involved),
          review_status: params?.review_status,
          limit: params?.limit ?? 50,
          offset: params?.offset ?? 0,
        })}`,
      ),
    leagues: (params?: { start_date?: string; end_date?: string }) =>
      request<{ items: import('../features/upsets/types').UpsetLeagueOption[] }>(
        `/api/upsets/leagues${qs({ start_date: params?.start_date, end_date: params?.end_date })}`,
      ),
    detail: (eventId: number) =>
      request<import('../features/upsets/types').UpsetDetail>(`/api/upsets/${eventId}`),
    reports: (limit = 12) =>
      request<{ items: import('../features/upsets/types').UpsetReport[] }>(
        `/api/upsets/reports?limit=${limit}`,
      ),
  },

  // Matches
  matches: {
    today: () =>
      request<{ matches: import('./types').TodayMatch[]; total: number }>('/api/matches/today'),
    active: (params?: import('./types').MatchCatalogQuery) =>
      request<import('./types').MatchCatalogPage>(
        `/api/matches/active${qs({ ...params, upcoming_only: params?.upcoming_only === undefined ? undefined : String(params.upcoming_only), limit: params?.limit ?? 500 })}`,
      ),
    detail: (matchId: number) =>
      request<import('./types').MatchDetail>(`/api/matches/${matchId}/detail`),
    detailSection: <Section extends keyof MatchDetailSections>(matchId: number, section: Section) =>
      request<MatchDetailSections[Section]>(`/api/matches/${matchId}/detail${qs({ section })}`),
    historyReference: (matchId: number, params: { domain: import('./types').HistoryDomain; batch_id?: number; limit?: number; offset?: number }) =>
      request<import('./types').HistoryReference>(`/api/matches/${matchId}/history-reference${qs(params)}`),
  },

  // Shared, read-only supplementary league data. Browsing never collects data.
  leagues: {
    catalog: (dataset?: import('../features/league-center/types').LeagueDataset) => request<import('../features/league-center/types').LeagueCatalog>(`/api/league-data/catalog${qs({ dataset: dataset === 'verified' ? dataset : undefined })}`),
    season: (id: number, dataset?: import('../features/league-center/types').LeagueDataset) => request<import('../features/league-center/types').LeagueSeasonData>(`/api/league-data/seasons/${id}${qs({ dataset: dataset === 'verified' ? dataset : undefined })}`),
    fixtures: (query: import('../features/league-center/types').LeagueFixtureQuery) =>
      request<import('../features/league-center/types').LeagueFixturePage>(`/api/league-data/seasons/${query.competitionSeasonId}/fixtures${qs({
        dataset: query.dataset === 'verified' ? query.dataset : undefined,
        round_id: query.roundId ?? undefined, status: query.status, team_id: query.teamId ?? undefined,
        limit: query.limit, offset: query.offset, batch_id: query.batchId,
      })}`),
  },

  // Events (tournament center)
  events: {
    catalog: (params?: { source?: 'official'; league_name?: string; start_date?: string; end_date?: string; limit?: number; offset?: number }) =>
      request<{ source: string; matches: import('./types').EventCatalogMatch[]; total: number }>(
        `/api/events/catalog${qs({ source: params?.source ?? 'official', league_name: params?.league_name, start_date: params?.start_date, end_date: params?.end_date, limit: params?.limit ?? 50, offset: params?.offset ?? 0 })}`,
      ),
    list: () =>
      request<{ events: import('./types').EventSummary[]; total: number }>('/api/events'),
    matches: (leagueName: string) =>
      request<{ league_name: string; matches: import('./types').EventMatch[]; total: number }>(
        `/api/events/${encodeURIComponent(leagueName)}`,
      ),
    allMatches: () =>
      request<{ matches: import('./types').EventMatch[]; total: number }>('/api/events/all/matches'),
  },

  // Official Sporttery source tracking. Third-party sources are not returned here.
  official: {
    oddsSnapshots: (matchId: number) =>
      request<{ snapshots: OfficialOddsSnapshot[]; total: number }>(
        `/api/official/matches/${matchId}/odds-snapshots?limit=200`,
      ),
    oddsIndex: () =>
      request<import('./types').OfficialOddsIndex>('/api/official/odds-index'),
    oddsHistoryMatches: (params?: { search?: string; limit?: number }) =>
      request<{ matches: import('./types').OfficialOddsHistoryMatch[]; total: number }>(
        `/api/official/odds-history/matches${qs({ search: params?.search, limit: params?.limit ?? 200 })}`,
      ),
    collectionStatus: (params?: { business_date?: string; status?: string; limit?: number }) =>
      request<{ items: import('./types').OfficialCollectionStatus[]; total: number }>(
        `/api/official/collection-status${qs({
          business_date: params?.business_date,
          status: params?.status,
          limit: params?.limit ?? 100,
        })}`,
      ),
  },

  // Feature snapshots
  features: (params?: { match_id?: number; limit?: number }) =>
    request<{
      snapshots: FeatureSnapshot[];
      observed_batches: ObservedFeatureBatchSummary[];
      total: number;
    }>(
      `/api/features/snapshots${qs({ match_id: params?.match_id, limit: params?.limit ?? 50 })}`,
    ),

  // Predictions
  predictions: (params?: { match_id?: number; limit?: number; include_summary?: boolean; summary_only?: boolean }) =>
    request<{ predictions: Prediction[]; total: number | null; summary: import('./types').PredictionSummary | null; summary_meta: import('./types').PredictionSummaryMeta | null }>(
      `/api/predictions${qs({ match_id: params?.match_id, limit: params?.summary_only ? undefined : (params?.limit ?? 50), include_summary: params?.include_summary === undefined ? undefined : String(params.include_summary), summary_only: params?.summary_only === undefined ? undefined : String(params.summary_only) })}`,
    ),
  predictionGroupFeatureContext: (groupId: string) =>
    request<import('./types').PredictionGroupFeatureContext>(
      `/api/models/prediction-groups/${encodeURIComponent(groupId)}/feature-context`,
    ),

  researchPredictions: (filters?: { prediction_id?: number; model_version_id?: number; predict_time?: string }) =>
    request<{ predictions: Prediction[] }>(`/api/models/research-predictions${qs(filters ?? {})}`),

  modelOverview: () =>
    request<import('./types').PredictionModelOverview>('/api/models/overview'),

  calibrationProfiles: () =>
    request<import('./types').CalibrationProfilesResponse>('/api/models/calibration-profiles'),

  // Live recommendations
  liveRecommendations: (params?: { limit?: number; min_ev?: number; min_confidence?: number }) =>
    request<{ status: string; recommendations: import('./types').LiveRecommendation[]; total: number; sales_window?: import('./types').SportterySalesWindow }>(
      `/api/recommendations/live${qs({ limit: params?.limit, min_ev: params?.min_ev, min_confidence: params?.min_confidence })}`,
    ),
  recommendationCandidates: () =>
    request<import('./types').RecommendationCandidatesResponse>(
      '/api/recommendations/candidates',
    ),

  // Recommendation tickets
  recommendationTicket: (ticketId: number) =>
    request<SimulationTicket>(`/api/recommendations/tickets/${ticketId}`),
  tickets: (params?: { status?: string; limit?: number; offset?: number }) =>
    request<{ tickets: SimulationTicket[]; total: number }>(
      `/api/tickets${qs({ status: params?.status, limit: params?.limit ?? 50, offset: params?.offset })}`,
    ),

  // Settlements
  settlements: {
    list: (params?: { date?: string; source?: string; limit?: number }) =>
      request<{ settlements: Settlement[]; total: number }>(
        `/api/settlements${qs({ date: params?.date, source: params?.source, limit: params?.limit ?? 50 })}`,
      ),

    summary: (date: string) =>
      request<SettlementSummary>(`/api/settlements/summary?date=${encodeURIComponent(date)}`),
  },

  // Reviews
  reviews: {
    daily: (limit?: number) =>
      request<{ reviews: DailyReview[]; total: number }>(
        `/api/reviews/daily${qs({ limit })}`,
      ),

    dailyByDate: (date: string) =>
      request<DailyReview>(`/api/reviews/daily/${encodeURIComponent(date)}`),

    playTypeWinRate: (days?: number) =>
      request<{ status: string; data: PlayTypeWinRate[] }>(
        `/api/reviews/play-type-winrate${qs({ days })}`,
      ),

    weekly: (limit?: number) =>
      request<{ reviews: WeeklyReview[]; total: number }>(
        `/api/reviews/weekly${qs({ limit })}`,
      ),

    monthly: (limit?: number) =>
      request<{ reviews: MonthlyReview[]; total: number }>(
        `/api/reviews/monthly${qs({ limit })}`,
      ),
  },

  executions: {
    overview: () => request<unknown>('/api/agent-execution-overview?limit=100'),
    detail: (id: number) => request<unknown>(`/api/ai-jobs/${id}`),
  },

  // Ops health (Stage 8)
  ops: {
    health: () => request<Record<string, unknown>>('/api/ops/health'),
    pipeline: () => request<Record<string, unknown>>('/api/ops/pipeline'),
    metrics: (days?: number) =>
      request<Record<string, unknown>>(`/api/ops/metrics${qs({ days })}`),
    evidenceChain: (days?: number) =>
      request<Record<string, unknown>>(`/api/ops/evidence-chain${qs({ days })}`),
    contamination: (days?: number) =>
      request<Record<string, unknown>>(`/api/ops/contamination-audit${qs({ days })}`),
    backups: (days?: number) =>
      request<Record<string, unknown>>(`/api/ops/backups${qs({ days })}`),
  },

  // Error analysis
  errorAnalysis: {
    list: (params?: { match_id?: number; error_type?: string; limit?: number }) =>
      request<{ errors: ErrorAnalysis[]; total: number }>(
        `/api/error-analysis${qs({ match_id: params?.match_id, error_type: params?.error_type, limit: params?.limit ?? 50 })}`,
      ),

    summary: (days?: number) =>
      request<ErrorSummary>(`/api/error-analysis/summary${qs({ days })}`),
  },

  // Backtest (Stage 11)
  backtests: {
    list: (params?: { limit?: number; offset?: number }) =>
      request<{ runs: BacktestRun[]; total: number }>(
        `/api/backtests${qs({ limit: params?.limit ?? 20, offset: params?.offset ?? 0 })}`,
      ),

    get: (id: number) =>
      request<{ run: BacktestRun; windows: BacktestWindow[]; results: BacktestResult[] }>(
        `/api/backtests/${id}`,
      ),

    equityCurve: (runId: number, modelName?: string) =>
      request<{ run_id: number; model_name: string | null; curves: Record<string, unknown> }>(
        `/api/backtests/${runId}/equity-curve${qs({ model_name: modelName })}`,
      ),

    create: (body: Record<string, unknown>) =>
      request<{ status: string; run_id?: number; total_bets?: number; aggregate?: Record<string, unknown> }>(
        '/api/backtests',
        { method: 'POST', body: JSON.stringify(body) },
      ),
  },

  // Analysis (Batch 5)
  analysis: {
    evaluationSummary: () =>
      request<import('./types').EvaluationSummary>('/api/analysis/evaluation/summary'),

    performanceHistory: (params?: { window?: number; days?: number }) =>
      request<import('./types').ModelPerformanceHistory>(
        `/api/analysis/evaluation/history${qs({ window: params?.window, days: params?.days })}`,
      ),

    calibration: (params?: { model_name?: string; n_bins?: number }) =>
      request<import('./types').CalibrationData>(
        `/api/analysis/evaluation/calibration${qs({ model_name: params?.model_name, n_bins: params?.n_bins })}`,
      ),

    conditionPerformance: (dimension: 'league' | 'odds_range' | 'confidence' = 'league') =>
      request<import('./types').ConditionPerformanceData>(
        `/api/analysis/evaluation/by-condition${qs({ dimension })}`,
      ),

    modelCompare: () =>
      request<import('./types').ModelCompareData>('/api/analysis/models/compare'),

    featureImportance: (params?: { method?: 'permutation' | 'gain' | 'both'; top_n?: number }) =>
      request<import('./types').FeatureImportanceData>(
        `/api/analysis/features/importance${qs({ method: params?.method, top_n: params?.top_n })}`,
      ),

    shapExplanation: (matchId: number, topN?: number) =>
      request<import('./types').ShapExplanation>(
        `/api/analysis/explain/${matchId}${qs({ top_n: topN })}`,
      ),

    recommendations: (params?: { min_samples?: number; top_n?: number }) =>
      request<{ status: string; recommendations: import('./types').ModelPlayTypeRecommendation[] }>(
        `/api/analysis/recommendations${qs({ min_samples: params?.min_samples, top_n: params?.top_n })}`,
      ),
  },

  // Betting terminal
  bettingTerminal: {
    matches: (params?: { date?: string; league_name?: string; limit?: number }) =>
      request<{ matches: import('./types').BettingMatch[]; total: number; sales_window?: import('./types').SportterySalesWindow }>(
        `/api/simulator/matches${qs({ date: params?.date, league_name: params?.league_name, limit: params?.limit ?? 50 })}`,
      ),

    calculate: (body: { items: import('./types').CalculateItem[]; pass_type: string; multiple: number }) =>
      request<import('./types').CalculationResult>('/api/simulator/calculate', {
        method: 'POST',
        body: JSON.stringify(body),
      }),
  },

  // Legacy endpoints kept for historical ticket detail and existing data screens.
  simulator: {
    tickets: {
      list: (params?: { status?: string; limit?: number; offset?: number }) =>
        request<{ tickets: import('./types').SimulatorTicket[]; total: number }>(
          `/api/simulator/tickets${qs({ status: params?.status, limit: params?.limit ?? 20, offset: params?.offset ?? 0 })}`,
        ),

      get: (id: number) =>
        request<{ ticket: import('./types').SimulatorTicketDetail }>(`/api/simulator/tickets/${id}`),

      create: (body: { play_type: string; pass_type: string; multiple: number; items: import('./types').CalculateItem[]; notes?: string }) =>
        request<{ status: string; ticket: import('./types').SimulatorTicketDetail }>(
          '/api/simulator/tickets',
          { method: 'POST', body: JSON.stringify(body) },
        ),

      delete: (id: number) =>
        request<{ status: string; refunded?: number }>(`/api/simulator/tickets/${id}`, {
          method: 'DELETE',
        }),
    },

    bankroll: {
      summary: () =>
        request<import('./types').BankrollSummary>('/api/simulator/bankroll'),

      transactions: (limit?: number) =>
        request<{ transactions: import('./types').BankrollTransaction[]; total: number }>(
          `/api/simulator/bankroll/transactions${qs({ limit })}`,
        ),

      reset: () =>
        request<{ status: string; balance: number }>('/api/simulator/bankroll/reset', {
          method: 'POST',
          body: JSON.stringify({ confirm: true }),
        }),
    },
  },

  // Unified betting center
  betting: {
    timeMachineDates: () => request<{ dates: Array<{ businessDate: string; matchCount: number }> }>('/api/betting/time-machine/dates'),
    timeMachineMatches: (businessDate: string) => request<{ businessDate: string; matches: import('./types').BettingMatch[]; total: number }>(
      `/api/betting/time-machine/matches${qs({ business_date: businessDate })}`,
    ),
    createTimeMachineTicket: (body: {
      business_date: string;
      pass_type: string;
      multiple: number;
      selections: Array<{ match_id: number; play_type: string; option_code: string }>;
      ticket_no?: string;
      notes?: string;
    }) => request<{
      status: string; ticketUid: string; legacyId: number; source: 'time_machine';
      purchaseDate: string; stake: number; maxPrize: number; betCount: number; settlement: string;
    }>('/api/betting/time-machine/tickets', { method: 'POST', body: JSON.stringify(body) }),
    tickets: (params?: { owner?: 'me' | 'agent'; date?: string; status?: string; limit?: number; cursor?: string }) =>
      request<{
        tickets: import('./types').BettingTicket[];
        total: number;
        summary: import('./types').BettingTicketSummary;
        byOwner: Partial<Record<'me' | 'agent', import('./types').BettingTicketSummary>>;
        nextCursor: string | null;
      }>(
        `/api/v1/betting/tickets${qs({ owner: params?.owner, date: params?.date, status: params?.status, limit: params?.limit ?? 100, cursor: params?.cursor })}`,
      ),
    results: (params?: { limit?: number }) =>
      request<import('./types').BettingResults>(
        `/api/v1/betting/results${qs({ limit: params?.limit ?? 300 })}`,
      ),
    deleteTicket: (ticketId: number) =>
      request<{ status: 'ok' | 'error' }>(`/api/v1/real-tickets/${ticketId}`, {
        method: 'DELETE',
      }),
    createTicket: (body: {
      source: 'simulator' | 'real-user' | 'real-agent';
      play_type: string;
      pass_type: string;
      multiple: number;
      items: import('./types').CalculateItem[];
      notes?: string;
      ticket_no?: string;
      store_code?: string;
      ticket_image_url?: string;
      ocr_status?: string;
    }) =>
      request<{
        status: string;
        ticketUid: string;
        legacyId: number;
        owner: 'me' | 'agent';
        kind: 'real' | 'simulation';
        source: string;
        stake: number;
        maxPrize: number;
        betCount: number;
        route: string;
      }>('/api/v1/betting/tickets', {
        method: 'POST',
        body: JSON.stringify(body),
      }),
    ocrUpload: (file: File) => {
      const formData = new FormData();
      formData.append('file', file);
      return uploadRequest<import('./types').TicketOcrResult>('/api/tickets/ocr', formData);
    },
  },

  // Pool lottery (Phase 10)
  pool: {
    catalog: (params: import('./types').PoolCatalogFilters = {}) =>
      request<import('./types').PoolCatalogPage>(`/api/pool/catalog${qs({ ...params })}`),
    catalogIssue: (id: number) => request<import('./types').PoolCatalogDetail>(`/api/pool/catalog/${id}`),
    analyze: (params?: import('./types').PoolParameters) =>
      request<import('./types').PoolAnalysis>(`/api/pool/analyze${qs({
        budget: params?.budget, strategy: params?.strategy, issue_id: params?.issue_id,
        pinned_orders: params?.pinned_orders?.join(','), excluded_orders: params?.excluded_orders?.join(','),
      })}`),
    issues: () => request<{ issues: import('./types').PoolIssue[] }>('/api/pool/issues'),
    save: (params: import('./types').PoolParameters & { input_hash: string; issue_id: string }) =>
      request<{ id: number; snapshot_hash: string }>('/api/pool/plans', { method: 'POST', body: JSON.stringify(params) }),
    plans: () => request<{ plans: import('./types').SavedPoolPlan[] }>('/api/pool/plans'),
    plan: (id: number) => request<{ id: number; stale: boolean; snapshot: import('./types').PoolAnalysis }>(`/api/pool/plans/${id}`),
    sample: () => request<Record<string, unknown>>('/api/pool/sample'),
  },

  // Competition (Agent vs User)
  competition: {
    currentRound: () =>
      request<import('./types').CompetitionRound>('/api/competition/rounds/current'),

    rounds: (params?: { limit?: number; status?: string }) =>
      request<{ rounds: import('./types').CompetitionRound[]; total: number }>(
        `/api/competition/rounds${qs({ limit: params?.limit, status: params?.status })}`,
      ),

    round: (id: number) =>
      request<import('./types').CompetitionRound>(`/api/competition/rounds/${id}`),

    trend: (roundId?: number) =>
      request<{ round_id: number; trend: import('./types').CompetitionTrendPoint[] }>(
        `/api/competition/trend${qs({ round_id: roundId })}`,
      ),

    summary: () =>
      request<import('./types').CompetitionSummary>('/api/competition/summary'),

    decisions: (limit = 14) =>
      request<{ decisions: import('./types').AgentDailyDecision[]; total: number }>(
        `/api/competition/decisions${qs({ limit, include_pending: 'true' })}`,
      ),

    currentTickets: () =>
      request<{
        round_id: number;
        round_label: string;
        tickets: import('./types').CompetitionTicket[];
        total: number;
        total_stake: number;
      }>('/api/competition/rounds/current/tickets'),
  },

  // Dashboard (data visualization)
  dashboard: {
    predictionCount: () =>
      request<{
        total: number | null;
        status: 'ok' | 'stale' | 'pending' | 'unavailable' | 'refresh_failed';
        data_as_of: string | null;
        last_success_at: string | null;
      }>('/api/dashboard/prediction-count'),

    today: () =>
      request<import('./types').DashboardResponse<never>>('/api/dashboard/today'),

    roiDaily: (params?: { days?: number }) =>
      request<import('./types').DashboardResponse<import('./types').DashboardRoiDailyItem>>(
        `/api/dashboard/roi/daily${qs({ days: params?.days })}`,
      ),

    roiPeriod: (params?: { limit?: number }) =>
      request<import('./types').DashboardResponse<import('./types').DashboardRoiPeriodItem>>(
        `/api/dashboard/roi/period${qs({ limit: params?.limit })}`,
      ),

    recommendations: (params?: { match_id?: number; limit?: number; min_ev?: number }) =>
      request<import('./types').DashboardResponse<import('./types').DashboardRecommendationItem>>(
        `/api/dashboard/recommendations${qs({ match_id: params?.match_id, limit: params?.limit, min_ev: params?.min_ev })}`,
      ),

    oddsMovement: (params: { match_id: number; play_type?: string; option_code?: string }) =>
      request<import('./types').DashboardResponse<import('./types').DashboardOddsPoint>>(
        `/api/dashboard/odds/movement${qs({ match_id: params.match_id, play_type: params?.play_type, option_code: params?.option_code })}`,
      ),

    oddsMovements: (params: { scope: 'current' | 'history'; business_date?: string; play_type: string; resolution: 'raw' | 'hour'; limit?: number }) =>
      request<import('./types').OddsMovementsResponse>(
        `/api/dashboard/odds/movements${qs({ scope: params.scope, business_date: params.business_date, play_type: params.play_type, resolution: params.resolution, limit: params.limit ?? 200, include_reference: params.play_type === 'spf' ? 1 : undefined })}`,
      ),

    modelPerformance: (params?: { model_name?: string }) =>
      request<import('./types').DashboardResponse<import('./types').DashboardModelPerfItem>>(
        `/api/dashboard/model-performance${qs({ model_name: params?.model_name })}`,
      ),

    backtestEquity: (params: { run_id: number; model_name?: string }) =>
      request<import('./types').DashboardResponse<import('./types').DashboardBacktestEquityItem>>(
        `/api/dashboard/backtest/equity${qs({ run_id: params.run_id, model_name: params?.model_name })}`,
      ),

    ticketReview: (params?: { days?: number }) =>
      request<import('./types').DashboardResponse<import('./types').DashboardTicketReviewItem>>(
        `/api/dashboard/ticket-review${qs({ days: params?.days })}`,
      ),

    panels: () =>
      request<import('./types').DashboardResponse<import('./types').DashboardPanelConfig>>(
        '/api/dashboard/panels',
      ),
  },
};
