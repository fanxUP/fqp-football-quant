import { useCallback, useEffect, useRef, useState } from 'react';

export interface MatchCenterState {
  query: string;
  league: string;
  status: string;
  sort: 'asc' | 'desc';
  page: number;
  selectedId: number | null;
  warning: string | null;
  scope: 'current' | 'history';
  historyDate: string;
  historyEnd: string;
  upcoming: boolean;
}

export function readMatchCenterState(hash = window.location.hash): MatchCenterState {
  const params = new URLSearchParams(hash.split('?')[1] ?? '');
  let invalid = false;
  function singleValue(field: string) {
    const values = params.getAll(field);
    if (values.length > 1) { invalid = true; return null; }
    return values[0] ?? null;
  }
  function positiveInteger(field: string, fallback: number | null) {
    const raw = singleValue(field);
    if (raw === null) return fallback;
    if (!/^[1-9]\d*$/.test(raw) || !Number.isSafeInteger(Number(raw))) {
      invalid = true; return fallback;
    }
    return Number(raw);
  }
  const selectedId = positiveInteger('match_id', null);
  const page = positiveInteger('page', 1)!;
  const sort = singleValue('sort') ?? 'asc';
  const scope = singleValue('scope') ?? 'current';
  if (scope !== 'current' && scope !== 'history') invalid = true;
  const upcoming = singleValue('upcoming');
  if (upcoming !== null && (upcoming !== '1' || scope !== 'current')) invalid = true;
  const today = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' }).format(new Date());
  const rawDate = singleValue('date') ?? today;
  const dateValid = /^\d{4}-\d{2}-\d{2}$/.test(rawDate) && Number.isFinite(Date.parse(rawDate)) && new Date(rawDate).toISOString().slice(0, 10) === rawDate;
  const historyDate = dateValid ? rawDate : today;
  const end = singleValue('date_to') ?? '';
  const validEnd = dateValid && /^\d{4}-\d{2}-\d{2}$/.test(end) && end >= historyDate
    && Number.isFinite(Date.parse(end)) && new Date(end).toISOString().slice(0, 10) === end;
  if (!dateValid || (end && !validEnd)) invalid = true;
  if (sort !== 'asc' && sort !== 'desc') invalid = true;
  return {
    query: singleValue('q') ?? '', league: singleValue('league') ?? '', status: singleValue('status') ?? '',
    sort: sort === 'desc' ? 'desc' : 'asc', page, selectedId,
    upcoming: scope === 'current' && upcoming === '1',
    scope: scope === 'history' ? 'history' : 'current', historyDate, historyEnd: validEnd ? end : '',
    warning: invalid ? '链接参数无效，已使用安全默认值；请核对筛选和比赛编号。' : null,
  };
}

export function matchCenterHash(state: MatchCenterState) {
  const params = new URLSearchParams();
  if (state.scope === 'current' && state.upcoming) params.set('upcoming', '1');
  if (state.query) params.set('q', state.query);
  if (state.league) params.set('league', state.league);
  if (state.status) params.set('status', state.status);
  if (state.sort !== 'asc') params.set('sort', state.sort);
  if (state.page !== 1) params.set('page', String(state.page));
  if (state.selectedId !== null) params.set('match_id', String(state.selectedId));
  if (state.scope === 'history') { params.set('scope', 'history'); params.set('date', state.historyDate); }
  if (state.scope === 'history' && state.historyEnd) params.set('date_to', state.historyEnd);
  const query = params.toString();
  return `#/matches${query ? `?${query}` : ''}`;
}

export default function useMatchCenterState() {
  const [state, setState] = useState(readMatchCenterState);
  const current = useRef(state);
  current.current = state;
  useEffect(() => {
    const restore = () => {
      if (window.location.hash.split('?')[0] !== '#/matches') return;
      const next = readMatchCenterState(); current.current = next; setState(next);
    };
    window.addEventListener('hashchange', restore);
    return () => window.removeEventListener('hashchange', restore);
  }, []);
  const update = useCallback((patch: Partial<MatchCenterState>) => {
    if (window.location.hash.split('?')[0] !== '#/matches') return;
    const next = { ...current.current, warning: null, ...patch };
    current.current = next;
    // Keep the current history entry ready for Back from match detail, without
    // adding an entry for every search keystroke or background page correction.
    window.history.replaceState(window.history.state, '', matchCenterHash(next));
    setState(next);
  }, []);
  return [state, update] as const;
}

export function matchFilters(state = readMatchCenterState()) {
  return matchCenterHash({ ...state, selectedId: null }).slice('#/matches'.length);
}

export function matchAnalysisHref(id: number, state = readMatchCenterState()) {
  return `#/analysis?section=pre_match&match=${id}${matchFilters(state).replace('?', '&')}`;
}
