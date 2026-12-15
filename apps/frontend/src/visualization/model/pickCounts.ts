import type { ModelPerformanceSample } from '../../core/types';

function valid(n: number | null | undefined, limit: number): n is number {
  return typeof n === 'number' && Number.isSafeInteger(n) && n >= 0 && n <= limit;
}

export function pickCounts(sample: ModelPerformanceSample | undefined, window: number) {
  const total = sample?.total_samples ?? 0;
  const hits = sample?.total_hits;
  const previous = sample?.previous_hits;
  const recent = sample?.recent_hits;
  const complete = Number.isSafeInteger(total) && total > 0 && valid(hits, total);
  const comparable = complete && sample?.play_type !== 'all' && Number.isSafeInteger(window) &&
    window > 0 && total >= 2 * window && valid(previous, window) && valid(recent, window) &&
    valid(hits - previous - recent, total - 2 * window);
  return {
    total, hits: complete ? hits : null,
    pair: comparable ? { previous, recent, difference: recent - previous } : null,
  };
}
