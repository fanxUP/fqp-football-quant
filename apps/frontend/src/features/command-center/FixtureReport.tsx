import { useRef } from 'react';
import { api } from '../../core/apiClient';
import useReadOnlyResource from './useReadOnlyResource';

type SeasonSummary = {
  team: string;
  played: string;
  wins: string;
  draws: string;
  losses: string;
  goalsFor: string;
  goalsAgainst: string;
  pointsPerGame: string;
  goalsForPerGame: string;
  goalsAgainstPerGame: string;
};

function seasonSummary(line: string): SeasonSummary | null {
  if (!line.startsWith('- ')) return null;
  const marker = line.indexOf('。场均积分');
  if (marker < 0) return null;
  const recordStart = line.slice(0, marker).lastIndexOf('　');
  if (recordStart < 0) return null;

  const team = line.slice(2, recordStart).trim();
  const record = line.slice(recordStart + 1, marker).trim();
  const values = line.slice(marker).match(/。场均积分\s*\/\s*进球\s*\/\s*失球\s+(.+)$/)?.[1]
    ?.split(/\s*\/\s*/).map(value => value.trim());
  if (!team || !values?.length) return null;

  const season = record.match(/^(\d+)场(\d+)胜(\d+)平(\d+)负，进(\d+)失(\d+)$/);
  const averages = values.length === 1 && values[0] === '未知' ? ['未知', '未知', '未知'] : values;
  return {
    team,
    played: season?.[1] ?? '—',
    wins: season?.[2] ?? '—',
    draws: season?.[3] ?? '—',
    losses: season?.[4] ?? '—',
    goalsFor: season?.[5] ?? '—',
    goalsAgainst: season?.[6] ?? '—',
    pointsPerGame: averages[0] ?? '—',
    goalsForPerGame: averages[1] ?? '—',
    goalsAgainstPerGame: averages[2] ?? '—',
  };
}

export function Body({ markdown }: { markdown: string }) {
  return <article style={{ lineHeight: 1.7, overflowWrap: 'anywhere' }}>
    {markdown.split(/\n\n+/).map((block, i) => {
      const text = block.replace(/\*\*/g, '');
      if (text.startsWith('#')) return <h4 key={i}>{text.replace(/^#+ /, '')}</h4>;
      if (text.startsWith('|')) return <div key={i} style={{ overflowX: 'auto' }}>
        <table style={{ whiteSpace: 'nowrap', borderSpacing: '10px 5px' }}>
          <tbody>{text.trim().split('\n').filter(line => !line.startsWith('|---')).map((line, j) =>
            <tr key={j}>{line.split('|').slice(1, -1).map((v, k) =>
              j ? <td key={k}>{v}</td> : <th key={k}>{v}</th>)}</tr>)}</tbody>
        </table></div>;
      const lines = text.split('\n');
      const seasonRows = lines.map(seasonSummary).filter((row): row is SeasonSummary => row !== null);
      if (seasonRows.length > 0 && seasonRows.length === lines.length) {
        const headings = ['球队', '场次', '胜', '平', '负', '进球', '失球', '场均积分', '场均进球', '场均失球'];
        return <div key={i} className="fixture-report-table-wrap" style={{ overflowX: 'auto' }}>
          <table className="fixture-report-table" style={{ minWidth: 760, whiteSpace: 'nowrap', borderSpacing: '10px 5px' }}>
            <thead><tr>{headings.map(label => <th key={label}>{label}</th>)}</tr></thead>
            <tbody>{seasonRows.map(row => <tr key={row.team}>
              <th scope="row">{row.team}</th>
              <td>{row.played}</td><td>{row.wins}</td><td>{row.draws}</td><td>{row.losses}</td>
              <td>{row.goalsFor}</td><td>{row.goalsAgainst}</td>
              <td>{row.pointsPerGame}</td><td>{row.goalsForPerGame}</td><td>{row.goalsAgainstPerGame}</td>
            </tr>)}</tbody>
          </table>
        </div>;
      }
      return <p key={i} style={{ whiteSpace: 'pre-line' }}>{text}</p>;
    })}
  </article>;
}

// Display the last saved timeline row verbatim. Never compute picks from prices.
export function highlights(markdown: string) {
  const blocks = markdown.split(/\n\n+/);
  const table = blocks.find(x => x.startsWith('|阶段|截止时间|'));
  const row = table?.trim().split('\n').pop()?.split('|').slice(1,-1);
  const verdict = blocks.find(x => x.startsWith('**综合倾向'))?.replace(/\*\*/g,'');
  const basis = blocks.find(x => (x.includes('本季场均') && !x.startsWith('#')) || x.startsWith('近况基础版'));
  const original = blocks.find(x => x.includes('真实市场基线'));
  const value = blocks.find(x => x.startsWith('购买价值 ·'));
  return { value, row: row?.length === 7 && row[1].match(/^\d{4}-/) ? row : undefined, verdict, basis, original };
}

export function Summary({ id, polling = true }: { id: number; polling?: boolean }) {
  const prior = useRef<{ id: number; data: Awaited<ReturnType<typeof api.fixtureReport>> } | null>(null);
  const report = useReadOnlyResource(async () => {
    const last = prior.current?.id === id ? prior.current.data : null;
    const data = await api.fixtureReport('official', id, { revision: last?.revision });
    if (data.unchanged) {
      if (!last?.revision || last.revision !== data.revision) throw Error('报告版本不符');
      return last;
    }
    prior.current = { id, data };
    return data;
  }, 180000, polling, String(id));
  const data = report.data;
  const page = data?.pages[0];
  if (!page) return <p>{report.loading ? '读取判断…' : report.error ? '报告读取失败' : '独立报告待生成，可查看比赛详情核对已有资料'}</p>;
  const { row, verdict, basis, original, value } = highlights(page.markdown);
  return <>
    <small>{data.mode}{data.mode !== page.label && ' · '+page.label} {row?.[1]} {report.error && ' · 刷新失败，显示上次记录'}</small>
    {row && <div className="day-prob">
      <span>{data.mode === '历史回放' ? '回放模型' : '独立预测'} · <b>{row[3]}</b>　{row[2]}</span>
      <span>体彩去水　{row[4]}</span>
    </div>}
    {original && <p>{original}</p>}
    {value && <p>{value}</p>}
    <strong>{verdict || '请到作战室核对完整判断'}</strong>
    {basis && <p>{basis}</p>}
  </>;
}
