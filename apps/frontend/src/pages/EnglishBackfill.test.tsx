import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import EnglishBackfill from './EnglishBackfill';

const load = vi.hoisted(() => vi.fn());
vi.mock('../core/apiClient', () => ({api:{ops:{englishBackfill:load}}}));
const group = {league:'英超',season:'2026-2027',fixtures:5,scores:3,eligible:2,evidence:0,
  pages:18,target:2,downloaded:2,checked:2,passed:2,published:null,
  europe:18,asian:8,overunder:8,parsed:34,quotes:500,issues:[]};

it('按联赛和赛季筛选时分开统计下载、核验、正式库和异常', async () => {
  load.mockResolvedValue({available:true,groups:[group,{...group, league:'英冠',season:'2025-2026',
    passed:1,issues:[{mid:'2798227',kickoff:'2025-12-06 04:10:00',errors:['开赛时间缺失或冲突']}]}],
    auditAt:'2026-12-28T03:00:00Z',downloadAt:'2026-12-28T03:01:00Z',etaMinutes:null});
  render(<EnglishBackfill/>);
  expect(await screen.findByText('3 / 4')).toBeVisible();
  expect(screen.getByText(/正式赔率库 暂无法核实/)).toBeVisible();
  fireEvent.click(screen.getByText(/异常明细/));
  expect(screen.getByText('开赛时间缺失或冲突')).toBeVisible();
  expect(screen.getByRole('link',{name:/导出/})).toHaveAttribute('download','赔率异常.csv');
  fireEvent.change(screen.getByLabelText('联赛'),{target:{value:'英超'}});
  expect(screen.queryByText(/开赛时间/)).toBeNull();
  expect(screen.getByRole('progressbar',{name:'全部 17 组通过'})).toHaveAttribute('value','2');
  fireEvent.change(screen.getByLabelText('联赛'),{target:{value:''}});
  fireEvent.change(screen.getByLabelText('赛季'),{target:{value:'2025-2026'}});
  expect(screen.getByRole('progressbar',{name:'全部 17 组通过'})).toHaveAttribute('value','1');
});

it('缺报表保留比分，不显示虚假的零进度', async () => {
  load.mockResolvedValue({available:false,groups:[group]});
  render(<EnglishBackfill/>);
  expect(await screen.findByRole('alert')).toHaveTextContent('暂无法核实进度');
  expect(screen.getByText(/符合比分模拟训练条件/)).toBeVisible();
  expect(screen.queryByRole('progressbar')).toBeNull();
});

it('区分完整、部分入库和有效组数', async () => {
  load.mockResolvedValue({available:true,groups:[{...group,passed:1,published:1,partial:1,publishedGroups:31}],
    auditAt:'2026-12-28T03:00:00Z',downloadAt:'2026-12-28T03:01:00Z',etaMinutes:null});
  render(<EnglishBackfill/>);
  expect(await screen.findByText(/正式赔率库 完整 1 场.*部分入库 1 场.*已入库 31 \/ 34 组/)).toBeVisible();
});

it('独立展示跨赛事已入库数据和页面缺项', async () => {
  load.mockResolvedValue({available:false,groups:[group],details:{
    target:10,counts:{stats:6,lineups:3,appearances:2,injuries:0,events:1},
    pages:3,used:100,budget:100,reported:1,bulk:4,
    issues:[{mid:'123',title:'甲 vs 乙',errors:['未取得有效出场分钟']}]}});
  render(<EnglishBackfill/>);
  expect(await screen.findByRole('progressbar',{name:'技术统计'})).toHaveAttribute('value','6');
  expect(screen.getByText(/额度已用完/)).toBeVisible();
  fireEvent.click(screen.getByText(/球探页面异常/));
  expect(screen.getByText('未取得有效出场分钟')).toBeVisible();
});

it('当季伤停快照与历史覆盖分列，显示轮次异常和补充统计', async () => {
  load.mockResolvedValue({available:false,groups:[group],details:{
    target:10,counts:{stats:6,lineups:3,appearances:2,injuries:0,events:1},
    pages:3,used:1,budget:100,reported:1,bulk:4,espn:2,reconstructed:1,
    report:{at:"2026-12-28T12:00:00Z",status:"完成",requests:8,pending:8,issues:[{mid:"999",title:"甲 vs 乙",reason:"球队尚未映射"}]},
    seasonUpdate:{at:'2026-12-28T13:00:00Z',weeks:[1,2],errors:[[2,'Timeout']],status:{i:9,d:2,s:1}},
    issues:[],gaps:[]}});
  render(<EnglishBackfill/>);
  expect(await screen.findByText(/当前快照含伤病 9 人/)).toBeVisible();
  expect(screen.getByRole('progressbar',{name:'伤停记录'})).toHaveAttribute('value','0');
  expect(screen.getByText(/ESPN 补充统计 2 场/)).toBeVisible();
  expect(screen.getByText(/阵容与分钟均已入库 2 \/ 10/)).toBeVisible();
  fireEvent.click(screen.getByText(/阵容回填异常/));
  fireEvent.click(screen.getByText(/球队尚未映射/));
  expect(screen.getByText(/甲 vs 乙 · 球探 #999/)).toBeVisible();
  expect(screen.getByText(/更新异常 · 2 · Timeout/)).toBeVisible();
});
