import type { EvalModelSummary } from '../../core/types';

type League = NonNullable<NonNullable<EvalModelSummary['paired_trend']>['leagues']>[number];
export type Match = NonNullable<League['recent_matches']>[number];
export const options = ['3', '1', '0'] as const;

function verified(vector: Match['model_vector'], result: Match['result'], score: number) {
  if (!vector || Object.keys(vector).length !== 3 || !options.includes(result)) return null;
  let total = 0, error = 0;
  for (const code of options) {
    const p = vector[code];
    if (!Number.isFinite(p) || p < 0 || p > 1) return null;
    total += p;
    error += (p - Number(code === result)) ** 2;
  }
  return Math.abs(total - 1) <= .00001 && Math.abs(error - score) <= .000001 ? vector : null;
}

export const percent = (p: number) => (100 * p).toFixed(1) + '%';

export function outcomeLabels(en: boolean) {
  return en ? { '3': 'Home win', '1': 'Draw', '0': 'Away win' }
    : { '3': '主胜', '1': '平局', '0': '客胜' };
}

export function forecastEvidence(match: Match) {
  const { result } = match;
  const model = verified(match.model_vector, result, match.model);
  if (!model) return null;
  const market = verified(match.market_vector, result, match.market);
  // Attribute only the observed score difference, never a feature or causal effect.
  const excess = market && options.map(code => {
    const target = Number(code === result);
    return { code, delta: Number(((model[code] - target) ** 2 - (market[code] - target) ** 2).toFixed(4)) };
  }).sort((a, b) => b.delta - a.delta);
  const largest = excess && match.model > match.market && excess[0].delta > 0 &&
    excess[0].delta > excess[1].delta ? excess[0].code : null;

  return { model, market, largest };
}

export function favorite(vector: Match['model_vector']) {
  if (!vector) return null;
  const top = Math.max(...options.map(code => vector[code]));
  const picks = options.filter(code => vector[code] === top);
  return picks.length === 1 ? picks[0] : null;
}
