import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import WarRoom from './WarRoom';
import { Portrait, rowsFor } from './Pitch';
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
it('prefers a local player photo and falls back to the mapped source id',()=>{
  const {container}=render(<Portrait id="123" localSrc="/api/war-room/assets/player/24"/>);
  const image=container.querySelector('img')!;
  expect(image.getAttribute('src')).toBe('/api/war-room/assets/player/24');
  fireEvent.error(image);
  expect(container.querySelector('img')?.getAttribute('src')).toContain('p123.png');
});
it('uses an athlete supplied ESPN headshot before a mapped player id',()=>{
  const source='https://a.espncdn.com/i/headshots/soccer/players/full/85400.png';
  const {container}=render(<Portrait id="123" providerSrc={source}/>);
  expect(container.querySelector('img')?.getAttribute('src')).toBe(source);
  fireEvent.error(container.querySelector('img')!);
  expect(container.querySelector('img')?.getAttribute('src')).toContain('p123.png');
});
it('rejects a provider headshot outside the ESPN image host',()=>{
  const {container}=render(<Portrait id="123" providerSrc="https://images.example.test/i/headshots/soccer/players/full/85400.png"/>);
  expect(container.querySelector('img')?.getAttribute('src')).toContain('p123.png');
});
it('uses the verified ESPN team id when a local badge is absent',()=>{
  const {container}=render(<Portrait badge id="315"/>);
  expect(container.querySelector('img')?.getAttribute('src')).toBe(
    'https://a.espncdn.com/i/teamlogos/soccer/500/315.png',
  );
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
  vi.mocked(api.fixtureReport).mockResolvedValueOnce({fixture_id:8,revision:'first',pages:[{label:'提前',markdown:'本场存档'}]});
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
  expect(api.fixtureReport).toHaveBeenCalledWith('fixture',9, expect.objectContaining({reportOnly:true}));
  const count = vi.mocked(api.roomBoard).mock.calls.length;
  vi.mocked(api.fixtureReport).mockResolvedValueOnce({revision:'first',unchanged:true,pages:[]});
  fireEvent.click(screen.getByText('上一场'));
  await screen.findByText('本场存档');
  expect(api.fixtureReport).toHaveBeenLastCalledWith('fixture',8,{reportOnly:true,revision:'first'});
  await screen.findByLabelText('Player 0 G');
  expect(api.roomBoard).toHaveBeenCalledTimes(count);
  vi.mocked(api.roomBoard).mockResolvedValueOnce(data);
  fireEvent.click(screen.getByText('刷新'));
  await waitFor(()=>expect(api.roomBoard).toHaveBeenCalledTimes(count+1));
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

it('shows collected pre-match and current-match statistics alongside the forecast',async()=>{
  setup();
  vi.mocked(api.roomBoard).mockResolvedValueOnce({...data,
    recent_stats:{home:{samples:4,shots:12.5,on_target:4.5,corners:5},away:{samples:3,shots:9}},
    stats:{home:{shots:10,on_target:5,corners:3},away:{shots:8,on_target:6,corners:5}},
    stats_source:'ESPN'});
  render(<WarRoom/>);
  expect((await screen.findAllByText('场均射门')).length).toBe(2);
  expect(screen.getByText('12.5')).toBeInTheDocument();
  expect(screen.getByRole('region',{name:'本场已保存技术统计'})).toBeInTheDocument();
  expect(screen.getByText('ESPN · 主客队身份已核验')).toBeInTheDocument();
  expect(screen.getByText('场均射正')).toBeInTheDocument();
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
  expect(api.fixtureReport).toHaveBeenCalledWith('fixture', 8, expect.objectContaining({reportOnly:true}));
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
  expect(api.fixtureReport).toHaveBeenCalledWith('official', 456, expect.objectContaining({reportOnly:true}));
});

it('uses verified season aggregates for the covered side only',async()=>{
  setup();
  vi.mocked(api.roomBoard).mockResolvedValueOnce({...data,season:{home:{played:3,points:4,goals:5,against:6}}});
  render(<WarRoom/>);
  expect(await screen.findByText('3 场 · 4 分')).toBeInTheDocument();
  expect(screen.getByText('进 5 球 · 失 6 球')).toBeInTheDocument();
  expect(screen.getAllByText('赛前已收录')).toHaveLength(1);
});
