import type { ReadOnlyResource } from '../features/command-center/useReadOnlyResource';
import { formatTimestamp } from '../shared/utils';

/** Receipt time describes this GET, not the source's generation time. */
export default function ReadEvidenceStatus({ resource, label, note }: {
  resource: ReadOnlyResource<unknown> & { refresh: () => Promise<void> };
  label: string;
  note?: string;
}) {
  const { receivedAt, error, loading, refreshing } = resource;
  const iso = receivedAt === null ? '' : new Date(receivedAt).toISOString();
  const received = iso && formatTimestamp(iso);
  const today = formatTimestamp(new Date().toISOString()).slice(0, 10);
  const time = !error && received.startsWith(today) ? received.slice(11) : received;
  return <div className="be-status">
    <div className="be-read-info">
      {note && <div>{note}</div>}
      {received && <time dateTime={iso} title={`北京时间 ${received}，仅表示页面读取时间`}>
        {error ? '上次读取成功' : '页面读取'} {time}（北京时间）
      </time>}
      {!received && loading && !error && '读取中…'}
      {error && <div role="alert" className="be-error">
        <strong>{resource.data === null ? '暂时读不到数据，请点击刷新重试。' : '刷新失败，仍显示上次的结果，可能已过时。'}</strong>
        <details><summary>查看失败原因</summary>{error}</details>
      </div>}
    </div>
    <button type="button" disabled={loading || refreshing} onClick={() => void resource.refresh()}>{label}{refreshing && '中…'}</button>
  </div>;
}
