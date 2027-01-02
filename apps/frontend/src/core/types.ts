/** Shared TypeScript types for FQP frontend. */

// ---- API error ----

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
    this.name = 'ApiError';
  }
}

// ---- Stage 3: Teams ----

export interface Team {
  id: number;
  team_code: string;
  team_name_cn: string;
  team_name_en: string;
  country: string;
  short_name: string;
  alias_count: number;
  profile_count: number;
}

// ---- Stage 3: Feature Snapshots ----

export interface FeatureSnapshot {
  dimension_status?: TodayMatch['dimension_status'];
  id: number;
  match_id: number;
  snapshot_time: string;
  feature_version: string;
  home_team_id: number;
  away_team_id: number;
  data_completeness_score: number | null;
  uncertainty_score: number | null;
  home_rest_days: number;
  away_rest_days: number;
  rest_days_diff: number;
  home_team_name: string;
  away_team_name: string;
  league_name: string;
  official_match_code: string | null;
  kickoff_time: string | null;
  match_num_str: string | null;
}

export interface ObservedFeatureBatchSummary {
  id: number;
  match_id: number;
  cutoff_id: string;
  cutoff_as_of: string;
  builder_version: string;
  feature_schema_version: string;
  status: 'running' | 'partial' | 'complete';
  required_fields_count: number;
  feature_fields_count: number;
  value_fields_count: number;
  unknown_fields_count: number;
}

// ---- Matches & Events ----

export interface TodayMatch {
  ft_home?: number | null;
  ft_away?: number | null;
  match_id: number;
  league_name: string;
  home_team_name: string;
  away_team_name: string;
  kickoff_time: string;
  match_status: string;
  match_num_str: string;
  snapshot_time?: string | null;
  dimension_status?: Record<string, 'available' | 'partial' | 'missing'> | null;
  completeness: number | null;
  odds_count: number;
  business_date?: string;
  sale_status?: string;
  result_status?: string;
  status_note?: string | null;
}

export interface MatchCatalogQuery {
  revision?: string;
  limit?: number;
  offset?: number;
  scope?: 'current' | 'history' | 'day';
  date_from?: string;
  date_to?: string;
  q?: string;
  league?: string;
  status?: string;
  sort?: 'asc' | 'desc';
  selected_id?: number;
  upcoming_only?: boolean;
}

export interface MatchCatalogPage {
  revision?: string;
  matches: TodayMatch[];
  total: number;
  offset: number;
  limit: number;
  scope: 'current' | 'history' | 'day';
  leagues: string[];
  statuses: string[];
  selected_in_scope: boolean;
  selected_in_filter: boolean;
  started_total: number;
  as_of: string;
  current_since: string;
}

export interface EventSummary {
  league_name: string;
  match_count: number;
  first_match: string;
  last_match: string;
}

export interface EventMatch {
  match_id: number;
  home_team_name: string;
  away_team_name: string;
  kickoff_time: string;
  match_status: string;
  match_num_str: string;
  league_name?: string;
  ft_home_goals?: number | null;
  ft_away_goals?: number | null;
}

export interface EventCatalogMatch {
  source: 'official';
  source_row_id: number;
  source_match_code: string;
  competition_season_id: number | null;
  home_team_id: number | null;
  away_team_id: number | null;
  league_name: string;
  home_team_name: string;
  away_team_name: string;
  kickoff_time: string;
  match_status: string;
  ft_home_goals: number | null;
  ft_away_goals: number | null;
  sale_status?: string;
  result_status?: string;
  status_note?: string | null;
}

// ---- Official collection history ----

export interface OfficialCollectionStatus {
  id: number;
  business_date: string;
  crawl_type: string;
  source_name: string;
  status: 'ok' | 'partial' | 'blocked' | 'error' | string;
  source_url: string | null;
  source_artifact_path: string | null;
  source_artifact_hash: string | null;
  records_found: number;
  records_inserted: number;
  records_updated: number;
  error_message: string | null;
  updated_at: string;
}

export interface OfficialOddsHistoryMatch {
  id: number;
  official_match_code: string;
  league_name: string;
  home_team_name: string;
  away_team_name: string;
  kickoff_time: string;
  play_types: string[];
}

export interface OfficialOddsIndex {
  current: { count: number };
  history: { business_date: string; match_count: number }[];
  sales_window?: SportterySalesWindow;
}

export interface OddsMovementPoint {
  snapshot_id: number;
  snapshot_time: string;
  play_type: string;
  option_code: string;
  option_name: string;
  sp_value: number;
  handicap: number | null;
  implied_probability: number | null;
  prev_sp_value: number | null;
}

export interface OddsCaptureStatus {
  status: 'running' | 'complete' | 'partial' | 'not_offered' | 'failed';
  capture_kind: 'opening' | 'periodic' | 'retry' | 'final';
  failure_reason: string | null;
}

export interface OddsMarketReference {
  opening: [number | null, number | null, number | null];
  latest: [number | null, number | null, number | null];
}

export interface OfficialMatchOddsOverview {
  status: 'ok' | 'not_found';
  match_id: number;
  capture_status?: OddsCaptureStatus | null;
  plays?: Record<'spf' | 'rqspf' | 'bf' | 'zjq' | 'bqc', OddsMovementPoint[]>;
  reference_1x2?: Record<string, OddsMarketReference>;
  reference_unavailable?: boolean;
}

export interface OddsMovementMatch {
  id: number;
  official_match_code: string;
  business_date: string;
  league_name: string;
  home_team_name: string;
  away_team_name: string;
  kickoff_time: string;
  capture_status: OddsCaptureStatus | null;
  series: OddsMovementPoint[];
  anomalies: DashboardOddsAnomaly[];
  reference_1x2?: Record<string, OddsMarketReference>;
}

export interface OddsMovementsResponse {
  scope: 'current' | 'history';
  business_date: string | null;
  play_type: string;
  resolution: 'raw' | 'hour';
  matches: OddsMovementMatch[];
  total: number;
  sales_window?: SportterySalesWindow;
  reference_unavailable?: boolean;
}

// ---- Match Detail (Events Center drawer) ----

export interface MatchDetailTeam {
  id: number | null;
  name_cn: string;
  name_en: string | null;
  short_name: string | null;
  country: string | null;
  logo_url: string;
  identity_status?: 'resolved' | 'unresolved' | 'ambiguous';
}

export interface MatchDetailScores {
  ht_home: number | null;
  ht_away: number | null;
  ft_home: number | null;
  ft_away: number | null;
  spf_result: string | null;
  result_status: string | null;
}

export interface MatchDetailPrediction {
  source_category?: PredictionResearchEvidence['source_category'];
  model_name: string;
  play_type: string;
  option_code: string;
  model_probability: number | null;
  market_probability: number | null;
  fair_odds: number | null;
  ev: number | null;
  confidence: number | null;
  predict_time: string;
}

export interface MatchDetailLineupPlayer {
  player_id: number;
  is_starting: boolean;
  is_substitute: boolean;
  position: string | null;
  tactical_role: string | null;
  name_cn: string | null;
  name_en: string | null;
  primary_position: string | null;
}

export interface MatchDetailLineup {
  snapshot_id?: number;
  match_id?: number;
  team_id?: number;
  source?: string | null;
  snapshot_time?: string | null;
  collected_at?: string | null;
  formation: string | null;
  strength_score: number | null;
  starting_11_value: number | null;
  key_player_count: number | null;
  lineup_type: string | null;
  players: MatchDetailLineupPlayer[];
}

export interface MatchDetailFeatureSnapshot {
  completeness_score: number | null;
  uncertainty_score: number | null;
  home_rest_days: number | null;
  away_rest_days: number | null;
  rest_days_diff: number | null;
  home_lineup_strength: number | null;
  away_lineup_strength: number | null;
  lineup_strength_diff: number | null;
  home_absence_impact: number | null;
  away_absence_impact: number | null;
  absence_impact_diff: number | null;
  home_motivation: number | null;
  away_motivation: number | null;
  motivation_diff: number | null;
  temperature: number | null;
  precipitation: number | null;
  wind_speed: number | null;
  weather_impact: number | null;
  travel_distance_km: number | null;
  travel_fatigue: number | null;
  stadium_id: number | null;
}

export interface MatchDetailH2HMatch {
  date: string;
  home: string;
  away: string;
  home_goals: number | null;
  away_goals: number | null;
  league: string;
}

interface LeagueRecord {
  n: number; wins: number; draws: number; losses: number; gf: number; ga: number;
  halfFull: Record<string, number>;
}
interface LeagueSide {
  details?: {
    stats: number; averages: number[]; lineups: number; starters: string[];
    squad?: {
      regulars: string[]; changes: number[]; retained: number | null; heavy: string[];
      workload: { days: number; covered: number; total: number; estimated: number; leaders: string[] }[];
      linked: number; assessed: number; impact: string[]; production?: string[]; live?: string[]; partialEvents?: string[]; replacements?: string[]; summer?: string[]; missingProduction?: string[]; returns?: string[]; moves?: string[]; transfers?: string[]; suspensions?: string[];
    };
    reported: number; estimated: number; multipleSources?: boolean; loads: string[];
    injuries: number; injuryMatch: string | null; absences: string[];
  };
  recent: LeagueRecord; venue: LeagueRecord;
  standing: { rank: number; points: number; played: number } | null;
  intervalHours: number | null; scheduled14: number; last14: number; windowComplete: boolean;
}
interface MarketSeries {
  market: string; company: number | string; first: (number|string)[]; last: (number|string)[];
  since: string; until: string; count: number; changes: number;
}
export type LeagueAnalysis = { cutoff: string } & ({ verified: false } | {
  verified: true; home: LeagueSide; away: LeagueSide; meetings: LeagueRecord;
  markets: MarketSeries[] | null; official: MarketSeries[];
});

export interface MatchDetailH2H {
  analysis?: LeagueAnalysis | null;
  scope?: 'english_leagues';
  total_matches: number;
  home_wins: number;
  draws: number;
  away_wins: number;
  recent_matches: MatchDetailH2HMatch[];
}

export interface MatchDetailFormEntry {
  date: string;
  opponent: string;
  is_home: boolean;
  goals_for: number | null;
  goals_against: number | null;
  status: string | null;
  league: string;
}

export interface MatchDetailStandingEntry {
  rank: number;
  team_name: string;
  played: number;
  won: number;
  drawn: number;
  lost: number;
  goals_for: number;
  goals_against: number;
  goal_diff: number;
  points: number;
  round: number;
}

export interface MatchDetailInjury {
  player_id?: number;
  snapshot_id?: number;
  source?: string | null;
  snapshot_time?: string | null;
  collected_at?: string | null;
  team_id: number;
  status: string;
  injury_type: string | null;
  body_part: string | null;
  expected_return: string | null;
  impact_score: number | null;
  player_name_cn: string | null;
  player_name_en: string | null;
  position: string | null;
}

export interface MatchDetail {
  match: {
    id: number;
    league_name: string;
    home_team_name: string;
    away_team_name: string;
    kickoff_time: string;
    match_status: string;
    sale_status: string;
    result_status?: string;
    status_note?: string | null;
  };
  scores: MatchDetailScores | null;
  teams: {
    home: MatchDetailTeam;
    away: MatchDetailTeam;
  };
  predictions: {
    models: MatchDetailPrediction[];
    best_ev_model: string | null;
    best_ev_option: string | null;
  } | null;
  lineups: {
    home: MatchDetailLineup | null;
    away: MatchDetailLineup | null;
  };
  feature_snapshot: MatchDetailFeatureSnapshot | null;
  h2h: MatchDetailH2H;
  form: {
    home: MatchDetailFormEntry[];
    away: MatchDetailFormEntry[];
  };
  standings: MatchDetailStandingEntry[];
  injuries: MatchDetailInjury[];
  availability_scope?: string;
  availability_limit_per_team?: number;
}

/** Each slice includes match identity; unrequested evidence is absent, never a fake empty list. */
type MatchDetailIdentity = Pick<MatchDetail, 'match' | 'teams' | 'scores'>;
export interface MatchDetailSections {
  core: MatchDetailIdentity & Pick<MatchDetail, 'feature_snapshot' | 'predictions'>;
  room: MatchDetailIdentity & Pick<MatchDetail, 'form'> & {
    h2h: Omit<MatchDetailH2H, 'analysis'> & {
      analysis?: ({ cutoff: string } & ({ verified: false } | {
        verified: true; home: LeagueSide; away: LeagueSide; meetings: LeagueRecord;
      })) | null;
    };
  };
  overview: MatchDetailIdentity & Pick<MatchDetail, 'h2h' | 'form'>;
  data: MatchDetailIdentity & Pick<MatchDetail, 'lineups' | 'standings'>;
  injuries: MatchDetailIdentity & Pick<MatchDetail, 'injuries' | 'availability_scope' | 'availability_limit_per_team'>;
  roster: MatchDetailIdentity & Pick<MatchDetail, 'lineups' | 'injuries' | 'availability_scope' | 'availability_limit_per_team'>;
}

// ---- Types for agent data ----
export interface JobRun {
  id: number;
  job_code: string;
  job_name: string;
  owner_agent: string;
  status: string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  error_message: string | null;
}

export interface AgentSummary {
  running_jobs: number;
  stale_jobs: number;
  failed_jobs_24h: number;
}

export interface SchedulerStatus {
  running: boolean;
  heartbeat_at: string | null;
  pid: number | null;
  pid_alive: boolean;
}

export interface StaleJob {
  id: number;
  job_code: string;
  job_name: string;
  owner_agent: string;
  started_at: string;
  running_minutes: number;
}

// ---- Stage 4: Model Predictions ----

export interface PredictionResearchEvidence {
  model_version_id: number;
  model_version: string;
  model_type: string;
  feature_set_version: string | null;
  feature_snapshot_id: number | null;
  feature_snapshot_time: string | null;
  feature_version: string | null;
  feature_categories: string[];
  odds_snapshot_id: number | null;
  odds_snapshot_time: string | null;
  prediction_group_id?: string | null;
  source_category?: 'baseline' | 'independent' | 'projection' | 'derived' | 'fallback' | 'unknown';
  bound_sp?: number | null;
  bound_handicap?: number | null;
  signal_kind?: 'market_baseline' | 'market_fallback' | 'non_independent_score_projection' | 'independent_signal' | null;
  market_variant?: string | null;
  group_option_count?: number | null;
  valid_prematch?: boolean;
}

export interface PredictionFeatureContextBatch {
  id: number | null;
  cutoff_id: string | null;
  cutoff_as_of: string | null;
  builder_version: string | null;
  feature_schema_version: string | null;
  status: 'complete' | 'no_complete_batch' | 'read_failed';
  content_hash: string | null;
  required_fields_count: number;
  feature_fields_count: number;
  value_fields_count: number;
  unknown_fields_count: number;
  newest_attempt_id: number | null;
  newest_attempt_status: 'running' | 'partial' | 'complete' | null;
  selection_reason: 'latest_complete' | 'previous_complete' | 'no_complete_batch' | 'read_failed';
  metadata_integrity: 'stored_hash_not_recomputed' | 'not_applicable' | 'not_read';
}

export interface PredictionFeatureContext {
  schema_version: 'prediction-feature-context/v1';
  match_id: number;
  model_version_id: number;
  predict_time: string;
  legacy_feature_snapshot_id: number | null;
  observation_batch: PredictionFeatureContextBatch;
  consumption: 'context_only_not_used_for_probability';
}

export interface PredictionGroupFeatureContext {
  group_id: string;
  run_id: string;
  match_id: number;
  model_version_id: number;
  play_type: string;
  predict_time: string;
  context_status: 'recorded' | 'not_recorded' | 'invalid_integrity';
  feature_context: PredictionFeatureContext | null;
}

export interface Prediction {
  research_evidence?: PredictionResearchEvidence;
  id: number;
  match_id: number;
  predict_time: string;
  model_name: string;
  play_type: string;
  option_code: string;
  raw_model_probability: number | null;
  model_probability: number | null;
  feature_adjusted: boolean;
  market_probability: number | null;
  fair_odds: number | null;
  ev: number | null;
  confidence: number | null;
  home_team: string;
  away_team: string;
}

export interface PredictionModelRuntimeState {
  code: string;
  isActive: boolean;
  version: string | null;
  versionCreatedAt: string | null;
  trainingStartDate: string | null;
  trainingEndDate: string | null;
  validPredictionMatchCount: number;
  latestPredictionAt: string | null;
  calibration: {
    methodName: string;
    sampleCount: number;
    logLossBefore: number;
    logLossAfter: number;
    temperature: number;
    trainingEndDate: string | null;
    rolloutMode: 'shadow';
  } | null;
  metadata: PredictionModelMetadata;
}

export interface LocalizedModelText {
  'zh-CN': string;
  en: string;
}

export interface PredictionModelMetadata {
  title: LocalizedModelText;
  summary: LocalizedModelText;
  output: LocalizedModelText;
  cadence: LocalizedModelText;
  condition: LocalizedModelText;
  role: LocalizedModelText;
  stage: 'baseline' | 'production' | 'shadow';
}

export interface PredictionModelOverview {
  models: PredictionModelRuntimeState[];
  total: number;
  catalogVersion: string;
}

export interface PredictionSummary {
  total: number;
  positive_ev_count: number;
  avg_confidence: number | null;
  model_count: number;
  latest_predict_time: string | null;
}

export interface PredictionSummaryMeta {
  status: 'ok' | 'stale' | 'refresh_failed' | 'unavailable' | 'pending' | 'refreshing' | 'live';
  data_as_of: string | null;
  last_success_at: string | null;
  last_attempt_at: string | null;
  age_seconds: number | null;
  stale_after_seconds: number | null;
  is_stale: boolean;
}

export interface CalibrationProfile {
  modelCode: string;
  playType: string;
  methodName: string;
  version: string;
  temperature: number;
  sampleCount: number;
  logLossBefore: number;
  logLossAfter: number;
  trainingEndDate: string | null;
  isActive: boolean;
  createdAt: string | null;
  review: { status: 'observing' | 'ready_for_manual_review'; label: string; affectsDecisionPath: false };
}

export interface CalibrationProfilesResponse {
  profiles: CalibrationProfile[];
  trends: CalibrationTrend[];
  policy: { sampleThreshold: number; improvementThreshold: number; affectsDecisionPath: false };
}

export interface CalibrationTrend {
  modelCode: string;
  status: 'improving' | 'weakening' | 'stable' | 'insufficient_history';
  label: string;
  latestLogLoss: number;
  previousLogLoss: number | null;
  logLossChange: number | null;
  profileCount: number;
  comparison: {
    status: 'comparable' | 'sample_changed' | 'insufficient_history';
    label: string;
    sampleRatio: number | null;
  };
  affectsDecisionPath: false;
}

// ---- Stage 4: Recommendation tickets ----

export interface SimulationTicket {
  id: number;
  strategy_pool: string;
  pass_type: string;
  suggested_stake: number;
  estimated_return: number | null;
  expected_value: number | null;
  risk_level: string;
  status: string;
  created_at: string;
  item_count: number;
}

export interface TicketOcrResult {
  success: boolean;
  ticket_no?: string;
  pass_type?: string;
  multiple?: number;
  total_amount?: number;
  items: {
    match_code?: string;
    home_team?: string;
    away_team?: string;
    play_type?: string;
    option_code?: string;
    option_name?: string;
    sp_value?: number;
    handicap?: string;
  }[];
  raw_text?: string;
  ocr_engine?: string;
  confidence?: number;
  warnings?: string[];
  filename?: string;
  size_bytes?: number;
  ticket_image_url?: string;
}

// ---- Stage 5: Settlements ----

export interface Settlement {
  id: number;
  ticket_source: string;
  ticket_id: number;
  settle_time: string;
  is_won: boolean;
  stake_amount: number;
  prize_amount: number;
  tax_amount: number;
  net_prize: number;
  profit_loss: number;
  roi: number;
  settlement_detail_json: unknown;
}

export interface SettlementSummary {
  date?: string;
  total_settled?: number;
  total_stake?: number;
  total_prize?: number;
  total_profit_loss?: number;
  avg_roi?: number;
  by_source?: Record<string, { count: number; stake: number; prize: number; pl: number }>;
  [key: string]: unknown;
}

// ---- Stage 5: Reviews ----

export interface DailyReview {
  id?: number;
  review_date: string;
  official_match_count: number;
  analyzable_match_count: number;
  recommended_match_count: number;
  simulation_ticket_count: number;
  real_ticket_count: number;
  actual_stake: number;
  simulation_prize: number;
  real_prize: number;
  simulation_profit_loss: number;
  real_profit_loss: number;
  simulation_roi: number;
  real_roi: number;
  max_single_ticket_loss: number;
  summary_text: string;
  created_at?: string;
}

export interface WeeklyReview {
  profit_loss?: number;
  total_stake?: number;
  id: number;
  week_start: string;
  week_end: string;
  summary_text: string;
  created_at: string;
  [key: string]: unknown;
}

export interface PlayTypeWinRate {
  settle_date: string;
  play_type: string;
  total: number;
  wins: number;
  win_rate: number;
}

export interface MonthlyReview {
  profit_loss?: number;
  total_stake?: number;
  id: number;
  month?: string;
  review_month?: string;
  summary_text: string;
  created_at: string;
  [key: string]: unknown;
}

// ---- Stage 11: Backtest ----

export interface BacktestRun {
  id: number;
  name: string;
  description: string | null;
  config: Record<string, unknown>;
  status: string;
  started_at: string | null;
  finished_at: string | null;
  error_message: string | null;
  created_at: string;
}

export interface BacktestWindow {
  window_index: number;
  train_start_date: string | null;
  train_end_date: string | null;
  test_start_date: string;
  test_end_date: string;
  n_train_matches: number;
  n_test_matches: number;
  n_bets: number;
}

export interface BacktestResult {
  market_comparison?: {
    segments?: Partial<Record<'league' | 'odds' | 'option', BacktestSegment[]>>;
    count: number;
    matches: number;
    model_brier: number | null;
    market_brier: number | null;
  } | null;
  window_index: number | null;  // null = aggregate
  model_name: string;
  n_bets: number;
  n_wins: number;
  hit_rate: number | null;
  roi: number | null;
  total_profit: number;
  avg_odds: number | null;
  brier_score: number | null;
  log_loss: number | null;
  clv: number | null;
  max_drawdown: number;
  max_drawdown_pct: number;
  longest_losing_streak: number;
  sharpe_ratio: number | null;
  profit_factor: number | null;
  equity_curve: EquityPoint[] | null;
}

export interface EquityPoint {
  date: string;
  bankroll: number;
  drawdown_pct: number;
}

// ---- API response wrappers ----


// ---- Phase 10: Pool Lottery ----

export interface PoolMatchInfo {
  match_id: number | null;
  match_order: number;
  home_team: string;
  away_team: string;
  league: string;
  match_date: string;
  prob_home: number | null;
  prob_draw: number | null;
  prob_away: number | null;
  available: boolean;
  max_prob_option: string | null;
  max_prob: number | null;
  entropy: number | null;
  data_quality: number | null;
  classification: string;
  evidence: { model_count?: number; disagreement?: number | null; models?: unknown[] };
}
export interface PoolIssue {
  id: number;
  issue_no: string;
  game_type: string;
  status?: string;
  state?: string;
  sale_stop: string | null;
}
export type PoolGameType = 't14c' | 'r9' | 'bqc6' | 'jq4';
export interface PoolCatalogFilters {
  game_type?: PoolGameType;
  issue_no?: string;
  date_from?: string;
  date_to?: string;
  limit?: number;
  offset?: number;
}
export interface PoolCatalogIssue extends PoolIssue {
  game_type: PoolGameType;
  source_game_no?: number | null;
  source_game_no_source?: string | null;
  expected_matches: number;
  total_matches: number | null;
  stored_matches: number;
  linked_matches: number;
  pending_matches: number;
  conflict_matches: number;
  unique_fixtures: number;
  source_verified: boolean;
  catalogue_complete: boolean;
  first_kickoff_date?: string | null;
  last_kickoff_date?: string | null;
  first_kickoff: string | null;
  last_kickoff: string | null;
}
export interface PoolCatalogPage {
  issues: PoolCatalogIssue[];
  total: number;
  limit: number;
  offset: number;
}
export interface PoolCatalogDetail {
  issue: PoolCatalogIssue;
  fixtures: {
    match_order: number;
    fixture_id: number | null;
    official_match_id: number | null;
    identity_status: 'linked' | 'pending' | 'conflict';
    identity_reason: string | null;
    league: string;
    home_team: string;
    away_team: string;
    kickoff: string | null;
    kickoff_date?: string | null;
    kickoff_time_precision?: 'unknown' | 'date_only' | 'minute' | 'second';
    source_full_home_goals?: number | null;
    source_full_away_goals?: number | null;
    source_half_home_goals?: number | null;
    source_half_away_goals?: number | null;
    source_product_result_code?: string | null;
    source_result_semantics_key?: string | null;
    source_result_source?: string | null;
    market_reference?: {
      company_name: string;
      odds: Record<'h' | 'd' | 'a', number>;
      probabilities: Record<'h' | 'd' | 'a', number>;
      quote_at: string;
      target_at: string;
      published_at: string;
    } | null;
  }[];
}
export interface PoolParameters {
  budget: number;
  strategy: string;
  issue_id?: string;
  pinned_orders?: number[];
  excluded_orders?: number[];
}
export interface PoolTicket {
  selections: string[];
  all_correct_prob: number;
  expected_hits: number;
}
export interface PoolAnalysis {
  schema_version: string;
  issue: PoolIssue | null;
  issue_state: string;
  analysis_mode?: 'current' | 'historical' | 'research';
  period_id?: string;
  sf14_status: string;
  rx9_status: string;
  input_hash?: string;
  parameters?: PoolParameters;
  data_as_of?: string;
  probability_method?: string;
  assumptions?: string[];
  matches: PoolMatchInfo[];
  missing_inputs: { match_order?: number; match_id?: number | null; reason: string }[];
  full_combinations?: { count: number; total_cost: number; combinations: PoolTicket[] };
  rx9?: {
    selected_matches: PoolMatchInfo[];
    candidate_matches?: PoolMatchInfo[];
    combinations_count: number;
    total_cost: number;
    combinations: PoolTicket[];
    issue?: PoolIssue;
    data_as_of?: string;
    missing_inputs?: { match_order?: number; reason: string }[];
  };
  probabilities?: { hit14_prob: number | null; hit13_or_more_prob: number | null; rx9_prob: number | null };
  warnings: string[];
  generated_at?: string;
}
export interface SavedPoolPlan {
  id: number;
  issue: PoolIssue;
  parameters: PoolParameters;
  created_at: string;
}

// ---- Batch 5: Analysis ----

export interface EvalTrendMatch {
  match_id: number;
  date: string;
  home: string | null;
  away: string | null;
  result: '3' | '1' | '0';
  model_vector?: Record<'3' | '1' | '0', number> | null;
  market_vector?: Record<'3' | '1' | '0', number> | null;
  model: number;
  market: number;
}

export interface EvalModelSummary {
  paired_trend?: {
    leagues?: Array<{
      league: string | null;
      previous_count: number;
      recent_count: number;
      previous_gap: number | null;
      recent_gap: number | null;
      recent_matches?: EvalTrendMatch[] | null;
      previous_matches?: EvalTrendMatch[] | null;
    }>;
    start: string;
    end: string;
    previous_model: number;
    recent_model: number;
    previous_market: number;
    recent_market: number;
  } | null;
  model_name: string;
  n: number;
  avg_brier: number;
  avg_logloss: number;
  avg_rps: number;
  avg_market_probability_move: number | null;
  avg_closing_edge: number | null;
  avg_odds_clv: number | null;
  paired_market_samples: number;
  brier_improvement_vs_market: number | null;
  brier_improvement_ci_low: number | null;
  brier_improvement_ci_high: number | null;
  sample_status: 'monitoring' | 'preliminary' | 'qualified';
  is_publishable: boolean;
}

export interface EvaluationSummary {
  status: string;
  models: EvalModelSummary[];
  overall: {
    total_evaluated: number;
    overall_brier: number;
    overall_logloss: number;
    publication_min_samples: number;
    publishable_models: number;
  };
}

export interface ModelPerformancePoint {
  date: string;
  play_type: string;
  model_name: string;
  hit_rate: number;
  sample_size: number;
}

export interface ModelPerformanceSample {
  play_type: string;
  model_name: string;
  total_samples: number;
  total_hits?: number;
  recent_hits?: number | null;
  previous_hits?: number | null;
  settled_dates: number;
  first_date: string;
  last_date: string;
}

export interface ModelPerformanceHistory {
  stale?: boolean;
  refreshedAt?: string | null;
  generatedAt?: string;
  cacheAgeSeconds?: number;
  source?: 'scored_picks' | 'raw_query';
  status: string;
  metric: 'rolling_hit_rate';
  window: number;
  days: number;
  points: ModelPerformancePoint[];
  samples: ModelPerformanceSample[];
}

export interface CalibrationBin {
  bin_center: number;
  pred_mean: number;
  actual_freq: number;
  count: number;
}

export interface CalibrationData {
  status: string;
  model_name: string;
  bins: CalibrationBin[];
  ece: number;
  mce: number;
  n_predictions: number;
}

export interface FeatureRanking {
  feature: string;
  label: string;
  importance: number;
  std?: number;
}

export interface FeatureImportanceData {
  status: string;
  error?: string;
  model_info?: FeatureModelInfo;
  method: string;
  rankings: FeatureRanking[];
  model_accuracy: number;
  n_features: number;
}

export interface FeatureModelInfo {
  status: string;
  error?: string;
  warning?: string | null;
  trained_at?: string;
  artifact_id?: string;
  n_samples?: number;
  n_features?: number;
  train_accuracy?: number;
  class_distribution?: Record<string, number>;
}

export interface ModelCompareItem {
  name: string;
  n_predictions: number;
  brier: number | null;
  log_loss: number | null;
  rps: number | null;
  market_probability_move: number | null;
  closing_edge: number | null;
  odds_clv: number | null;
  flb_score: number | null;
  hit_rate?: number | null;
  roi?: number | null;
  sharpe?: number | null;
  max_drawdown_pct?: number | null;
  profit_factor?: number | null;
  total_profit?: number | null;
}

export interface RadarDimension {
  key: string;
  label: string;
  invert?: boolean;
}

export interface ModelComparePair {
  first_model: string;
  second_model: string;
  matches: number;
  first_lower?: number;
  second_lower?: number;
  gap_ci?: [number, number] | null; // first minus second
  first_brier: number | null;
  second_brier: number | null;
}

export interface ModelCompareData {
  pairs?: ModelComparePair[];
  status: string;
  models: ModelCompareItem[];
  total_models: number;
  radar_dimensions: RadarDimension[];
}

export interface ShapEntry {
  feature: string;
  label: string;
  shap_value: number;
  outcome_scores?: Record<'home' | 'draw' | 'away', number>;
  shap_abs: number;
  feature_value: number | null;
}

export interface ShapExplanation {
  status: string;
  error?: string;
  warning?: string | null;
  artifact_id?: string;
  trained_at?: string;
  match_id: number;
  home_team: string;
  away_team: string;
  predicted_probs: {
    home: number;
    draw: number;
    away: number;
  };
  base_values: number[];
  shap_values: ShapEntry[];
  n_features_used: number;
}

export interface ConditionSegment {
  league_name?: string;
  odds_range?: string;
  confidence_range?: string;
  model_name: string;
  n: number;
  avg_brier: number;
  avg_logloss?: number;
}

export interface ConditionPerformanceData {
  status: string;
  dimension: string;
  segments: ConditionSegment[];
}

export interface LiveRecommendation {
  prediction_id: number;
  match_id: number;
  play_type: string;
  play_type_name: string;
  option_code: string;
  option_name: string;
  model_probability: number;
  market_probability: number;
  sp_value: number;
  fair_odds: number;
  ev: number;
  edge: number;
  market_edge: number;
  break_even_probability: number;
  breakeven_edge: number;
  confidence: number | null;
  odds_snapshot_time: string;
  data_completeness: number | null;
  validation_status: 'valid' | 'invalid';
  model_independent: boolean;
  strategy_pool?: string;
  risk_level?: string;
  predict_time: string;
  model_name: string;
  home_team: string;
  away_team: string;
  league: string;
  kickoff_time: string | null;
  match_status: string;
  match_num_str: string | null;
  ht_home_goals: number | null;
  ht_away_goals: number | null;
  ft_home_goals: number | null;
  ft_away_goals: number | null;
  et_home_goals: number | null;
  et_away_goals: number | null;
  pk_home_goals: number | null;
  pk_away_goals: number | null;
  spf_result: string | null;
  rqspf_result: string | null;
  total_goals_result: string | null;
  score_result: string | null;
  half_full_result: string | null;
}

export type RecommendationCandidate = Pick<LiveRecommendation,
  'match_id' | 'home_team' | 'away_team' | 'play_type' | 'option_code' | 'model_probability' | 'sp_value'> & {
  handicap: number | null;
};

export interface SportteryCollectionIssue {
  code: string;
  message: string;
  alert: boolean;
}

export interface RecommendationCandidatesResponse {
  match_check?: { home?: string; away?: string; historical?: boolean; kickoff?: string | null; business?: string; archives?: { day: string; run: number | null }[]; match_id: number; date: string; total: number; included: number; current: string };
  candidates: RecommendationCandidate[];
  value_candidates?: (RecommendationCandidate & { ev: number; single_allowed: boolean })[];
  value_total?: number;
  total: number;
  note: string;
  ticket_state?: { date: string; total: number; status: string; reason: string };
  collection_issues?: SportteryCollectionIssue[];
}

export interface ModelPlayTypeRecommendation {
  rank: number;
  model_name: string;
  play_type: string;
  total: number;
  wins: number;
  hit_rate: number;
}


// ---- Betting terminal ----

export interface SimulatorOddsOption {
  option_code: string;
  option_name: string;
  sp_value: number;
}

export interface SimulatorOddsGroup {
  handicap?: number | null;
  is_single_allowed?: boolean;
  is_pass_allowed?: boolean;
  options: SimulatorOddsOption[];
}

export interface SimulatorMatchOdds {
  spf: SimulatorOddsGroup;
  rqspf: SimulatorOddsGroup;
  zjq: SimulatorOddsGroup;
  bf: SimulatorOddsGroup;
  bqc: SimulatorOddsGroup;
}

export interface SimulatorMatch {
  match_id: number;
  business_date: string;
  league_name: string;
  home_team_name: string;
  away_team_name: string;
  kickoff_time: string;
  match_status: string;
  match_num_str?: string;
  odds: SimulatorMatchOdds;
}

export interface BetSlipItem {
  match_id: number;
  home_team: string;
  away_team: string;
  league_name: string;
  kickoff_time: string;
  play_type: string;
  play_type_label: string;
  option_code: string;
  option_name: string;
  sp_value: number;
  handicap?: number | null;
  is_single_allowed?: boolean;
  is_pass_allowed?: boolean;
  is_dan: boolean;
  basis?: {
    source: 'manual' | 'ocr' | 'recommendation';
    modelName?: string;
    modelProbability?: number;
    marketProbability?: number;
    edge?: number;
    ev?: number;
    confidence?: number | null;
    sentimentWeight?: number;
    summary?: string;
  };
}

export interface BetComboDetail {
  items: { match_id: number; option_code: string; sp_value: number }[];
  combo_sp: number;
  max_prize: number;
}

/** Subset of BetSlipItem sent to the betting calculation and ticket endpoints. */
export interface CalculateItem {
  match_id: number;
  play_type: string;
  option_code: string;
  option_name: string;
  sp_value: number;
  handicap?: number | null;
  is_dan: boolean;
  is_single_allowed?: boolean;
  is_pass_allowed?: boolean;
}

export interface CalculationResult {
  pass_type: string;
  multiple: number;
  bet_count: number;
  total_cost: number;
  max_prize: number;
  match_count: number;
  selection_count?: number;
  combinations: BetComboDetail[];
  available_pass_types: string[];
}

export interface SimulatorTicket {
  id: number;
  play_type: string;
  pass_type: string;
  multiple: number;
  total_cost: number;
  bet_count: number;
  max_prize: number;
  match_count: number;
  status: string;
  notes: string;
  created_at: string;
  updated_at: string;
  item_count: number;
}

export interface SimulatorTicketItem {
  id: number;
  match_id: number;
  play_type: string;
  option_code: string;
  option_name: string;
  sp_value: number;
  handicap?: number | null;
  is_dan: boolean;
  home_team_name: string;
  away_team_name: string;
  league_name: string;
  kickoff_time: string;
}

export interface SimulatorTicketDetail extends SimulatorTicket {
  items: SimulatorTicketItem[];
}

export type BettingOddsOption = SimulatorOddsOption;
export type BettingMatch = SimulatorMatch;
export interface SportterySalesWindow {
  is_open: boolean;
  current_time: string;
  opens_at: string;
  closes_at: string;
  next_opens_at: string;
  message: string;
  schedule: {
    weekday: string;
    weekend: string;
    timezone: string;
  };
}

// ---- Unified betting center ----

export type BettingTicketOwner = 'me' | 'agent';
export type BettingTicketKind = 'simulation' | 'real';
export type BettingTicketSource = 'manual' | 'ocr' | 'time_machine' | 'agent_recommendation';

export interface BettingTicketItemSummary {
  modelName?: string | null;
  modelProbability?: number | null;
  actualResult?: string;
  hit?: boolean | null;
  handicap?: number | null;
  matchId: number | null;
  matchCode: string;
  homeTeam: string;
  awayTeam: string;
  playType: string;
  optionCode: string;
  optionName: string;
  spValue: number | null;
  oddsSource?: string | null;
  oddsSnapshotId?: number | null;
  oddsSnapshotTime?: string | null;
}

export interface RealTicketItem {
  match_id: number | null;
  official_match_code: string | null;
  home_team_name: string | null;
  away_team_name: string | null;
  play_type: string;
  option_code: string;
  option_name: string | null;
  sp_value: number;
  odds_source: string | null;
  odds_snapshot_id: number | null;
  odds_snapshot_time: string | null;
}

export interface BettingTicket {
  refundedStake?: number;
  notes?: string;
  ticketUid: string;
  ticketNumber: string;
  legacyId: number;
  owner: BettingTicketOwner;
  kind: BettingTicketKind;
  source: BettingTicketSource;
  status: string;
  date: string;
  createdAt: string | null;
  title: string;
  playType: string;
  passType: string;
  multiple: number;
  betCount: number | null;
  matchCount: number;
  stake: number;
  maxPrize: number | null;
  settledAmount: number | null;
  profitLoss: number | null;
  roi: number | null;
  settledAt?: string | null;
  isWon?: boolean;
  itemCount: number;
  route: string;
  confirmStatus?: string;
  linkedSimulationId?: number | null;
  expectedValue?: number;
  strategyPool?: string;
  riskLevel?: string;
  items?: BettingTicketItemSummary[];
}

export interface BettingTicketSummary {
  recorded?: number;
  profitable?: number;
  losing?: number;
  total: number;
  stake: number;
  settled: number;
  pending: number;
  profitLoss?: number;
}

export interface BettingResultBucket {
  ticketCount: number;
  stake: number;
  settledAmount: number;
  profitLoss: number;
  roi: number;
  settled: number;
  pending: number;
  hitCount: number;
}

export interface BettingResultTrendPoint {
  date: string;
  meDailyProfitLoss: number;
  agentDailyProfitLoss: number;
  meCumulativeProfitLoss: number;
  agentCumulativeProfitLoss: number;
}

export interface SettledPlay {
  date: string;
  owner: BettingTicketOwner;
  kind: BettingTicketKind;
  play: string;
  count: number;
  stake: number;
  profit: number;
}

export interface BettingResults {
  settledByPlay?: SettledPlay[];
  bySource: Record<string, BettingResultBucket>;
  updatedAt: string | null;
}

export interface AgentDailyDecision {
  decisionDate: string;
  status: 'waiting_prediction' | 'insufficient_conditions' | 'collection_unavailable'
    | 'no_sellable_matches' | 'purchased' | 'abstained' | 'failed';
  totalBudget: number;
  totalStake: number;
  unusedBudget: number;
  reason: string;
  updatedAt: string | null;
  decisionType: 'formal' | 'observation' | 'none';
}

// ---- Dashboard (data visualization) ----

export interface DashboardTodayKpi {
  key: string;
  label: string;
  value: number;
  prefix?: string;
}

export interface DashboardOddsAnomaly {
  time: string;
  option_name: string;
  sp_value: number;
  prev_sp_value: number;
  ratio: number;
  type: 'jump' | 'drop';
}

export interface DashboardBacktestEquityItem {
  run_id: number;
  run_name: string;
  run_status: string;
  window_index: number;
  test_start_date: string;
  test_end_date: string;
  window_bets: number;
  model_name: string;
  n_bets: number;
  n_wins: number;
  hit_rate: number | null;
  roi: number | null;
  total_profit: number | null;
  max_drawdown: number | null;
  max_drawdown_pct: number | null;
  sharpe_ratio: number | null;
  profit_factor: number | null;
}

export interface DashboardResponse<T> {
  code: number;
  data: {
    chart_type: string;
    title: string;
    empty: boolean;
    series?: T[];
    kpis?: DashboardTodayKpi[];
    meta: { updated_at: string; source: string };
    extras?: Record<string, unknown>;
  };
}
/** Research-only history; resolved timeline columns deliberately remain separate from raw JSON. */
export type HistoryDomain = 'match_stats' | 'events' | 'lineups' | 'predicted_lineups' | 'match_injuries' | 'odds_history';
export interface FixtureSeasonReference {
  fixture_id: number; competition_id: number; competition_season_id: number; season_id: number;
  competition_code: string; competition_name: string | null;
  season_code: string; season_name: string;
  planned_start_date: string; planned_end_date: string; source_timezone: string;
  source_name: string; source_competition_id: string; source_season_id: string;
  boundary_evidence: { url: string | null; sha256: string | null; captured_at: string | null };
  membership_evidence: { url: string | null; sha256: string | null; captured_at: string | null };
}
export interface HistoryReference {
  match_id: number;
  domain: HistoryDomain;
  status: 'available' | 'unmatched' | 'ambiguous';
  batch: { id: number; source_name: string; imported_at: string; content_sha256: string; normalization_version: string } | null;
  source_match: { id: number; home_name: string | null; away_name: string | null; kickoff_at: string; season: string | null; status: string } | null;
  /** Optional during frontend/backend rollout; absence never falls back to source text. */
  fixture_season?: FixtureSeasonReference | null;
  counts: Partial<Record<HistoryDomain, number>>;
  rows: {
    key: string; side: 'home' | 'away' | null; origin: string; value: Record<string, unknown>;
    timeline: {
      change_at: string | null; time_basis: string; time_resolution_reason: string;
      timeline_usable: boolean; change_timezone_basis: string; effective_kickoff_at: string;
      kickoff_time_basis: string; time_resolution_version: string;
    } | null;
  }[];
  limit: number; offset: number; total: number; has_more: boolean;
}

export interface RecommendationChecks {
  available: boolean;
  runs: { id: number; time: string; tickets: number }[];
  check: null | {
    id: number;
    note: string;
    matches: {
      matchId: number; home: string; away: string; selected: boolean; reason: string;
      review?: { status: 'hit' | 'miss'; actual: string } | { status: 'pending' | 'void' | 'incomplete' };
      pick?: {
        model_name: string; play_type: string; option_code: string; handicap: number | null;
        model_probability: number; sp_value: number; ev: number;
      };
    }[];
  };
}

export interface ScreeningSummary {
  available: boolean;
  start: string;
  end: string;
  daysRecorded: number;
  selected: number;
  groups: {
    reason: string;
    hit: number;
    miss: number;
    pending: number;
    void: number;
    incomplete: number;
    noPick: number;
  }[];
}

export interface BacktestSegment {
  outcomes?: Record<string, number>;
  mean_probability?: number;
  key: string;
  n_bets: number;
  n_matches: number;
  n_hits: number;
  roi: number;
  count: number;
  matches: number;
  model_brier: number | null;
  market_brier: number | null;
}

export interface MatchReviewCard {
  matchId: number;
  homeTeamName: string;
  awayTeamName: string;
  result: { status: string; homeGoals: number | null; awayGoals: number | null; spfResult: string | null };
  oddsComparisonStatus: string;
  modelSignals: {
    modelName: string; playType: string; optionCode: string; predictTime: string;
    modelProbability: number | null; predictionOdds: number | null; predictionOddsTime: string | null;
    sourceCategory?: PredictionResearchEvidence['source_category'];
  }[];
}

export type EnglishScores = {
  league: string; season: string; fixtures: number; scores: number; eligible: number; evidence: number;
};
export type EnglishGroup = EnglishScores & {
  target: number; pages: number; downloaded: number; checked: number; passed: number;
  parsed: number; quotes: number; europe: number; asian: number; overunder: number; published: number | null; partial?: number | null; publishedGroups?: number | null;
  issues: { mid: string; kickoff: string; errors: string[] }[];
};
export interface DetailProgress {
  report?: {at:string;status:string;requests:number;pending:number;issues:{mid:string;title:string;reason:string}[]} | null;
  seasonUpdate?: {at:string;weeks:number[];errors:[string|number,string][];status:Record<string,number>} | null;
  espn?: number; reconstructed?: number;
  target: number; counts: Record<string, number>; latest: string | null;
  performance?: number | null;
  live?: { source: string; at: string; status: string; teams: number; window: number }[];
  statsPending?: { mid: string; title: string; partial?: string[] }[];
  feeds?: { name: string; at: string; changed: number | null; error: string | null; failed: number; complete: boolean }[];
  bulk: number; reported: number; minuteSources?: Record<string, number>; pages: number;
  gaps?: {mid:string;title:string;errors:string[]}[];
  incomplete: boolean; issues: {mid:string;title:string;errors:string[]}[];
}
export type EnglishProgress = {details?: DetailProgress | null} & ({ available: false; groups: EnglishScores[] } | {
  available: true; groups: EnglishGroup[]; auditAt: string; downloadAt: string;
  stale: boolean; etaMinutes: number | null;
});
