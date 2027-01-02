import { useEffect, useRef } from 'react';

const DEFAULT_REFRESH_INTERVAL_MS = 30_000;

/** Refresh live data without replacing the page's initial loading state. */
export default function useBackgroundRefresh(
  refresh: () => void | Promise<void>,
  intervalMs = DEFAULT_REFRESH_INTERVAL_MS,
  enabled = true,
) {
  const refreshRef = useRef(refresh);
  const refreshingRef = useRef(false);

  useEffect(() => {
    refreshRef.current = refresh;
  }, [refresh]);

  useEffect(() => {
    if (!enabled) return;
    let due = Date.now() + intervalMs;
    const run = async (scheduled: boolean) => {
      if (refreshingRef.current || document.visibilityState === 'hidden') return;
      if (!scheduled && Date.now() < due) return;
      due = Date.now() + intervalMs;
      window.clearInterval(timer);
      timer = window.setInterval(tick, intervalMs);
      refreshingRef.current = true;
      try {
        await refreshRef.current();
      } finally {
        refreshingRef.current = false;
      }
    };
    const trigger = () => { void run(false).catch(() => undefined); };
    const tick = () => { void run(true).catch(() => undefined); };
    let timer = window.setInterval(tick, intervalMs);
    window.addEventListener('focus', trigger);
    document.addEventListener('visibilitychange', trigger);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('focus', trigger);
      document.removeEventListener('visibilitychange', trigger);
    };
  }, [intervalMs, enabled]);
}
