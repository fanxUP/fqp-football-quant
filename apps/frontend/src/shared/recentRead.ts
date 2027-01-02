// One owner per mounted view. Never retain a failed request or evict its replacement.
export function recentRead<T>(capacity = 8, ttl = 30000) {
  const entries = new Map<string, { at: number; value: Promise<T> }>();
  return (key: string, load: () => Promise<T>, valid: (result: T) => boolean = result => result != null) => {
    const entry = entries.get(key);
    if (entry && Date.now() - entry.at < ttl) return entry.value;
    const value = load();
    entries.delete(key);
    entries.set(key, { at: Date.now(), value });
    if (entries.size > capacity) entries.delete(entries.keys().next().value!);
    const discard = () => { if (entries.get(key)?.value === value) entries.delete(key); };
    value.then(result => { if (!valid(result)) discard(); }, discard);
    return value;
  };
}
