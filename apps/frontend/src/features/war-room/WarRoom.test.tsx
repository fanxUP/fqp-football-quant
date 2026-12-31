import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import WarRoom from './WarRoom';
import { rowsFor } from './Pitch';
import { api } from '../../core/apiClient';
import type { Board, Game } from './types';

vi.mock('../../core/apiClient',()=>({api:{roomGames:vi.fn(),roomBoard:vi.fn(),fixtureReport:vi.fn()}}));

beforeEach(() => {
  window.history.replaceState({}, '', '/');
});

const starters=['G','LB','CD-L','CD-R','RB','LM','RM','AM-L','AM','AM-R','F'].map((position,i)=>({
  position,slot:String(i+1),source_key:'espn:'+i,name:'Player '+i
}));
it('groups verified lines and refuses incomplete, unknown or repeated players',()=>{
  const xi={formation:'4-2-3-1',starters};
  expect(rowsFor(xi).map(row=>row.length)).toEqual([1,4,2,3,1]);
  expect(rowsFor({starters}).map(row=>row.length)).toEqual([1,4,5,1]);
  expect(rowsFor({starters:starters.slice(1)})).toEqual([]);
  expect(rowsFor({starters:[starters[1],...starters.slice(1)]})).toEqual([]);
  expect(rowsFor({starters:[{...starters[0],position:'?'},...starters.slice(1)]})).toEqual([]);
});

const game:Game={home:'北港',away:'南城',teams:[10,20],official:null,fixture:8,kickoff:'2026-01-01T12:00:00',league:'联赛'};
const data:Board={fixture:8,teams:[10,20],kickoff:game.kickoff,live:{home:{starters}},post:{home:{starters,formation:'4-2-3-1'}},badges:{},injuries:{}};
function setup(){
  vi.mocked(api.roomGames).mockResolvedValue({day:'2026-01-01',matches:[game,{...game,fixture:9,home:'西城'}]});
  vi.mocked(api.fixtureReport).mockResolvedValue({pages:[]});
}
it('separates post-match formation and selection from prematch views and resets on switch',async()=>{
  setup();
  vi.mocked(api.roomBoard).mockResolvedValueOnce(data).mockResolvedValueOnce(null);
  render(<WarRoom/>);
  fireEvent.click(await screen.findByLabelText('Player 0 G'));
  expect(screen.getByText('关闭')).toBeInTheDocument();
  expect(screen.queryByText(/4-2-3-1/)).toBeNull();
  fireEvent.click(screen.getByText('查看赛后阵型'));
  expect(screen.getByText(/4-2-3-1/)).toBeInTheDocument();
  expect(screen.queryByText('关闭')).toBeNull();
  fireEvent.click(screen.getByText('下一场'));
  await screen.findByRole('heading', { name: '西城' });
  expect(screen.queryByLabelText('Player 0 G')).toBeNull();
  expect(api.fixtureReport).toHaveBeenCalledWith('fixture',9);
});
it('blocks mismatched team IDs and retains the independent report',async()=>{
  setup();
  vi.mocked(api.roomBoard).mockResolvedValueOnce({...data,teams:[20,10]});
  vi.mocked(api.fixtureReport).mockResolvedValueOnce({fixture_id:8,pages:[{label:'提前',markdown:'**综合倾向 主胜**'}]});
  render(<WarRoom/>);
  await waitFor(()=>expect(screen.getByText('本场阵容或身份核验失败。')).toBeInTheDocument());
  expect(screen.queryByLabelText('Player 0 G')).toBeNull();
  expect(screen.getAllByText('综合倾向 主胜').length).toBeGreaterThan(0);
});
it('keeps replay text separate from a real unlisted forecast',async()=>{
  setup();
  vi.mocked(api.roomBoard).mockResolvedValueOnce({...data,form:{samples:{},cutoff:'2026-01-01T09:00:00',prior_only:false,probabilities:{3:.55,1:.30,0:.15}}});
  vi.mocked(api.fixtureReport).mockResolvedValueOnce({fixture_id:8,mode:'历史回放',pages:[{label:'模拟',markdown:'**综合倾向 客胜**'}]});
  render(<WarRoom/>);
  expect(await screen.findByText('55.0% / 30.0% / 15.0%')).toBeInTheDocument();
  expect(screen.getByText('综合倾向 客胜')).toBeInTheDocument();
});

it('opens an explicit football fixture, restores its requested report version and review section',async()=>{
  window.history.replaceState({}, '', '/#/war-room?fixture=8&version=临场&section=review');
  setup();
  vi.mocked(api.roomBoard).mockResolvedValueOnce(data);
  vi.mocked(api.fixtureReport).mockResolvedValueOnce({fixture_id:8,pages:[
    {label:'提前',markdown:'## 10　赛后复盘\n\n提前版本正文'},
    {label:'临场',markdown:'## 10　赛后复盘\n\n临场版本正文'},
  ]});

  render(<WarRoom/>);

  expect(await screen.findByText('临场版本正文')).toBeInTheDocument();
  expect(api.roomGames).toHaveBeenCalledWith(undefined, undefined, 8);
  expect(api.roomBoard).toHaveBeenCalledWith(8);
  expect(api.fixtureReport).toHaveBeenCalledWith('fixture', 8);
  expect(screen.getByRole('button', { name: '临场' })).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(screen.getByRole('button', { name: '提前' }));
  expect(await screen.findByText('提前版本正文')).toBeInTheDocument();
  expect(window.location.hash).toContain('version=%E6%8F%90%E5%89%8D');
});

it('loads the report by original number when its match is missing from the catalog',async()=>{
  window.history.replaceState({}, '', '/#/war-room?official=456');
  vi.mocked(api.roomGames).mockResolvedValue({day:null,matches:[]});
  vi.mocked(api.fixtureReport).mockResolvedValue({official_id:456,pages:[]});

  render(<WarRoom/>);

  expect(await screen.findByText('此编号暂无单场报告')).toBeInTheDocument();
  expect(api.fixtureReport).toHaveBeenCalledWith('official', 456);
});
