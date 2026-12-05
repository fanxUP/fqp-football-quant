/** Shared label maps — single source of truth for all code→Chinese mappings. */

// ── Model names (internal identifiers → readable business names) ──

export const MODEL_NAME_LABELS: Record<string, string> = {
  elo_rating: 'Elo 实力评分',
  market_baseline: '市场赔率基准',
  dixon_coles: 'Dixon-Coles 比分模型',
  maher_poisson: 'Maher Poisson 进球模型',
  glicko2_rating: 'Glicko-2 强度评级',
  bivariate_poisson: '双变量 Poisson 进球模型',
  xgboost_shadow: 'XGBoost 赛前特征模型',
  logistic_shadow: 'Logistic Regression 赛前模型',
  bayesian_form: 'Bayesian 近期状态模型',
  random_forest_shadow: 'Random Forest 赛前模型',
  negative_binomial_shadow: '负二项进球模型',
  extra_trees_shadow: 'Extra Trees 赛前模型',
  hist_gradient_boosting_shadow: 'Histogram Gradient Boosting 赛前模型',
  adaboost_shadow: 'AdaBoost 赛前特征模型',
  lda_shadow: 'LDA 赛前模型',
  knn_shadow: 'KNN 赛前模型',
  mlp_shadow: 'MLP 赛前模型',
  naive_bayes_shadow: 'Naive Bayes 赛前模型',
  svm_shadow: 'SVM 赛前模型',
};

export function modelNameLabel(code: string): string {
  return MODEL_NAME_LABELS[code] || code;
}

// ── Play types (canonical codes → Chinese) ──

export const PLAY_TYPE_LABELS: Record<string, string> = {
  spf: '胜平负',
  rqspf: '让球胜平负',
  zjq: '总进球数',
  bf: '比分',
  bqc: '半全场',
  hhgg: '混合过关',
  mixed: '混合过关',
  single: '单关',
  virtual_recommendation: '智能代理推荐票',
  // legacy aliases
  score: '比分',
  total_goals: '总进球数',
  half_full: '半全场',
};

export function playTypeLabel(code: string): string {
  return PLAY_TYPE_LABELS[code] || code;
}

// ── Pass types ──────────────────────────────────────────────────

export const PASS_TYPE_LABELS: Record<string, string> = {
  single: '单关',
  '2x1': '2串1', '3x1': '3串1', '4x1': '4串1', '5x1': '5串1',
  '6x1': '6串1', '7x1': '7串1', '8x1': '8串1',
  '3x3': '3串3', '3x4': '3串4',
  '4x4': '4串4', '4x5': '4串5', '4x6': '4串6', '4x11': '4串11',
  '5x5': '5串5', '5x6': '5串6', '5x10': '5串10', '5x16': '5串16',
  '5x20': '5串20', '5x26': '5串26',
  '6x6': '6串6', '6x7': '6串7', '6x15': '6串15', '6x20': '6串20',
  '6x22': '6串22', '6x35': '6串35', '6x42': '6串42', '6x50': '6串50', '6x57': '6串57',
  '7x7': '7串7', '7x8': '7串8', '7x21': '7串21', '7x35': '7串35', '7x120': '7串120',
  '8x8': '8串8', '8x9': '8串9', '8x28': '8串28', '8x56': '8串56',
  '8x70': '8串70', '8x247': '8串247',
};

export function passTypeLabel(code: string): string {
  if (code.includes(',')) {
    return code.split(',').map((item) => PASS_TYPE_LABELS[item.trim()] || item.trim()).join(' + ');
  }
  return PASS_TYPE_LABELS[code] || code;
}

// ── SPF/RQSPF option codes ──────────────────────────────────────

export const SPF_OPTION_LABELS: Record<string, string> = {
  '3': '主胜', '1': '平', '0': '主负',
  h: '主胜', d: '平', a: '主负',
};

export const RQSPF_OPTION_LABELS: Record<string, string> = {
  '3': '主胜', '1': '平', '0': '主负',
  h: '主胜', d: '平', a: '主负',
};

export const BQC_OPTION_LABELS: Record<string, string> = {
  '33': '胜胜', '31': '胜平', '30': '胜负',
  '13': '平胜', '11': '平平', '10': '平负',
  '03': '负胜', '01': '负平', '00': '负负',
};

export const BF_OPTION_LABELS: Record<string, string> = {
  other_h: '胜其他',
  other_d: '平其他',
  other_a: '负其他',
};

/** Map a play_type + option_code to a Chinese label. */
export function optionLabel(playType: string, optionCode: string): string {
  const pt = playType.toLowerCase();
  if (pt === 'spf') return SPF_OPTION_LABELS[optionCode] || optionCode;
  if (pt === 'rqspf') return RQSPF_OPTION_LABELS[optionCode] || optionCode;
  if (pt === 'bqc') return BQC_OPTION_LABELS[optionCode] || optionCode;
  if (pt === 'zjq') return optionCode === '7' || optionCode === '7+' ? '7+球' : `${optionCode}球`;
  if (pt === 'bf' || pt === 'score') return BF_OPTION_LABELS[optionCode] || optionCode;
  // 比分保留官方比分格式，例如 "1:0"。
  return optionCode;
}

export function normalizeWinDrawLossLabel(label: string): string {
  return label
    .replace(/让球客胜|让客胜|让负/g, '主负')
    .replace(/让球主胜|让主胜|让胜/g, '主胜')
    .replace(/让球平|让平/g, '平')
    .replace(/客胜/g, '主负');
}

// ── Status labels ───────────────────────────────────────────────

export const STATUS_LABELS: Record<string, string> = {
  // ticket statuses
  generated: '待激活',
  activated: '已激活',
  invalidated: '已失效',
  pending: '待结算',
  settled: '已结算',
  confirmed: '已确认',
  cancelled: '已取消',
  won: '已中奖',
  lost: '未中奖',
  active: '进行中',
  // match statuses
  Selling: '在售',
  Settled: '已完赛',
  Finished: '已结束',
  scheduled: '待开赛',
  Scheduled: '待开赛',
  awaiting_result: '等待赛果',
  // job statuses
  success: '成功',
  failed: '失败',
  running: '运行中',
  skipped: '已跳过',
  // agent task statuses
  completed: '已完成',
  in_progress: '进行中',
  open: '待处理',
};

export function statusLabel(code: string): string {
  return STATUS_LABELS[code] || code;
}

const MATCH_STATUS_LABELS: Record<string, string> = {
  scheduled: '待开赛',
  not_started: '待开赛',
  playing: '比赛进行中',
  finished: '已完赛',
  settled: '已完赛',
  completed: '已完赛',
  stopped: '比赛中止',
  cancelled: '比赛取消',
  canceled: '比赛取消',
  postponed: '比赛延期',
  awaiting_result: '等待赛果',
  schedule_conflict: '赛程待核实',
};

const MATCH_SALE_STATUS_LABELS: Record<string, string> = {
  selling: '在售',
  not_started: '未开售',
  paused: '暂停销售',
  closed: '已停售',
  stopped: '已停售',
  finished: '已停售',
};

const MATCH_RESULT_STATUS_LABELS: Record<string, string> = {
  confirmed: '赛果已确认',
  final: '赛果已确认',
  missing: '赛果待补',
  void: '场次无效',
  voided: '场次无效',
  invalid: '场次无效',
  cancelled: '比赛取消',
  canceled: '比赛取消',
  refund: '退款结果',
  refunded: '退款结果',
};

export function matchStatusLabel(code: string): string {
  const label = MATCH_STATUS_LABELS[code.trim().toLowerCase()];
  return typeof label === 'string' ? label : '赛况待核实';
}

export function matchSaleStatusLabel(code: string): string {
  const label = MATCH_SALE_STATUS_LABELS[code.trim().toLowerCase()];
  return typeof label === 'string' ? label : '状态待核实';
}

export function matchResultStatusLabel(code: string): string {
  const label = MATCH_RESULT_STATUS_LABELS[code.trim().toLowerCase()];
  return typeof label === 'string' ? label : '赛果待确认';
}

// ── Source type labels ──────────────────────────────────────────

export const SOURCE_TYPE_LABELS: Record<string, string> = {
  manual: '手动录入',
  simulator: '投注器',
  simulation: '投注推荐',
  agent: '智能代理',
};

// ── Recommendation strategy pools ──────────────────────────────

export const STRATEGY_POOL_LABELS: Record<string, string> = {
  main: '主策略',
  agent_virtual_recommendation: '智能代理虚拟推荐',
  agent_value: '智能代理价值推荐',
  agent_competition_observation: '智能代理赛事观察',
};

export function strategyPoolLabel(code: string): string {
  return STRATEGY_POOL_LABELS[code] || code;
}

// ── Agent and review labels ─────────────────────────────────────

export const AGENT_LABELS: Record<string, string> = {
  orchestrator_agent: '编排代理',
  data_agent: '数据代理',
  feature_agent: '特征代理',
  model_agent: '模型代理',
  backtest_agent: '回测代理',
  recommendation_agent: '推荐代理',
  risk_agent: '风控代理',
  review_agent: '复盘代理',
  qa_agent: '质量验证代理',
  devops_agent: '运维代理',
  doc_agent: '文档代理',
};

export function agentLabel(code: string): string {
  return AGENT_LABELS[code] || code;
}

const AGENT_TYPE_LABELS: Record<string, string> = {
  orchestrator: '任务编排', data: '数据维护', feature: '特征构建', model: '模型维护',
  backtest: '回测评估', recommendation: '推荐生成', risk: '风险控制', review: '赛后复盘',
  qa: '质量验证', devops: '运维部署', docs: '文档维护',
};

export function agentTypeLabel(code: string): string {
  return AGENT_TYPE_LABELS[code] || code;
}

const PERMISSION_LEVEL_LABELS: Record<string, string> = {
  P1: 'P1-只读', P2: 'P2-受限操作', P3_controlled: 'P3-受控执行',
};

export function permissionLevelLabel(code: string): string {
  return PERMISSION_LEVEL_LABELS[code] || code;
}

export const REVIEW_STATUS_LABELS: Record<string, string> = {
  pending: '待审核',
  approved: '已批准',
  rejected: '已拒绝',
};

export function reviewStatusLabel(code: string): string {
  return REVIEW_STATUS_LABELS[code] || statusLabel(code);
}

// ── Risk level labels ───────────────────────────────────────────

export const RISK_LABELS: Record<string, string> = {
  low: '低风险',
  medium: '中风险',
  high: '高风险',
  reference: '参考级',
  L1: 'L1-极低',
  L2: 'L2-低',
  L3: 'L3-中',
  L4: 'L4-高',
  L5: 'L5-极高',
};

export function riskLabel(code: string): string {
  return RISK_LABELS[code] || code;
}

// ── Agent action labels ─────────────────────────────────────────

export const ACTION_LABELS: Record<string, string> = {
  task_create: '创建任务',
  task_complete: '完成任务',
  code_patch: '代码修复',
  review: '审查',
  analyze: '分析',
  collect: '采集',
  predict: '预测',
  settle: '结算',
  backup: '备份',
  audit: '审计',
};

export function actionLabel(code: string): string {
  return ACTION_LABELS[code] || code;
}
