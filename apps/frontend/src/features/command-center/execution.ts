export interface Execution {
  id: number; job_code: string; job_name: string; owner_agent: string; status: string;
  started_at: string | null; finished_at: string | null; duration_ms: number | null; retry_count: number;
}
export type ReferenceValue = number | string | boolean | number[] | string[] | References;
export interface References { [key: string]: ReferenceValue }
export interface ExecutionDetail extends Execution { input_refs: References; output_refs: References; has_error: boolean; error_summary: string | null; observed_at: string; trace_gap: string; upstream_run_ids: null }
function object(value: unknown): value is Record<string, unknown> { return value !== null && typeof value === 'object' && !Array.isArray(value); }
const validId = (value: unknown) => Number.isSafeInteger(value) && Number(value) > 0;
const text = (value: unknown) => typeof value === 'string' && value.length > 0 && value.length <= 200;
const time = (value: unknown) => value === null || (typeof value === 'string' && Number.isFinite(Date.parse(value)));
const validJob = (row: Record<string, unknown>) => ['job_code', 'job_name', 'owner_agent', 'status'].every(key => text(row[key])) && time(row.started_at) && time(row.finished_at) && (row.duration_ms === null || (typeof row.duration_ms === 'number' && Number.isFinite(row.duration_ms) && row.duration_ms >= 0)) && Number.isSafeInteger(row.retry_count) && Number(row.retry_count) >= 0;
export function parseDetail(value: unknown, id: number): ExecutionDetail {
  if (!object(value) || value.id !== id) throw new Error('执行 ID 不一致');
  if (!validJob(value) || !object(value.input_refs) || !object(value.output_refs) || typeof value.has_error !== 'boolean' || !text(value.observed_at) || !time(value.observed_at) || !text(value.trace_gap)) throw new Error('执行详情格式异常');
  return value as unknown as ExecutionDetail;
}
export function referenceRows(refs: References, prefix = ''): { key: string; value: string }[] {
  return Object.entries(refs).flatMap(([key, value]) => {
    const name = prefix ? `${prefix}.${key}` : key;
    return object(value) ? referenceRows(value as References, name) : [{ key: name, value: Array.isArray(value) ? value.join(', ') : String(value) }];
  });
}
