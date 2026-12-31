import { fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import ModelResearchPanel from './ModelResearchPanel';
import type { Prediction } from '../../core/types';
const mocks=vi.hoisted(()=>({groupContext:vi.fn(),history:vi.fn()}));
vi.mock('../../core/apiClient',()=>({api:{predictionGroupFeatureContext:mocks.groupContext,researchPredictions:mocks.history}}));
const prediction=(id=1,model_name='elo_rating'):Prediction=>({id,model_name,match_id:101,play_type:'spf',option_code:'3',predict_time:'2026-10-09T09:00:00',raw_model_probability:0,model_probability:0,feature_adjusted:false,market_probability:null,fair_odds:null,ev:-1,confidence:0,home_team:'甲',away_team:'乙',research_evidence:{model_version_id:id+10,model_version:'old-v1',model_type:'statistical',feature_set_version:'v1',feature_snapshot_id:81,feature_snapshot_time:'2026-10-09T08:00:00',feature_version:'v1',feature_categories:['rest','lineup'],odds_snapshot_id:91,odds_snapshot_time:'2026-10-09T08:00:00'}});
const props=()=>({predictions:[prediction(),prediction(2,'maher_poisson')],loading:false,error:null,receivedAt:1000,onRefresh:vi.fn()});
beforeEach(()=>{vi.clearAllMocks();localStorage.clear();});
afterEach(()=>{vi.restoreAllMocks();vi.unstubAllGlobals();});
it('shows the exact selected prediction group context, not a current batch lookup',async()=>{const groupId='00000000-0000-0000-0000-000000000091';const row=prediction();row.research_evidence={...row.research_evidence!,prediction_group_id:groupId} as never;mocks.groupContext.mockResolvedValue({group_id:groupId,run_id:'00000000-0000-0000-0000-000000000092',match_id:101,model_version_id:11,play_type:'spf',predict_time:row.predict_time,context_status:'recorded',feature_context:{schema_version:'prediction-feature-context/v1',match_id:101,model_version_id:11,predict_time:row.predict_time,legacy_feature_snapshot_id:81,observation_batch:{id:91,cutoff_id:'00000000-0000-0000-0000-000000000093',cutoff_as_of:'2026-10-09T08:00:00+00:00',builder_version:'observed/v1',feature_schema_version:'schema/v1',status:'complete',content_hash:'d'.repeat(64),required_fields_count:55,feature_fields_count:55,value_fields_count:10,unknown_fields_count:35,newest_attempt_id:91,newest_attempt_status:'complete',selection_reason:'latest_complete',metadata_integrity:'stored_hash_not_recomputed'},consumption:'context_only_not_used_for_probability'}});render(<ModelResearchPanel {...props()} predictions={[row]}/>);expect(mocks.groupContext).not.toHaveBeenCalled();fireEvent.click(screen.getByText('查看预测时保存的数据记录'));expect(await screen.findByText('P104 批次 #91')).toBeInTheDocument();expect(screen.getByText(/仅为输入上下文记录，未参与本次概率计算/)).toBeInTheDocument();expect(mocks.groupContext).toHaveBeenCalledWith(groupId);});
it('keeps genuine zero and negative EV in a two-dimensional table',async()=>{render(<ModelResearchPanel {...props()}/>);expect(screen.getByText(/原始预测 #1/)).toHaveTextContent('old-v1');const table=screen.getByRole('table',{name:'选中预测指标'});expect(table).toHaveTextContent('0.0%');expect(table).toHaveTextContent('-1.0000');expect(table).toHaveTextContent('—');expect(screen.getByRole('table',{name:'同口径模型概率'})).toBeInTheDocument();expect(screen.getByText(/原始预测 #1/)).toBeInTheDocument();});
it('preserves prediction selection on failed refresh, but removes it for a successful empty result',async()=>{const data=props();const {rerender}=render(<ModelResearchPanel {...data}/>);fireEvent.change(screen.getByLabelText('研究模型'), {target:{value:'maher_poisson'}});rerender(<ModelResearchPanel {...data} error="读取故障"/>);expect(screen.getByText(/原始预测 #2/)).toBeVisible();expect(screen.getByText(/读取失败，保留上次成功证据/)).toBeInTheDocument();rerender(<ModelResearchPanel {...data} predictions={[]}/>);expect(screen.queryByText(/原始预测 #/)).not.toBeInTheDocument();});
it('reports missing legacy evidence as unavailable rather than drawing current-version nodes',async()=>{const row=prediction();delete row.research_evidence;render(<ModelResearchPanel {...props()} predictions={[row]}/>);expect(screen.getByText(/原始预测 #1/)).toHaveTextContent('版本 未知');expect(screen.getByText(/不可比较：版本或预测身份/)).toBeInTheDocument();});
it('refuses mismatched snapshots without forcing a comparison',async()=>{const b=prediction(2,'other');b.research_evidence!.odds_snapshot_id=99;render(<ModelResearchPanel {...props()} predictions={[prediction(),b]}/>);await screen.findByText(/其他已获取记录的不可比原因：赔率快照不同/);expect(screen.queryByRole('table',{name:'同口径模型概率'})).not.toBeInTheDocument();});
it('pages ten groups and selects new evidence after a successful refresh',async()=>{const data=props();const rows=Array.from({length:21},(_,i)=>prediction(i+1));const {rerender}=render(<ModelResearchPanel {...data} predictions={rows}/>);await screen.findByRole('button',{name:'下一页'});fireEvent.click(screen.getByRole('button',{name:'下一页'}));expect(screen.getByText('2 / 3')).toBeInTheDocument();fireEvent.click(screen.getByText('主胜 · #11'));expect(screen.getByText(/原始预测 #11/)).toBeInTheDocument();rerender(<ModelResearchPanel {...data} predictions={[prediction(22)]}/>);expect(screen.queryByRole('navigation',{name:'预测组分页'})).not.toBeInTheDocument();expect(screen.getByText(/原始预测 #22/)).toBeInTheDocument();expect(screen.getByRole('table',{name:'选中预测指标'})).toBeInTheDocument();});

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
  fireEvent.click(screen.getByText('查看预测时保存的数据记录'));
  expect(await screen.findByText(/该预测组未记录输入批次/)).toBeInTheDocument();
  expect(mocks.groupContext).toHaveBeenCalledWith(groupId);
  fireEvent.click(screen.getByRole('button', { name: '主负 · #90' }));
  expect(mocks.groupContext).toHaveBeenCalledTimes(1);
  expect(screen.getByText(/原始预测 #90/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '近期预测' }));
  expect(screen.getByText(/原始预测 #1/)).toBeInTheDocument();
});

it('先读选中的概率差，切换选项同步更新', async () => {

  const first = { ...prediction(), model_probability: .524, market_probability: .41 };
  const second = { ...prediction(2, 'maher_poisson'), model_probability: .31, market_probability: .41 };
  render(<ModelResearchPanel {...props()} predictions={[first, second]} />);
  const reading = screen.getByRole('region', { name: '当前预测' });
  expect(reading).toHaveTextContent('模型比市场高 11.4 个百分点');
  expect(within(reading).getByRole('link')).toHaveAttribute('href', '#/war-room/101');
  expect(screen.getByText(/原始预测 #1/)).toBeVisible();
  fireEvent.change(screen.getByLabelText('研究模型'), { target: { value: 'maher_poisson' } });
  expect(reading).toHaveTextContent('模型比市场低 10.0 个百分点');
});

it('概率缺失不算作零，市场回退与赛前校验失败直接提示', async () => {
  const row = prediction();
  const { rerender } = render(<ModelResearchPanel {...props()} predictions={[row]} />);
  expect(await screen.findByText('概率记录不完整，无法比较。')).toBeVisible();
  rerender(<ModelResearchPanel {...props()} predictions={[{ ...row, market_probability: 0,
    research_evidence: { ...row.research_evidence!, signal_kind: 'market_fallback', valid_prematch: false } }]} />);
  expect(screen.getByText('这条预测直接沿用市场概率。')).toBeVisible();
  expect(screen.getByText('这条存档记录未通过赛前校验。')).toBeVisible();
});
