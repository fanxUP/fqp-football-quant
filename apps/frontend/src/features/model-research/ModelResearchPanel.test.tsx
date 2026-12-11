import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import ModelResearchPanel from './ModelResearchPanel';
import { bindingGraph, predictionGraph } from './research';
import type { Prediction } from '../../core/types';
const mocks=vi.hoisted(()=>({overview:vi.fn(),bindings:vi.fn(),groupContext:vi.fn(),history:vi.fn()}));
vi.mock('../../core/apiClient',()=>({api:{modelOverview:mocks.overview,modelProviders:{bindings:mocks.bindings},predictionGroupFeatureContext:mocks.groupContext,researchPredictions:mocks.history}}));
vi.mock('./ResearchScene',()=>({default:({graph,selectedKey,active,onSelect,onFailure}:{graph:{nodes:{key:string}[]};selectedKey:string|null;active:boolean;onSelect:(key:string)=>void;onFailure:()=>void})=><div data-testid="mock-research" data-selected={selectedKey} data-active={String(active)}>{graph.nodes.map(node=><button key={node.key} onClick={()=>onSelect(node.key)}>模拟节点 {node.key}</button>)}<button onClick={()=>onSelect('forged')}>模拟未知节点</button><button onClick={onFailure}>模拟中断</button></div>}));
const prediction=(id=1,model_name='elo_rating'):Prediction=>({id,model_name,match_id:101,play_type:'spf',option_code:'3',predict_time:'2026-10-09T09:00:00',raw_model_probability:0,model_probability:0,feature_adjusted:false,market_probability:null,fair_odds:null,ev:-1,confidence:0,home_team:'甲',away_team:'乙',research_evidence:{model_version_id:id+10,model_version:'old-v1',model_type:'statistical',feature_set_version:'v1',feature_snapshot_id:81,feature_snapshot_time:'2026-10-09T08:00:00',feature_version:'v1',feature_categories:['rest','lineup'],odds_snapshot_id:91,odds_snapshot_time:'2026-10-09T08:00:00'}});
const state={code:'elo_rating',version:'current-v2',metadata:{role:{'zh-CN':'长期实力信号。'}}};
const binding={agentCode:'analysis',agentName:'分析Agent',providerCode:'pi',providerName:'Pi供应商',model:'界面测试语言模型',enabled:false,providerEnabled:true,providerTestStatus:null,updatedAt:null};
const props=()=>({predictions:[prediction(),prediction(2,'maher_poisson')],loading:false,error:null,receivedAt:1000,onRefresh:vi.fn()});
function webgl(){vi.stubGlobal('WebGL2RenderingContext',class{});vi.spyOn(HTMLCanvasElement.prototype,'getContext').mockImplementation(()=>({getExtension:()=>null}) as never);}
beforeEach(()=>{vi.clearAllMocks();localStorage.clear();mocks.overview.mockResolvedValue({models:[state]});mocks.bindings.mockResolvedValue({bindings:[binding]});});
afterEach(()=>{vi.restoreAllMocks();vi.unstubAllGlobals();});
it('maps recorded version and snapshots, never relabels history with the current version',async()=>{const graph=predictionGraph(prediction(),state as never);expect(graph.nodes.find(row=>row.kind==='version')?.label).toBe('版本 old-v1');expect(graph.nodes.some(row=>row.label.includes('current-v2'))).toBe(false);expect(graph.nodes.find(row=>row.kind==='category')?.detail).toContain('至少一个非空');expect(graph.nodes.find(row=>row.kind==='policy')?.detail).toContain('未提供实际');expect(graph.edges.filter(row=>row.configured)).toHaveLength(1);expect(graph.nodes.every(row=>row.position.every(v=>Number.isFinite(v)&&Math.abs(v)<=36))).toBe(true);});
it('shows the exact selected prediction group context, not a current batch lookup',async()=>{const groupId='00000000-0000-0000-0000-000000000091';const row=prediction();row.research_evidence={...row.research_evidence!,prediction_group_id:groupId} as never;mocks.groupContext.mockResolvedValue({group_id:groupId,run_id:'00000000-0000-0000-0000-000000000092',match_id:101,model_version_id:11,play_type:'spf',predict_time:row.predict_time,context_status:'recorded',feature_context:{schema_version:'prediction-feature-context/v1',match_id:101,model_version_id:11,predict_time:row.predict_time,legacy_feature_snapshot_id:81,observation_batch:{id:91,cutoff_id:'00000000-0000-0000-0000-000000000093',cutoff_as_of:'2026-10-09T08:00:00+00:00',builder_version:'observed/v1',feature_schema_version:'schema/v1',status:'complete',content_hash:'d'.repeat(64),required_fields_count:55,feature_fields_count:55,value_fields_count:10,unknown_fields_count:35,newest_attempt_id:91,newest_attempt_status:'complete',selection_reason:'latest_complete',metadata_integrity:'stored_hash_not_recomputed'},consumption:'context_only_not_used_for_probability'}});render(<ModelResearchPanel {...props()} predictions={[row]}/>);expect(await screen.findByText('P104 批次 #91')).toBeInTheDocument();expect(screen.getByText(/仅为输入上下文记录，未参与本次概率计算/)).toBeInTheDocument();expect(mocks.groupContext).toHaveBeenCalledWith(groupId);});
it('language bindings have separate node shapes and no statistical probability nodes',()=>{const graph=bindingGraph([binding]);expect(graph.nodes.map(row=>row.kind)).toEqual(['agent','llm']);expect(graph.nodes[0].detail).toContain('绑定停用');expect(graph.nodes[1].detail).toContain('不参与统计预测排名');expect(graph.edges[0].configured).toBe(true);});
it('links two-dimensional selection and scene callbacks with real keys',async()=>{webgl();render(<ModelResearchPanel {...props()}/>);await screen.findByTestId('mock-research');fireEvent.click(screen.getByRole('button',{name:'版本 old-v1'}));expect(screen.getByTestId('mock-research')).toHaveAttribute('data-selected','version:11');fireEvent.click(screen.getByRole('button',{name:'模拟节点 odds:91'}));expect(screen.getByRole('button',{name:'赔率快照 #91'})).toHaveAttribute('aria-pressed','true');fireEvent.click(screen.getByRole('button',{name:'模拟未知节点'}));expect(screen.getByTestId('mock-research')).toHaveAttribute('data-selected','odds:91');fireEvent.change(screen.getByLabelText('研究模型'), {target:{value:'maher_poisson'}});expect(screen.getByTestId('mock-research')).toHaveAttribute('data-selected','output:2');});
it('keeps genuine zero and negative EV in a two-dimensional table',async()=>{render(<ModelResearchPanel {...props()}/>);await screen.findByText(/当前模型目录版本 current-v2/);const table=screen.getByRole('table',{name:'选中预测指标'});expect(table).toHaveTextContent('0.0%');expect(table).toHaveTextContent('-1.0000');expect(table).toHaveTextContent('—');expect(screen.getByRole('table',{name:'同口径模型概率'})).toBeInTheDocument();expect(screen.getByText(/原始预测 #1/)).toBeInTheDocument();});
it('keeps unsupported-WebGL research usable without loading the renderer',async()=>{render(<ModelResearchPanel {...props()}/>);await screen.findByText('浏览器无法使用 WebGL 2，已切换二维视图');expect(screen.queryByTestId('mock-research')).not.toBeInTheDocument();fireEvent.click(screen.getByRole('button',{name:'赔率快照 #91'}));expect(screen.getByRole('button',{name:'赔率快照 #91'})).toHaveAttribute('aria-pressed','true');});
it('honors disabled 3D preference and keeps comparison tables available',async()=>{webgl();localStorage.setItem('fqp.scene.enabled','false');render(<ModelResearchPanel {...props()}/>);await screen.findByText('已关闭 3D，二维模型研究可继续使用');expect(screen.queryByTestId('mock-research')).not.toBeInTheDocument();expect(screen.getByRole('table',{name:'同口径模型概率'})).toBeInTheDocument();});
it('retains node selection on context loss and can retry',async()=>{webgl();render(<ModelResearchPanel {...props()}/>);await screen.findByTestId('mock-research');fireEvent.click(screen.getByRole('button',{name:'赔率快照 #91'}));fireEvent.click(screen.getByRole('button',{name:'模拟中断'}));expect(screen.getByText('3D 连接已中断，已切换二维视图')).toBeInTheDocument();expect(screen.getByRole('button',{name:'赔率快照 #91'})).toHaveAttribute('aria-pressed','true');fireEvent.click(screen.getByRole('button',{name:'重试 3D'}));await screen.findByTestId('mock-research');});
it('preserves prediction selection on failed refresh, but removes it for a successful empty result',async()=>{webgl();const data=props();const {rerender}=render(<ModelResearchPanel {...data}/>);await screen.findByTestId('mock-research');fireEvent.change(screen.getByLabelText('研究模型'), {target:{value:'maher_poisson'}});rerender(<ModelResearchPanel {...data} error="读取故障"/>);expect(screen.getByTestId('mock-research')).toHaveAttribute('data-selected','output:2');expect(screen.getByText(/读取失败，保留上次成功证据/)).toBeInTheDocument();rerender(<ModelResearchPanel {...data} predictions={[]}/>);expect(screen.queryByTestId('mock-research')).not.toBeInTheDocument();expect(screen.queryByText(/^已选择：/)).not.toBeInTheDocument();});
it('does not replace predictions with bindings and reuses one scene across modes',async()=>{webgl();mocks.bindings.mockResolvedValue({bindings:[{...binding,enabled:true}]});render(<ModelResearchPanel {...props()}/>);await screen.findByTestId('mock-research');fireEvent.click(screen.getByRole('button',{name:'语言模型绑定'}));expect(screen.getAllByTestId('mock-research')).toHaveLength(1);expect(screen.getByTestId('mock-research')).toHaveAttribute('data-selected','llm:pi:界面测试语言模型');expect(screen.queryByRole('table',{name:'同口径模型概率'})).not.toBeInTheDocument();fireEvent.click(screen.getByRole('button',{name:'统计预测记录'}));expect(screen.getByTestId('mock-research')).toHaveAttribute('data-selected','output:1');});
it('reports missing legacy evidence as unavailable rather than drawing current-version nodes',async()=>{webgl();const row=prediction();delete row.research_evidence;render(<ModelResearchPanel {...props()} predictions={[row]}/>);await screen.findByText(/场景未加载/);expect(screen.queryByTestId('mock-research')).not.toBeInTheDocument();expect(screen.getByText(/不可比较：版本或预测身份/)).toBeInTheDocument();});
it('refuses mismatched snapshots without forcing a comparison',async()=>{const b=prediction(2,'other');b.research_evidence!.odds_snapshot_id=99;render(<ModelResearchPanel {...props()} predictions={[prediction(),b]}/>);await screen.findByText(/其他已获取记录的不可比原因：赔率快照不同/);expect(screen.queryByRole('table',{name:'同口径模型概率'})).not.toBeInTheDocument();});
it('retains last-good independent metadata on failure and clears valid empty bindings',async()=>{render(<ModelResearchPanel {...props()}/>);await screen.findByText(/当前模型目录版本 current-v2/);mocks.overview.mockRejectedValueOnce(new Error('目录故障'));fireEvent.click(screen.getByRole('button',{name:'刷新模型目录'}));await screen.findByRole('alert');expect(screen.getByText(/当前模型目录版本 current-v2/)).toBeInTheDocument();fireEvent.click(screen.getByRole('button',{name:'语言模型绑定'}));mocks.bindings.mockResolvedValueOnce({bindings:[]});fireEvent.click(screen.getByRole('button',{name:'刷新语言模型绑定'}));await screen.findByText('暂无绑定配置');expect(screen.queryByText(/^已选择：/)).not.toBeInTheDocument();});
it('rejects duplicate binding identities while independent predictions remain usable',async()=>{mocks.bindings.mockResolvedValue({bindings:[binding,binding]});render(<ModelResearchPanel {...props()}/>);expect(screen.getByRole('table',{name:'选中预测指标'})).toBeInTheDocument();fireEvent.click(screen.getByRole('button',{name:'语言模型绑定'}));expect(await screen.findByRole('alert')).toHaveTextContent('绑定身份或范围不正确');});
it('pauses the scene when hidden and resumes on visibility',async()=>{webgl();render(<ModelResearchPanel {...props()}/>);await screen.findByTestId('mock-research');vi.spyOn(document,'visibilityState','get').mockReturnValue('hidden');fireEvent(document,new Event('visibilitychange'));await waitFor(()=>expect(screen.getByTestId('mock-research')).toHaveAttribute('data-active','false'));vi.spyOn(document,'visibilityState','get').mockReturnValue('visible');fireEvent(document,new Event('visibilitychange'));await waitFor(()=>expect(screen.getByTestId('mock-research')).toHaveAttribute('data-active','true'));});
it('pages ten groups and selects new evidence after a successful refresh',async()=>{const data=props();const rows=Array.from({length:21},(_,i)=>prediction(i+1));const {rerender}=render(<ModelResearchPanel {...data} predictions={rows}/>);await screen.findByRole('button',{name:'下一页'});fireEvent.click(screen.getByRole('button',{name:'下一页'}));expect(screen.getByText('2 / 3')).toBeInTheDocument();fireEvent.click(screen.getByText('主胜 · #11'));expect(screen.getByText('已选择：胜平负 · 主胜')).toBeInTheDocument();rerender(<ModelResearchPanel {...data} predictions={[prediction(22)]}/>);expect(screen.queryByRole('navigation',{name:'预测组分页'})).not.toBeInTheDocument();expect(screen.getByText(/原始预测 #22/)).toBeInTheDocument();expect(screen.getByRole('table',{name:'选中预测指标'})).toBeInTheDocument();});

it('opens an older prediction by ID and reads that group’s recorded context', async () => {
  const row = prediction(91, 'lda_shadow');
  const groupId = '00000000-0000-0000-0000-000000000090';
  row.research_evidence = { ...row.research_evidence!, prediction_group_id: groupId, signal_kind: 'market_fallback' };
  mocks.history.mockResolvedValue({ predictions: [{ ...row, id: 90, option_code: '0' }, row] });
  mocks.groupContext.mockResolvedValue({
    group_id: groupId, run_id: 'stored-run', match_id: row.match_id,
    model_version_id: row.research_evidence.model_version_id, play_type: row.play_type,
    predict_time: row.predict_time, context_status: 'not_recorded', feature_context: null,
  });

  render(<ModelResearchPanel {...props()} />);
  fireEvent.click(screen.getByRole('button', { name: '历史预测' }));
  fireEvent.change(screen.getByLabelText('预测 ID'), { target: { value: '91' } });
  fireEvent.click(screen.getByRole('button', { name: '查询历史' }));
  expect(await screen.findByText(/原始预测 #91/)).toHaveTextContent('市场回退');
  expect(mocks.history).toHaveBeenCalledWith({ prediction_id: 91 });
  expect(mocks.groupContext).toHaveBeenCalledWith(groupId);
  fireEvent.click(screen.getByRole('button', { name: '主负 · #90' }));
  expect(screen.getByText(/原始预测 #90/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '近期预测' }));
  expect(screen.getByText(/原始预测 #1/)).toBeInTheDocument();
});

it('shows one language model with its enabled Agent relationships and can reveal a stopped binding', async () => {
  const enabled = { ...binding, enabled: true };
  mocks.bindings.mockResolvedValue({
    bindings: [
      enabled,
      { ...enabled, agentCode: 'news', agentName: '新闻 Agent' },
      { ...binding, agentCode: 'review', agentName: '复盘 Agent' },
    ],
  });

  render(<ModelResearchPanel {...props()} />);
  fireEvent.click(screen.getByRole('button', { name: '语言模型绑定' }));
  const select = await screen.findByLabelText('研究语言模型');
  expect(within(select).getAllByRole('option')).toHaveLength(1);
  const agents = screen.getByRole('list', { name: '使用此模型的 Agent' });
  expect(within(agents).getAllByRole('listitem')).toHaveLength(2);
  fireEvent.click(screen.getByRole('button', { name: /显示停用或未配置/ }));
  expect(within(agents).getAllByRole('listitem')).toHaveLength(3);
  expect(within(agents).getByText('复盘 Agent · 停用')).toBeInTheDocument();
});
