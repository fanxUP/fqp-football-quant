import type { LiveRecommendation } from '../core/types';

// docs/16_不推荐熔断规则.md uses the snapshot linked to the prediction.
export const minimumCompleteness = 80;

export function completenessIssue({ data_completeness: score }: LiveRecommendation) {
  if (score == null || !Number.isFinite(score) || score < 0 || score > 100)
    return '预测所用资料的完整度未知。';
  return score < minimumCompleteness
    ? `预测所用资料只有 ${score} 分，低于 ${minimumCompleteness} 分要求。` : null;
}

export function recommendationReading(option: LiveRecommendation, conflict: boolean, reviewOnly?: string | null) {
  const positive = option.model_probability > 1 / option.sp_value && option.ev > 0;
  const issue = completenessIssue(option);
  const reasons = [
    reviewOnly,
    issue,
    !positive && '按记录中的赔率，模型没有给出正的预期收益。',
    conflict && '同一玩法和盘口还有其他结果，最多只能命中一种。',
    option.model_probability < 0.5 && '即使按模型自己的估计，未命中的可能性也更大。',
    option.market_probability <= 0 && '缺少市场概率，无法对照。',
    option.confidence === null && '没有模型信心数据。',
  ].filter(Boolean);
  const title = reviewOnly ? '仅供分析' : !positive ? '这份赔率下应放弃'
    : issue ? '先核实赛前资料' : conflict ? '先看不同预测'
    : reasons.length ? '先看风险' : '模型估计高于保本线';
  return { positive, issue, title, reasons };
}
