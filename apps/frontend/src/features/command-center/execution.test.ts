import { describe, expect, it } from 'vitest';
import { parseDetail, referenceRows } from './execution';
const job = { id: 9, job_code: 'prediction', job_name: '预测', owner_agent: 'model_agent', status: 'running', started_at: '2026-10-08T00:00:00Z', finished_at: null, duration_ms: null, retry_count: 0 };
describe('execution evidence', () => {
  it('rejects wrong execution ID and preserves valid zero counts', () => {
    const detail = { ...job, input_refs: {}, output_refs: { result: { predictions: 0 } }, observed_at: '2026-10-08T00:00:00Z', has_error: false, upstream_run_ids: null, trace_gap: '未记录' };
    expect(() => parseDetail(detail, 10)).toThrow('执行 ID 不一致');
    expect(referenceRows(parseDetail(detail, 9).output_refs)).toContainEqual({ key: 'result.predictions', value: '0' });
  });
});
