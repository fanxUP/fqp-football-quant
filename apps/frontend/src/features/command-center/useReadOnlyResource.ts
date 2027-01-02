import { useCallback, useEffect, useRef, useState } from 'react';
import useBackgroundRefresh from '../../shared/hooks/useBackgroundRefresh';
export interface ReadOnlyResource<T> { data: T | null; error: string | null; loading: boolean; refreshing?: boolean; receivedAt: number | null }

/** One polling owner per resource. Consumers retain evidence from the last successful GET. */
export default function useReadOnlyResource<T>(fetcher: (manual: boolean) => Promise<T>, interval = 30_000, polling = true, resourceKey = '') {
  const [state, setState] = useState<ReadOnlyResource<T>>({ data: null, error: null, loading: true, receivedAt: null });
  const mounted = useRef(false);
  const initializedKey = useRef<string | null>(null);
  const generation = useRef(0);
  const pending = useRef<object | null>(null);
  const nextAttempt = useRef(0);
  const failureCount = useRef(0);
  const fetchRef = useRef(fetcher);
  fetchRef.current = fetcher;
  const refresh = useCallback(async (manual = false) => {
    if (pending.current || (!manual && Date.now() < nextAttempt.current)) return;
    const attempt = {};
    const version = generation.current;
    pending.current = attempt;
    if (manual) setState(previous => ({ ...previous, refreshing: true }));
    try {
      const data = await fetchRef.current(manual);
      if (mounted.current && generation.current === version) {
        failureCount.current = 0; nextAttempt.current = 0;
        setState({ data, error: null, loading: false, receivedAt: Date.now() });
      }
    } catch (error) {
      if (mounted.current && generation.current === version) {
        failureCount.current += 1;
        nextAttempt.current = Date.now() + Math.min(60_000, interval * 2 ** (failureCount.current - 1));
        setState(previous => ({ ...previous, loading: false, refreshing: false, error: error instanceof Error ? error.message : '请求失败' }));
      }
    } finally { if (pending.current === attempt) pending.current = null; }
  }, [interval]);
  useEffect(() => {
    mounted.current = true;
    if (initializedKey.current !== resourceKey) {
      initializedKey.current = resourceKey;
      generation.current += 1;
      pending.current = null; nextAttempt.current = 0; failureCount.current = 0;
      setState({ data: null, error: null, loading: true, receivedAt: null });
      void refresh();
    }
    return () => { mounted.current = false; };
  }, [refresh, resourceKey]);
  const wasPolling = useRef(polling);
  useEffect(() => {
    if (polling && !wasPolling.current) void refresh();
    wasPolling.current = polling;
  }, [polling, refresh]);
  useBackgroundRefresh(() => refresh(), interval, polling);
  return { ...state, refresh: () => refresh(true) };
}
