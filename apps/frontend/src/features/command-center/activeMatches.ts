import { api } from '../../core/apiClient';
import { useState } from 'react';
import type { MatchCatalogQuery, MatchCatalogPage } from '../../core/types';
import { validateMatches } from './presentation';

export const ACTIVE_MATCH_LIMIT = 500;

export function useCatalogReader() {
  const [pages] = useState(() => new Map<string, MatchCatalogPage>());
  return (params: MatchCatalogQuery, manual = false) => loadActiveMatches(params, pages, manual);
}

export async function loadActiveMatches(params: MatchCatalogQuery = {}, pages?: Map<string, MatchCatalogPage>, manual = false) {
  const limit = params.limit ?? ACTIVE_MATCH_LIMIT;
  const key = JSON.stringify(params);
  const previous = manual ? undefined : pages?.get(key);
  const response = await api.matches.active({ ...params, limit, ...(pages && { revision: previous?.revision || 'initial' }) });
  let matches: MatchCatalogPage['matches'];
  if ('unchanged' in response) {
    if (!response.unchanged || !previous?.revision || previous.revision !== response.revision) throw Error('赛程版本不符');
    matches = previous.matches;
  } else {
    matches = validateMatches(response.matches);
  }
  if (matches.some(match => typeof match.match_status !== 'string' || (match.match_num_str != null && typeof match.match_num_str !== 'string'))) {
    throw new Error('赛事状态或编号格式异常');
  }
  if (matches.some(match => (match.sale_status !== undefined && typeof match.sale_status !== 'string')
    || (match.result_status !== undefined && typeof match.result_status !== 'string')
    || (match.status_note != null && typeof match.status_note !== 'string'))) throw new Error('赛事证据格式异常');
  if (matches.length > limit || !Number.isSafeInteger(response.total) || response.total < matches.length
    || !Number.isSafeInteger(response.offset) || response.offset < 0
    || response.offset + matches.length > response.total
    || response.limit !== limit || !['current', 'history', 'day'].includes(response.scope)
    || !Number.isSafeInteger(response.started_total) || response.started_total < 0
    || typeof response.selected_in_scope !== 'boolean' || typeof response.selected_in_filter !== 'boolean'
    || !Array.isArray(response.leagues) || !response.leagues.every(value => typeof value === 'string')
    || !Array.isArray(response.statuses) || !response.statuses.every(value => typeof value === 'string')) {
    throw new Error('赛事数量格式异常');
  }
  const data = { ...response, matches };
  if (pages && response.revision) {
    pages.delete(key);
    pages.set(key, data);
    if (pages.size > 8) pages.delete(pages.keys().next().value!);
  }
  return data;
}

export function kickoffValue(time: string) {
  const normalized = time.replace(' ', 'T');
  return new Date(/[zZ]|[+-]\d{2}:?\d{2}$/.test(normalized) ? normalized : `${normalized}+08:00`).valueOf();
}
