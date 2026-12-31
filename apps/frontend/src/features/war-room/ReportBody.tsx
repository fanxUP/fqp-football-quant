import { useEffect } from 'react';
import { roomParams, remember, roomHref } from './location';
import { Body as MarkdownBody } from '../command-center/FixtureReport';

type ReportSection = { id: string; title: string; blocks: string[] };
type TableRow = string[];
type MatchRecord = { played: string; wins: string; draws: string; losses: string; goalsFor: string; goalsAgainst: string };

function splitReport(markdown: string) {
  const intro: string[] = [];
  const sections: ReportSection[] = [];
  let title = '';
  let current: ReportSection | undefined;

  for (const block of markdown.trim().split(/\n\n+/).filter(Boolean)) {
    if (block.startsWith('# ')) {
      title = block.replace(/^#\s+/, '');
    } else if (block.startsWith('## ')) {
      current = { id: `war-report-section-${sections.length + 1}`, title: block.replace(/^##\s+/, ''), blocks: [] };
      sections.push(current);
    } else if (current) {
      current.blocks.push(block);
    } else {
      intro.push(block);
    }
  }
  return { title, intro, sections };
}

function cells(line: string): string[] {
  return line.split('|').slice(1, -1).map(value => value.trim());
}

function markdownRows(block: string): TableRow[] {
  return block.split('\n')
    .filter(line => line.startsWith('|') && !/^\|\s*:?-{3,}/.test(line))
    .map(cells);
}

function table(headers: string[], rows: TableRow[], className = '', numericColumns: number[] = [], centeredColumns: number[] = [], columnWidths?: string[]) {
  const numeric = new Set(numericColumns);
  const centered = new Set(centeredColumns);
  const columnClass = (index: number) => numeric.has(index) ? 'wr-col-number' : centered.has(index) ? 'wr-col-center' : undefined;
  return <div className="wr-report-table-wrap"><table className={'wr-report-table '+className}>
    {columnWidths && <colgroup>{columnWidths.map((width, index) => <col key={index} style={{ width }}/>)}</colgroup>}
    <thead><tr>{headers.map((header, index) => <th className={columnClass(index)} key={index} scope="col">{header}</th>)}</tr></thead>
    <tbody>{rows.map((row, rowIndex) => <tr key={rowIndex}>{row.map((value, index) =>
      index === 0 ? <th key={index} scope="row">{value || '—'}</th> : <td className={columnClass(index)} key={index}>{value || '—'}</td>)}</tr>)}</tbody>
  </table></div>;
}

function outcomes(value: string): string[] {
  const values = value.split(/\s*\/\s*/);
  return values.length === 3 ? values : [value || '—', '—', '—'];
}

function timelineTable(block: string) {
  const rows = markdownRows(block);
  const header = rows[0];
  if (!header || header.length !== 7 || !header[0].includes('阶段') || !header[2].includes('概率')) return null;
  const body = rows.slice(1).filter(row => row.length === 7).map(row => [
    row[0], row[1], ...outcomes(row[2]), row[3], ...outcomes(row[4]), row[5], row[6],
  ]);
  return table(['阶段', '截止时间', '模型主胜', '模型平局', '模型客胜', '模型方向', '体彩主胜', '体彩平局', '体彩客胜', '综合判断', '购买'], body, 'wr-report-timeline', [2, 3, 4, 6, 7, 8]);
}

function matchRecord(value: string): MatchRecord {
  const match = value.match(/^(\d+)场(\d+)胜(\d+)平(\d+)负，进(\d+)失(\d+)$/);
  return {
    played: match?.[1] ?? '—', wins: match?.[2] ?? '—', draws: match?.[3] ?? '—',
    losses: match?.[4] ?? '—', goalsFor: match?.[5] ?? '—', goalsAgainst: match?.[6] ?? '—',
  };
}

function teamAndRecord(line: string, marker: string) {
  const start = line.lastIndexOf('- ');
  const end = line.indexOf(marker, start + 2);
  if (start < 0 || end < 0) return null;
  const prefix = line.slice(start + 2, end);
  const separator = prefix.lastIndexOf('　');
  if (separator < 0) return null;
  const recordText = prefix.slice(separator + 1).trim();
  return { team: prefix.slice(0, separator).trim(), recordText, record: matchRecord(recordText), rest: line.slice(end + marker.length).trim() };
}

function recentTable(block: string) {
  const lines = block.split('\n');
  const parsed = lines.map(line => {
    const item = teamAndRecord(line, '。场均净射正');
    if (!item) return null;
    const coverage = item.rest.match(/覆盖(\d+)场/);
    return [item.team, item.record.played, item.record.wins, item.record.draws, item.record.losses,
      item.record.goalsFor, item.record.goalsAgainst, item.rest.replace(/（覆盖\d+场）/, '').trim(), coverage?.[1] ?? '未知'];
  }).filter((row): row is string[] => row !== null);
  if (!parsed.length) return null;
  const detail = lines.filter(line => !line.includes('。场均净射正')).join('\n');
  return <>{table(['球队', '场次', '胜', '平', '负', '进球', '失球', '场均净射正', '覆盖场数'], parsed, '', [1, 2, 3, 4, 5, 6, 7, 8])}
    {detail && (bulletBlock(detail) ?? <MarkdownBody markdown={detail}/>)}</>;
}

function contextTable(block: string) {
  const parsed = block.split('\n').map(line => {
    const item = teamAndRecord(line, '。距上场');
    if (!item) return null;
    const record = matchRecord(item.recordText.replace(/^同主客场表现\s*/, ''));
    return [item.team, record.played, record.wins, record.draws, record.losses,
      record.goalsFor, record.goalsAgainst, item.rest];
  }).filter((row): row is string[] => row !== null);
  return parsed.length === block.split('\n').length
    ? table(['球队', '主客场场次', '胜', '平', '负', '进球', '失球', '距上场'], parsed, '', [1, 2, 3, 4, 5, 6, 7])
    : null;
}

function tacticsCards(block: string) {
  if (!block.includes('阵型仅作线索')) return null;
  const pieces = block.split('。');
  const caution = pieces.pop() ?? '';
  const teams = pieces.map(piece => {
    const separator = piece.indexOf('　');
    return separator > 0 ? [piece.slice(0, separator).trim(), piece.slice(separator + 1).trim()] : null;
  }).filter((row): row is string[] => row !== null);
  return teams.length === 2 ? <>
    <div className="wr-report-team-pair">{teams.map(([team, detail]) =>
      <div key={team}><strong>{team}</strong><span>{detail || '未知'}</span></div>)}</div>
    <p className="wr-report-caveat">{caution}</p>
  </> : null;
}

function headToHead(block: string) {
  const prefix = '主队过往交锋　';
  if (!block.startsWith(prefix)) return null;
  const record = matchRecord(block.slice(prefix.length).trim());
  return table(['对阵样本', '场次', '主队胜', '平', '客队胜', '主队进球', '主队失球'], [[
    '历史交锋', record.played, record.wins, record.draws, record.losses, record.goalsFor, record.goalsAgainst,
  ]], '', [1, 2, 3, 4, 5, 6]);
}

function playerRiskRow(line: string, team: string) {
  const match = line.match(/^\s*-\s*(常用首发|球员)\s+(.+?)（(\d+)次首发，(\d+)分钟）(停赛提示|伤病提示|出场存疑)。(.+)$/);
  return match ? [team || '—', match[1], match[2], match[3], match[4], match[5], match[6]] : null;
}

function playerRiskTable(block: string) {
  const rows: string[][] = [];
  const other: string[] = [];
  let team = '';
  for (const line of block.split('\n')) {
    const teamHeader = line.match(/^\s*-\s*(.+?)\s+·\s+FPL 消息/);
    if (teamHeader) team = teamHeader[1].trim();
    const risk = playerRiskRow(line, team);
    if (risk) rows.push(risk);
    else other.push(line);
  }
  if (!rows.length) return null;
  return <>{table(['球队', '角色', '球员', '赛季首发', '出场分钟', '风险提示', '来源说明'], rows, '', [3, 4])}
    {other.length > 0 && (bulletBlock(other.join('\n')) ?? <MarkdownBody markdown={other.join('\n')}/>)}</>;
}

function reviewStageRow(line: string) {
  const match = line.match(/^\s*-\s*(.+?)　原方向(.+?)，实际结果概率 (.+?)，Brier 分数 (.+?)（越低越好），(综合回放|综合判断)(命中|未中)。$/);
  return match ? [match[1], match[2], match[3], match[4], match[5] + match[6]] : null;
}

function marketReviewRow(line: string) {
  const match = line.match(/^\s*-\s*(.+?)首选(.+?)，实际赛果去水概率 (.+?)，较初始变化 (.+)。$/);
  return match ? [match[1], match[2], match[3], match[4]] : null;
}

function splitTriplet(value: string): string[] | null {
  const values = value.split(/\s*\/\s*/);
  return values.length === 3 ? values : null;
}

function marketDataBlock(block: string) {
  const officialRows: string[][] = [];
  const probabilityRows: string[][] = [];
  const quoteRows: string[][] = [];
  const other: string[] = [];
  for (const line of block.split('\n')) {
    const official = line.match(/^\s*-\s*体彩(.+?)　(.+?) → (.+?)（(.+?)）$/);
    if (official) {
      const first = splitTriplet(official[2]);
      const last = splitTriplet(official[3]);
      if (first && last) {
        officialRows.push([`${official[1]}（${official[4]}）`, ...first, ...last]);
        continue;
      }
    }
    const probability = line.match(/^\s*-\s*(.+?)去水概率（(\d+)家）　(.+?) → (.+)$/);
    if (probability) {
      const first = splitTriplet(probability[3]);
      const last = splitTriplet(probability[4]);
      if (first && last) {
        probabilityRows.push([probability[1], probability[2], ...first, ...last]);
        continue;
      }
    }
    const quote = line.match(/^\s*-\s*(.+?)（公司 (.+?)）　(.+?) → (.+?)，(.+?)（(.+?)）$/);
    if (quote) {
      const first = splitTriplet(quote[3]);
      const last = splitTriplet(quote[4]);
      if (first && last) {
        quoteRows.push([quote[1], quote[2], ...first, ...last, quote[5], quote[6]]);
        continue;
      }
    }
    other.push(line);
  }
  if (!officialRows.length && !probabilityRows.length && !quoteRows.length) return null;
  return <>
    {officialRows.length > 0 && table(['体彩玩法 / 报价时间', '初始主胜', '初始平局', '初始客胜', '最新主胜', '最新平局', '最新客胜'], officialRows, 'wr-report-odds wr-report-odds-official', [1, 2, 3, 4, 5, 6])}
    {probabilityRows.length > 0 && table(['市场基准', '样本公司', '初始主胜', '初始平局', '初始客胜', '最新主胜', '最新平局', '最新客胜'], probabilityRows, 'wr-report-odds wr-report-odds-probability', [1, 2, 3, 4, 5, 6, 7])}
    {quoteRows.length > 0 && table(['玩法', '公司', '初始主胜', '初始平局', '初始客胜', '最新主胜', '最新平局', '最新客胜', '方向', '报价时间'], quoteRows, 'wr-report-odds wr-report-odds-company', [2, 3, 4, 5, 6, 7])}
    {other.length > 0 && (bulletBlock(other.join('\n')) ?? <MarkdownBody markdown={other.join('\n')}/>)}</>;
}

function pairedStatsRow(line: string) {
  const match = line.match(/^\s*-\s*(.+?)（主 \/ 客）　(.+)$/);
  if (!match) return null;
  const values = match[2].split(/\s*\/\s*/);
  return [match[1], values[0] ?? '未知', values[1] ?? '未知'];
}

function reviewBlock(block: string) {
  const lines = block.split('\n');
  const stageRows: string[][] = [];
  const marketRows: string[][] = [];
  const statsRows: string[][] = [];
  const eventRows: string[][] = [];
  const other: string[] = [];
  for (const line of lines) {
    const stage = reviewStageRow(line);
    const market = marketReviewRow(line);
    const stats = pairedStatsRow(line);
    const event = line.match(/^\s*-\s*([^　]+)　(.+?)，比分 (.+)$/);
    if (stage) stageRows.push(stage);
    else if (market) marketRows.push(market);
    else if (stats) statsRows.push(stats);
    else if (event) eventRows.push([event[1], event[2], event[3]]);
    else other.push(line);
  }
  if (!stageRows.length && !marketRows.length && !statsRows.length && !eventRows.length) return null;
  const reviewWidths = ['18%', '20%', '22%', '18%', '22%'];
  return <>
    {stageRows.length > 0 && table(['阶段', '模型方向', '实际结果概率', 'Brier 分数', '综合结果'], stageRows, 'wr-report-review', [2, 3], [], reviewWidths)}
    {marketRows.length > 0 && table(['市场', '首选方向', '实际赛果概率', '较初始变化', ''], marketRows.map(row => [...row, '']), 'wr-report-review', [2, 3], [], reviewWidths)}
    {statsRows.length > 0 && table(['指标', '主队', '客队'], statsRows, '', [], [1, 2])}
    {eventRows.length > 0 && table(['时间', '比赛事件', '比分'], eventRows, 'wr-report-events', [], [2])}
    {other.length > 0 && (bulletBlock(other.join('\n')) ?? <MarkdownBody markdown={other.join('\n')}/>)}</>;
}

const triplet = /[+-]?\d+(?:\.\d+)?%?(?:\s*\/\s*[+-]?\d+(?:\.\d+)?%?){2}/g;
const tripletValue = /^[+-]?\d+(?:\.\d+)?%?(?:\s*\/\s*[+-]?\d+(?:\.\d+)?%?){2}$/;

function readableText(text: string) {
  const pieces = text.split(triplet);
  const values = text.match(triplet) ?? [];
  return pieces.map((piece, index) => <span key={index}>{piece}{values[index] && tripletValue.test(values[index]) &&
    <span className="wr-report-outcomes">{outcomes(values[index]).map((value, item) =>
      <span key={item}><small>{['主胜', '平局', '客胜'][item]}</small><b>{value}</b></span>)}</span>}</span>);
}

function bulletBlock(block: string) {
  const lines = block.split('\n');
  if (!lines.length || !lines.every(line => /^\s*-\s+/.test(line))) return null;
  return <ul className="wr-report-bullets">{lines.map((line, index) => {
    const nested = /^\s{2,}-/.test(line);
    const value = line.replace(/^\s*-\s+/, '').replace(/\*\*/g, '');
    const separator = value.indexOf('　');
    const label = separator > 0 ? value.slice(0, separator) : '';
    const detail = label ? value.slice(separator + 1) : value;
    return <li className={nested ? 'is-nested' : ''} key={index}>
      {label && <strong>{label}</strong>}<span>{readableText(detail)}</span>
    </li>;
  })}</ul>;
}

function renderBlock(block: string, sectionTitle: string, index: number) {
  if (block.startsWith('|')) {
    return timelineTable(block) ?? <MarkdownBody key={index} markdown={block}/>;
  }
  if (block.includes('场均积分 / 进球 / 失球')) return <MarkdownBody key={index} markdown={block}/>;
  if (/^\*\*[^*]+\*\*$/.test(block.trim())) return <h5 className="wr-report-subtitle" key={index}>{block.replace(/\*/g, '')}</h5>;
  if (sectionTitle.startsWith('5　')) return playerRiskTable(block) ?? bulletBlock(block) ?? <MarkdownBody key={index} markdown={block}/>;
  if (sectionTitle.startsWith('4　')) return recentTable(block) ?? bulletBlock(block) ?? <MarkdownBody key={index} markdown={block}/>;
  if (sectionTitle.startsWith('8　')) return contextTable(block) ?? bulletBlock(block) ?? <MarkdownBody key={index} markdown={block}/>;
  if (sectionTitle.startsWith('10　') && block.includes('**全场')) return <div className="wr-report-score" key={index}>{readableText(block.replace(/\*\*/g, ''))}</div>;
  if (sectionTitle.startsWith('10　') && block.startsWith('**偏差与复查**')) return <div className="wr-report-diagnosis" key={index}>
    <strong>偏差与复查</strong><span>{readableText(block.replace(/^\*\*偏差与复查\*\*\s*/, ''))}</span>
  </div>;
  if (sectionTitle.startsWith('10　')) return reviewBlock(block) ?? bulletBlock(block) ?? <MarkdownBody key={index} markdown={block}/>;
  if (sectionTitle.startsWith('9　')) {
    const stats = pairedStatsRow(block);
    return stats ? table(['指标', '主队', '客队'], [stats], '', [], [1, 2]) : marketDataBlock(block) ?? bulletBlock(block) ?? <MarkdownBody key={index} markdown={block}/>;
  }
  if (sectionTitle.startsWith('6　')) return tacticsCards(block) ?? bulletBlock(block) ?? <MarkdownBody key={index} markdown={block}/>;
  if (sectionTitle.startsWith('7　')) return headToHead(block) ?? bulletBlock(block) ?? <MarkdownBody key={index} markdown={block}/>;
  return bulletBlock(block) ?? <MarkdownBody key={index} markdown={block}/>;
}

function introCard(block: string, index: number) {
  const text = block.replace(/\*\*/g, '');
  const tone = text.startsWith('综合倾向') ? 'decision' : text.startsWith('购买价值') ? 'value' : 'neutral';
  return <div className={'wr-report-lead '+tone} key={index}>{bulletBlock(text) ?? readableText(text)}</div>;
}

export default function ReportBody({ markdown }: { markdown: string }) {
  const report = splitReport(markdown);
  const target = roomParams().get('section');
  const sectionKey = (s: ReportSection) => /^10[　 ]|^赛后复盘/.test(s.title) ? 'review' : s.id;
  const active = report.sections.find(s => sectionKey(s) === target)?.id;
  useEffect(() => {
    if (active) document.getElementById(active)?.scrollIntoView?.({block:'start'});
  }, [active, markdown]);
  return <div className="wr-report-body">
    {target && !active && <p role="status">{target==='review'?'此版本暂无赛后复盘':'此版本没有指定章节'}</p>}
    {report.title && <h3 className="wr-report-match-title">{report.title}</h3>}
    {report.intro.length > 0 && <div className="wr-report-overview">{report.intro.map(introCard)}</div>}
    {report.sections.length > 0 && <nav className="wr-report-nav" aria-label="完整报告章节">
      {report.sections.map(section => <a key={section.id} href={roomHref({section:sectionKey(section)})} onClick={event => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        remember({section:sectionKey(section)});
        document.getElementById(section.id)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }}>{section.title.replace(/^\d+　/, '')}</a>)}
    </nav>}
    <div className="wr-report-sections">{report.sections.map(section => {
      const number = section.title.match(/^(\d+)/)?.[1];
      return <section className="wr-report-section" id={section.id} aria-labelledby={section.id+'-title'} key={section.id}>
        <header><span>{number ? number.padStart(2, '0') : '时序'}</span><h4 id={section.id+'-title'}>{section.title.replace(/^\d+　/, '')}</h4></header>
        <div className="wr-report-section-body">{section.blocks.map((block, index) =>
          <div className="wr-report-block" key={index}>{renderBlock(block, section.title, index)}</div>)}</div>
      </section>;
    })}</div>
  </div>;
}
