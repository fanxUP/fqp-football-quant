import { forecastEvidence, type Match } from './forecastEvidence';
import type { EvalModelSummary } from '../../core/types';

type Trend = NonNullable<EvalModelSummary['paired_trend']>;

function validPeriod(count: number, gap: number | null) {
  return Number.isSafeInteger(count) && count >= 0 && count <= 20 &&
    (count === 0 ? gap === null : gap != null && Number.isFinite(gap) && Math.abs(gap) <= count * 2);
}

function contributions(trend: Trend) {
  const rows = trend.leagues;
  if (!Array.isArray(rows) || !rows.length || rows.length > 40) return [];
  const names = new Set<string | null>();
  let before = 0, after = 0, previousGap = 0, recentGap = 0;
  for (const row of rows) {
    if (!row || names.has(row.league) ||
        (row.league !== null && (typeof row.league !== 'string' || !row.league.trim())) ||
        !validPeriod(row.previous_count, row.previous_gap) ||
        !validPeriod(row.recent_count, row.recent_gap) || !(row.previous_count + row.recent_count)) return [];
    names.add(row.league);
    before += row.previous_count;
    after += row.recent_count;
    previousGap += row.previous_gap ?? 0;
    recentGap += row.recent_gap ?? 0;
  }
  // Each overall mean is rounded separately to four decimals.
  if (before !== 20 || after !== 20 ||
      Math.abs(previousGap / 20 - trend.previous_model + trend.previous_market) > .00010001 ||
      Math.abs(recentGap / 20 - trend.recent_model + trend.recent_market) > .00010001) return [];
  return rows.map(row => ({
    ...row,
    impact: Number((((row.previous_gap ?? 0) - (row.recent_gap ?? 0)) / 20).toFixed(4)),
  })).sort((a, b) => a.impact - b.impact);
}

type League = NonNullable<Trend['leagues']>[number];

export function validatedMatches(row: League, trend: Trend, period: 'recent' | 'previous' = 'recent') {
  const matches = row[`${period}_matches`];
  const gap = row[`${period}_gap`];
  if (!Array.isArray(matches) || !matches.length || matches.length !== row[`${period}_count`]) return null;
  const ids = new Set<number>();
  let total = 0;
  for (const match of matches) {
    if (!match || !Number.isSafeInteger(match.match_id) || match.match_id <= 0 || ids.has(match.match_id) ||
        typeof match.date !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(match.date) ||
        match.date < trend.start || match.date > trend.end ||
        !['3', '1', '0'].includes(match.result) ||
        ![match.model, match.market].every(score => Number.isFinite(score) && score >= 0 && score <= 2) ||
        ![match.home, match.away].every(name => name === null || typeof name === 'string')) return null;
    ids.add(match.match_id);
    total += match.model - match.market;
  }
  if (gap === null || Math.abs(total - gap) > 1e-8) return null;
  return matches.map(match => ({
    ...match, league: row.league, gap: Number((match.model - match.market).toFixed(4)),
  })).sort((a, b) => b.gap - a.gap);
}

export function validPeriodScores(matches: Match[], trend: Trend, period: 'recent' | 'previous') {
  if (matches.length !== 20 || new Set(matches.map(m => m.match_id)).size !== 20) return false;
  for (const side of ['model', 'market'] as const) {
    const mean = matches.reduce((sum, m) => sum + m[side], 0) / matches.length;
    if (Math.abs(mean - trend[`${period}_${side}`]) > .00005001) return false;
  }

  return true;
}

export function verifiedWindow(matches: Match[], previous: Match[], trend: Trend) {
  const complete = (rows: Match[], period: 'recent' | 'previous') =>
    validPeriodScores(rows, trend, period) && rows.every(m => forecastEvidence(m)?.market);
  if (!complete(matches, 'recent')) return [];
  const all = [...matches, ...previous];
  return complete(previous, 'previous') && new Set(all.map(m => m.match_id)).size === 40 &&
    previous.every(old => matches.every(current => old.date <= current.date)) ? all : matches;
}

export function trendHistory(trend: Trend) {
  const rows = contributions(trend).map(row => ({ ...row, matches: validatedMatches(row, trend) }));
  const matches = rows.flatMap(row => row.matches ?? []);
  const previous = rows.flatMap(row => validatedMatches(row, trend, 'previous') ?? []);
  return { rows, matches, previous, history: verifiedWindow(matches, previous, trend) };
}
