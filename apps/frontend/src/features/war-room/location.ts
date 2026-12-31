export const roomParams = () => new URLSearchParams(location.hash.split('?')[1]);

export function roomHref(changes: Record<string, string | null>) {
  const params = roomParams();
  for (const [key,value] of Object.entries(changes)) {
    if (value) params.set(key,value);
    else params.delete(key);
  }
  return location.hash.split('?')[0] + '?' + params.toString();
}

export function remember(changes: Record<string, string | null>) {
  if (location.hash.startsWith('#/war-room')) history.replaceState(history.state,'',roomHref(changes));
}

export function positiveId(raw:string) {
  return /^[1-9]\d*$/.test(raw) && Number.isSafeInteger(Number(raw)) ? Number(raw) : undefined;
}
