# 新库数据字典

> 本文为历史记录，只说明记录时点、样本和环境；其中的命令、数字和结论不代表当前状态或操作授权。当前任务以[唯一交接](../02_分阶段实施总计划.md#当前交接)及用户最新指令为准。

[现状与流程](README.md) · [统一开发计划](../02_分阶段实施总计划.md) · [公共契约](../data-contracts.md) · [字段目录](../../configs/data_catalog.yaml)

2026-12-26 16:01 北京时间，本机 PostgreSQL 的 `public` 下有 **178 张表，19 个普通视图**。按同一只读事务精确计数，39 张表非空，139 张表为空。非空可能来自迁移种子、调度记录或真实采集。空表也可能由定时或低频任务使用。下面的分组用于查找表，不能作为删表依据。

## 先分清六种计数

| 对象 | 一个单位的含义 | 快照 |
| --- | --- | ---: |
| 竞彩比赛 | `official_matches.id`。来源按体彩竞彩 `source_match_id` 识别 | 27 场 |
| 开放的场次与玩法组合 | `match_id + play_type` 并区分盘口，再看开放状态和单关权限 | 134 个 |
| 赔率 | 一场、一次采集、一个玩法中的一个选项 | 1,455 行 |
| 赛前任务 | 定时入口按场次、触发玩法、目标时刻等生成任务键 | 2 项 |
| 预测分布 | 一次运行中的场次、模型版本、玩法及变体 | 5 组 |
| 预测明细 | 分布中的单个选项，按 `model_prediction_group_options.prediction_id` 追溯 | 54 行，覆盖 1 场 |

## 从原始来源到业务字段

| 来源或含义 | 存放位置与消费规则 | 缺失或冲突处理 |
| --- | --- | --- |
| 竞彩 `matchId` | `official_matches.source_match_id`，内部外键用 `id`。原文保存在 `raw_json` | 业务日和票面码是另一组校验键。两键指向不同场次时隔离 |
| `businessDate`、`matchNumStr` | `business_date`、`official_match_code`。历史 Uniform 可由日期和星期码推导业务日，保留 `_business_date_derivation` | 票面码每周重复。缺日期、码不合法或星期不符时拒绝 |
| `matchDate + matchTime` | `kickoff_time` 为上海本地时间。赛果页只有日期时，先保留日期精度 | 禁止填零点、最后赔率时间或比赛日销售结束时间 |
| `leagueId` 与 `homeTeamId / awayTeamId` | 竞彩原始 ID 留在原文，队名落到 `home_team_name / away_team_name`，规范球队用 `teams.id` | 区分竞彩 ID、Uniform ID、球探 ID 和内部 PK。不能直接比数字或省略主客方向 |
| `poolList`、各玩法节点 | `official_markets.play_type / handicap / is_open / is_single_allowed` | 无该玩法与开放但不能单关分开。0 让球有效，未知盘口留空 |
| `poolCloseDate / poolCloseTime` | 所有相关玩法均提供且一致时才有场次级 `sale_stop_time` | 缺失时另查当前销售、报价和开赛条件。调度参考时间不能填回 |
| 赔率选项和采集批次 | `official_odds_snapshots.match_id / play_type / option_code / sp_value / snapshot_time / raw_hash`。批次另看 `official_odds_capture_batches` 的应采、实采及状态 | 同场同盘口同一批次选项应齐全。首次抓到的 `opening` 不保证是市场首发价 |
| 官方历史变价 | `official_odds_history.py` 用 `updateDate + updateTime` 形成 `snapshot_time`。实时采集器用实际抓取时刻 | 同名列有两种时间语义。保留来源、真实取得时刻、记录时刻与批次。历史走势默认仅供研究 |
| `sectionsNo1 / sectionsNo999` | `official_results` 的半场、全场主客进球，以及 `result_status` 和衍生结果 | 取消、退款、缺失需单列。实际场上比分、竞彩结算、传统足彩结算各有证据 |
| 来源观测 | `observation_streams → observation_revisions → observation_checks`，配合 `observation_cutoffs` 判断当时可见性 | 事件、发布、取得、核验、入库和可用时间分开。未知、确认为无、采集失败、0 和 false 含义各异 |
| 特征 | `match_feature_snapshots` 带 `feature_version / snapshot_time / raw_feature_refs`。v5 的字段顺序由 [feature_schema.py](../../scripts/feature_schema.py) 定义 | `prematch_market_only/v1` 为缺少赛前快照的占位。覆盖分空值保留为空。另有观测批次，需追踪模型实际消费 |
| 模型与输出 | `model_versions`、`model_training_manifests` 到 `model_prediction_runs → groups → group_options → model_predictions`，选项绑定赔率和特征 ID | 检查运行完整性、版本、 `validation_status` 及 `uncertainty_reason.model_independent`。独立标记仅表示未依赖市场回退 |
| 虚拟与实票 | 系统虚拟票 `simulation_*`、手动模拟器 `simulator_*`、实票记录 `real_*` 各自有明细 | 复盘按来源分开。资金与凭证不进入模型训练或通用大模型上下文 |

### 身份对照实例

下表来自 2026-12-19 的同一场英超。详情接口的通用 `matchId` 与竞彩号不同。同名字段跨接口直连会错配。

| 证据位置 | 比赛 ID | 赛事与球队 ID |
| --- | --- | --- |
| 竞彩赛果 | `matchId = 2043573` | `leagueId = 25`，主 12、客 76 |
| Uniform 联赛赛程 | `gmMatchId = 2043573`，`uniformMatchId = 2528197` | `uniformLeagueId = 72`，`seasonId = 15374` |
| 单场详情 | `sportteryMatchId = 2043573`，另有 `matchId = 2535406` | `sportteryTournamentId = 25`，`sportteryHomeTeamId / sportteryAwayTeamId = 12 / 76`，Uniform 球队为 217 / 446，通用球队为 676 / 725 |

共享比赛按 `football_fixture_source_links(source_name, id_system, source_match_id)` 解析到 `fixture_id`。已存在传统玩法链接时应先查冲突，再补经核验的 `jc.matchId` 关联。赛季归属使用 [football_season_identity.py](../../scripts/football_season_identity.py) 所需的来源证据，不能由日期窗口直接断定。

### 赔率与预测如何相连

优先通过 `model_predictions.odds_snapshot_id = official_odds_snapshots.id` 取原始报价，再核对同场、同玩法、同盘口和选项。胜平负与让球胜平负从报价的 `h / d / a` 映射到预测的 `3 / 1 / 0`。直接按选项字符串相等连接会漏掉本次 6 行。其余 48 行按本次实际编码相等。历史审计还应检查报价与特征不晚于预测、预测早于开球，以及提交可见性和版本，不能只看时间列。

## 按业务查表

表名、主键和行数来自数据库。末列给出一个可定位的 SQL 引用或迁移入口，便于追查实现。列出的文件只说明静态引用，执行情况还要对照任务回执。完整字段类型与可空性另存于本机 `data/official_history/survey-20261226/database-snapshot.json` 的 `schema`，后缀 `?` 表示可空。快照仅保留结构、统计和运行摘要，不含凭据值。

### 官方竞彩与行情

11 张表，7 张非空。

| 表 | 用途 | 行数 | 主键 | 参考文件 |
| --- | --- | ---: | --- | --- |
| `official_matches` | 官方竞彩比赛 | 27 | `id` | [prediction_statistics.py](../../scripts/prediction_statistics.py) |
| `official_markets` | 逐场玩法及单关许可 | 134 | `id` | [official_storage.py](../../scripts/official_storage.py) |
| `official_odds_capture_batches` | 按场次记录的赔率采集批次 | 27 | `id` | [official_odds_capture.py](../../scripts/official_odds_capture.py) |
| `official_odds_snapshots` | 某一时刻的单个选项赔率 | 1,455 | `id` | [official.py](../../apps/backend/src/routers/official.py) |
| `official_results` | 官方竞彩结算赛果 | 0 | `id` | [teams.py](../../apps/backend/src/routers/teams.py) |
| `sporttery_schedule_notices` | 官方赛程及销售调整公告 | 30 | `source_url, content_sha256` | [prematch_schedule.py](../../scripts/prematch_schedule.py) |
| `official_collection_status` | 官方采集状态和材料索引 | 2 | `id` | [official_storage.py](../../scripts/official_storage.py) |
| `official_crawl_logs` | 官方采集日志 | 4 | `id` | [official_storage.py](../../scripts/official_storage.py) |
| `official_event_season_retention` | 允许保留的多赛季窗口 | 0 | `league_name, season_name, season_start_date, season_end_date` | [official_season_retention.py](../../scripts/official_season_retention.py) |
| `official_event_season_targets` | 每项赛事选定的当前窗口 | 0 | `league_name` | [reconcile_event_seasons.py](../../scripts/jobs/reconcile_event_seasons.py) |
| `odds_probability_conversions` | 赔率转概率的历史记录 | 0 | `id` | [03_model_research_schema.sql](../../sql/03_model_research_schema.sql) |

### 球队、赛事与赛季

12 张表，3 张非空。

| 表 | 用途 | 行数 | 主键 | 参考文件 |
| --- | --- | ---: | --- | --- |
| `teams` | 球队主档 | 0 | `id` | [teams.py](../../apps/backend/src/routers/teams.py) |
| `team_aliases` | 来源限定的精确队名别名 | 0 | `id` | [teams.py](../../apps/backend/src/routers/teams.py) |
| `football_team_source_links` | 外部球队 ID 到内部球队的绑定 | 0 | `source_name, id_system, source_team_id` | [league_reference_storage.py](../../scripts/league_reference_storage.py) |
| `leagues` | 旧联赛主档 | 0 | `id` | [populate_teams_leagues.py](../../scripts/features/populate_teams_leagues.py) |
| `league_aliases` | 联赛别名 | 0 | `id` | [02_governance_schema.sql](../../sql/02_governance_schema.sql) |
| `competitions` | 赛事主档 | 8 | `id` | [league_reference_storage.py](../../scripts/league_reference_storage.py) |
| `seasons` | 赛季主档 | 8 | `id` | [league_reference_storage.py](../../scripts/league_reference_storage.py) |
| `competition_seasons` | 赛事与赛季的关联 | 8 | `id` | [football_season_identity.py](../../scripts/football_season_identity.py) |
| `season_standings_snapshots` | 赛季积分榜快照 | 0 | `id` | [feature_storage.py](../../scripts/feature_storage.py) |
| `team_season_profiles` | 球队赛季资料 | 0 | `id` | [feature_storage.py](../../scripts/feature_storage.py) |
| `stadiums` | 球场主档 | 0 | `id` | [08_season_team_database.sql](../../sql/08_season_team_database.sql) |
| `team_stadium_history` | 球队与主场变更 | 0 | `id` | [08_season_team_database.sql](../../sql/08_season_team_database.sql) |

### 共享比赛、补充数据与传统足彩

18 张表，5 张非空。

| 表 | 用途 | 行数 | 主键 | 参考文件 |
| --- | --- | ---: | --- | --- |
| `football_fixtures` | 跨玩法共享的比赛身份 | 16 | `id` | [football_fixture_identity.py](../../scripts/football_fixture_identity.py) |
| `football_fixture_source_links` | 外部比赛 ID 到共享比赛的绑定 | 16 | `source_name, id_system, source_match_id` | [football_fixture_identity.py](../../scripts/football_fixture_identity.py) |
| `football_fixture_identity_aliases` | 比赛身份别名 | 0 | `alias_fixture_id` | [football_fixture_identity.py](../../scripts/football_fixture_identity.py) |
| `football_competition_season_sources` | 官方赛事及赛季的外部标识 | 0 | `id` | [football_season_identity.py](../../scripts/football_season_identity.py) |
| `football_fixture_seasons` | 共享比赛的赛季归属 | 0 | `fixture_id` | [football_season_identity.py](../../scripts/football_season_identity.py) |
| `football_fixture_result_facts` | 来源赛果事实和比分口径 | 0 | `id` | [football_fixture_result_facts.py](../../scripts/football_fixture_result_facts.py) |
| `football_fixture_market_references` | 共享比赛的市场参考 | 0 | `fixture_id, kickoff_at, target_at` | [traditional_market_reference.py](../../scripts/traditional_market_reference.py) |
| `league_reference_batches` | 联赛参考数据发布批次 | 0 | `id` | [league_reference_storage.py](../../scripts/league_reference_storage.py) |
| `league_reference_fixtures` | 参考批次赛程 | 0 | `batch_id, source_match_id` | [league_reference_storage.py](../../scripts/league_reference_storage.py) |
| `league_reference_standings` | 参考批次积分榜 | 0 | `batch_id, scope, team_id` | [league_reference_storage.py](../../scripts/league_reference_storage.py) |
| `football_history_batches` | 补充历史导入批次 | 0 | `id` | [football_fixture_identity.py](../../scripts/football_fixture_identity.py) |
| `football_history_matches` | 批次内的来源比赛 | 0 | `batch_id, source_match_id` | [football_fixture_identity.py](../../scripts/football_fixture_identity.py) |
| `football_history_records` | 批次内分类历史明细 | 0 | `batch_id, domain, source_record_key` | [football_history_storage.py](../../scripts/football_history_storage.py) |
| `football_history_odds_time_evidence` | 第三方赔率时间证据 | 0 | `batch_id, source_record_key` | [titan007_odds_evidence.py](../../scripts/titan007_odds_evidence.py) |
| `football_pool_issues` | 传统足彩期次 | 8 | `id` | [traditional_history_type_repair.py](../../scripts/traditional_history_type_repair.py) |
| `football_pool_issue_matches` | 传统足彩期次中的比赛位置 | 64 | `id` | [traditional_history_import.py](../../scripts/traditional_history_import.py) |
| `football_pool_fixture_revisions` | 期次比赛的历史修订 | 79 | `id` | [traditional_history_type_repair.py](../../scripts/traditional_history_type_repair.py) |
| `football_pool_combinations` | 传统足彩组合 | 0 | `id` | [pool.py](../../apps/backend/src/routers/pool.py) |

### 球员、阵容与比赛环境

16 张表，0 张非空。

| 表 | 用途 | 行数 | 主键 | 参考文件 |
| --- | --- | ---: | --- | --- |
| `players` | 球员主档 | 0 | `id` | [feature_storage.py](../../scripts/feature_storage.py) |
| `player_aliases` | 球员别名 | 0 | `id` | [09_players_squad_lineup_database.sql](../../sql/09_players_squad_lineup_database.sql) |
| `player_identity_links` | 球员外部身份映射 | 0 | `source_name, external_player_id` | [player_identity_bridge.py](../../scripts/player_identity_bridge.py) |
| `player_identity_link_events` | 球员身份关联变更 | 0 | `source_name, external_player_id, revision` | [134_player_identity_bridge.sql](../../sql/134_player_identity_bridge.sql) |
| `player_registration_authority_sources` | 球员注册权威来源 | 0 | `source_name, revision` | [player_registration_facts.py](../../scripts/player_registration_facts.py) |
| `player_registration_facts` | 带有效期的注册事实 | 0 | `id` | [player_registration_facts.py](../../scripts/player_registration_facts.py) |
| `player_season_profiles` | 球员赛季资料 | 0 | `id` | [feature_storage.py](../../scripts/feature_storage.py) |
| `player_availability_snapshots` | 球员可出场状态快照 | 0 | `id` | [feature_storage.py](../../scripts/feature_storage.py) |
| `team_squad_snapshots` | 球队阵容快照 | 0 | `id` | [feature_storage.py](../../scripts/feature_storage.py) |
| `match_lineup_snapshots` | 比赛阵容快照 | 0 | `id` | [feature_storage.py](../../scripts/feature_storage.py) |
| `match_lineup_players` | 名单中的球员 | 0 | `id` | [feature_storage.py](../../scripts/feature_storage.py) |
| `match_travel_features` | 客场旅行特征 | 0 | `id` | [10_injury_stadium_weather_database.sql](../../sql/10_injury_stadium_weather_database.sql) |
| `match_weather_snapshots` | 天气快照 | 0 | `id` | [10_injury_stadium_weather_database.sql](../../sql/10_injury_stadium_weather_database.sql) |
| `team_motivation_snapshots` | 球队战意快照 | 0 | `id` | [11_tournament_incentive_database.sql](../../sql/11_tournament_incentive_database.sql) |
| `tournament_group_scenarios` | 小组出线情景 | 0 | `id` | [11_tournament_incentive_database.sql](../../sql/11_tournament_incentive_database.sql) |
| `tournament_incentive_snapshots` | 赛制与激励快照 | 0 | `id` | [11_tournament_incentive_database.sql](../../sql/11_tournament_incentive_database.sql) |

### 观测、特征与预测输入

11 张表，2 张非空。

| 表 | 用途 | 行数 | 主键 | 参考文件 |
| --- | --- | ---: | --- | --- |
| `observation_streams` | 来源与业务对象的观测流 | 0 | `id` | [observation_storage.py](../../scripts/observation_storage.py) |
| `observation_revisions` | 按可用时间追加的事实修订 | 0 | `id` | [observation_storage.py](../../scripts/observation_storage.py) |
| `observation_checks` | 观测采集及核验回执 | 0 | `id` | [observation_storage.py](../../scripts/observation_storage.py) |
| `observation_cutoffs` | 观测截止点 | 0 | `id` | [observation_storage.py](../../scripts/observation_storage.py) |
| `feature_batches` | 按截止点构建的特征批次 | 0 | `id` | [feature_batch_storage.py](../../scripts/feature_batch_storage.py) |
| `match_feature_snapshots` | 逐场特征快照及市场占位 | 1 | `id` | [teams.py](../../apps/backend/src/routers/teams.py) |
| `prediction_input_consumers` | 预测输入消费者登记 | 0 | `consumer_key, match_id` | [109_prediction_input_updates.sql](../../sql/109_prediction_input_updates.sql) |
| `prediction_input_consumptions` | 输入版本消费记录 | 0 | `consumer_key, match_id, input_version` | [109_prediction_input_updates.sql](../../sql/109_prediction_input_updates.sql) |
| `prediction_input_dirty_matches` | 输入变动待处理比赛 | 0 | `match_id` | [prediction_input_fence.py](../../scripts/prediction_input_fence.py) |
| `prediction_input_revisions` | 按消费者留存的输入修订 | 0 | `id` | [110_prediction_input_revisions.sql](../../sql/110_prediction_input_revisions.sql) |
| `prematch_prediction_tasks` | 赛前定时任务 | 2 | `task_key` | [prematch_schedule.py](../../scripts/prematch_schedule.py) |

### 模型、预测与评估

22 张表，8 张非空。

| 表 | 用途 | 行数 | 主键 | 参考文件 |
| --- | --- | ---: | --- | --- |
| `model_versions` | 模型版本与参数 | 19 | `id` | [prediction_statistics.py](../../scripts/prediction_statistics.py) |
| `model_training_manifests` | 训练样本清单及摘要 | 0 | `model_version_id` | [model_training_manifest_storage.py](../../scripts/model_training_manifest_storage.py) |
| `team_elo_ratings` | 球队 Elo 评级 | 0 | `id` | [elo_model.py](../../scripts/elo_model.py) |
| `elo_update_logs` | 逐场 Elo 更新记录 | 0 | `id` | [update_elo_ratings.py](../../scripts/jobs/update_elo_ratings.py) |
| `team_glicko2_ratings` | 旧 Glicko-2 评级 | 0 | `id` | [72_add_glicko2_rating_model.sql](../../sql/72_add_glicko2_rating_model.sql) |
| `glicko2_update_logs` | 旧 Glicko-2 更新记录 | 0 | `id` | [72_add_glicko2_rating_model.sql](../../sql/72_add_glicko2_rating_model.sql) |
| `model_prediction_runs` | 整次预测的状态与输入输出清单 | 1 | `id` | [model_prediction_run_storage.py](../../scripts/model_prediction_run_storage.py) |
| `model_prediction_groups` | 一次运行中同场同模型同玩法的分布 | 5 | `id` | [model_prediction_run_loader.py](../../scripts/model_prediction_run_loader.py) |
| `model_prediction_group_options` | 预测组与逐选项预测的关联 | 54 | `group_id, option_code` | [predictions.py](../../apps/backend/src/routers/predictions.py) |
| `model_predictions` | 逐选项概率与证据引用 | 54 | `id` | [prediction_statistics.py](../../scripts/prediction_statistics.py) |
| `score_distribution_snapshots` | 比分分布快照 | 0 | `id` | [03_model_research_schema.sql](../../sql/03_model_research_schema.sql) |
| `model_committee_votes` | 模型委员会投票 | 0 | `id` | [03_model_research_schema.sql](../../sql/03_model_research_schema.sql) |
| `probability_calibration_profiles` | 概率校准档案 | 0 | `id` | [predictions.py](../../apps/backend/src/routers/predictions.py) |
| `prediction_statistics_dirty_matches` | 预测统计待刷新比赛 | 27 | `match_id` | [prediction_statistics.py](../../scripts/prediction_statistics.py) |
| `prediction_statistics_match_rollups` | 比赛预测统计汇总 | 0 | `match_id` | [prediction_statistics.py](../../scripts/prediction_statistics.py) |
| `model_performance_dirty_matches` | 待更新表现的比赛 | 1 | `match_id` | [model_performance.py](../../scripts/model_performance.py) |
| `model_performance_scored_picks` | 模型表现计分明细 | 0 | `match_id, model_name, play_type` | [model_performance.py](../../scripts/model_performance.py) |
| `model_performance_scored_picks_state` | 表现计算进度 | 1 | `singleton` | [model_performance.py](../../scripts/model_performance.py) |
| `market_efficiency_metrics` | 市场效率度量 | 0 | `id` | [evaluation_metrics.py](../../scripts/evaluation_metrics.py) |
| `backtest_runs` | 回测任务 | 0 | `id` | [backtest_engine.py](../../scripts/backtest_engine.py) |
| `backtest_run_windows` | 回测的时间窗口 | 0 | `id` | [backtests.py](../../apps/backend/src/routers/backtests.py) |
| `backtest_run_results` | 回测结果明细 | 0 | `id` | [backtests.py](../../apps/backend/src/routers/backtests.py) |

### 候选、票据、竞赛与资金

15 张表，3 张非空。

| 表 | 用途 | 行数 | 主键 | 参考文件 |
| --- | --- | ---: | --- | --- |
| `recommendation_checks` | 每日候选检查及原因 | 1 | `id` | [recommendation_checks.py](../../scripts/recommendation_checks.py) |
| `recommendation_shutdown_events` | 停止推荐事件 | 0 | `id` | [04_recommendation_ticket_schema.sql](../../sql/04_recommendation_ticket_schema.sql) |
| `daily_budget_plans` | 每日预算计划 | 1 | `id` | [daily_decision_storage.py](../../scripts/daily_decision_storage.py) |
| `simulation_tickets` | 系统生成的虚拟票 | 0 | `id` | [predictions.py](../../apps/backend/src/routers/predictions.py) |
| `simulation_ticket_items` | 系统生成的虚拟票项 | 0 | `id` | [betting_ledger.py](../../scripts/betting_ledger.py) |
| `simulator_tickets` | 手动模拟器票据 | 0 | `id` | [simulator_storage.py](../../scripts/simulator_storage.py) |
| `simulator_ticket_items` | 手动模拟器票项 | 0 | `id` | [simulator_storage.py](../../scripts/simulator_storage.py) |
| `real_tickets` | 实票记录 | 0 | `id` | [real_ticket_storage.py](../../scripts/real_ticket_storage.py) |
| `real_ticket_items` | 实票明细 | 0 | `id` | [real_ticket_storage.py](../../scripts/real_ticket_storage.py) |
| `betting_ticket_daily_sequences` | 票号的日内序列 | 0 | `purchase_date` | [39_unified_ticket_numbers.sql](../../sql/39_unified_ticket_numbers.sql) |
| `ticket_settlements` | 票据结算 | 0 | `id` | [real_ticket_storage.py](../../scripts/real_ticket_storage.py) |
| `bankroll_accounts` | 资金账户 | 1 | `id` | [business_health.py](../../apps/backend/src/services/business_health.py) |
| `bankroll_transactions` | 资金流水 | 0 | `id` | [business_health.py](../../apps/backend/src/services/business_health.py) |
| `competition_rounds` | 虚拟竞赛轮次 | 0 | `id` | [22_competition_schema.sql](../../sql/22_competition_schema.sql) |
| `competition_daily_snapshots` | 虚拟竞赛每日快照 | 0 | `id` | [22_competition_schema.sql](../../sql/22_competition_schema.sql) |

### 复盘、报告与研究

15 张表，2 张非空。

| 表 | 用途 | 行数 | 主键 | 参考文件 |
| --- | --- | ---: | --- | --- |
| `match_review_evidence` | 比赛复盘证据 | 0 | `id` | [match_review.py](../../apps/backend/src/services/match_review.py) |
| `prediction_error_analysis` | 预测错因分析 | 0 | `id` | [audit_data_contamination.py](../../scripts/jobs/audit_data_contamination.py) |
| `daily_reviews` | 日复盘 | 0 | `id` | [real_ticket_storage.py](../../scripts/real_ticket_storage.py) |
| `weekly_reviews` | 周复盘 | 0 | `id` | [real_ticket_storage.py](../../scripts/real_ticket_storage.py) |
| `monthly_reviews` | 月复盘 | 0 | `id` | [real_ticket_storage.py](../../scripts/real_ticket_storage.py) |
| `report_automation_settings` | 报告自动化设置 | 1 | `setting_key` | [91_report_automation_settings.sql](../../sql/91_report_automation_settings.sql) |
| `report_generation_runs` | 报告生成记录 | 1 | `id` | [report_generation.py](../../scripts/jobs/report_generation.py) |
| `report_generation_revisions` | 报告内容修订 | 0 | `id` | [report_generation.py](../../scripts/jobs/report_generation.py) |
| `research_papers` | 研究文献 | 0 | `id` | [03_model_research_schema.sql](../../sql/03_model_research_schema.sql) |
| `research_hypotheses` | 研究假设 | 0 | `id` | [48_upset_intelligence_schema.sql](../../sql/48_upset_intelligence_schema.sql) |
| `hypothesis_validation_runs` | 研究假设验证记录 | 0 | `id` | [48_upset_intelligence_schema.sql](../../sql/48_upset_intelligence_schema.sql) |
| `feature_promotion_audits` | 特征晋级审计 | 0 | `id` | [48_upset_intelligence_schema.sql](../../sql/48_upset_intelligence_schema.sql) |
| `league_knowledge_profiles` | 联赛知识档案 | 0 | `id` | [48_upset_intelligence_schema.sql](../../sql/48_upset_intelligence_schema.sql) |
| `player_knowledge_profiles` | 球员知识档案 | 0 | `id` | [48_upset_intelligence_schema.sql](../../sql/48_upset_intelligence_schema.sql) |
| `team_knowledge_profiles` | 球队知识档案 | 0 | `id` | [48_upset_intelligence_schema.sql](../../sql/48_upset_intelligence_schema.sql) |

### 新闻与历史冷门研究

23 张表，3 张非空。

| 表 | 用途 | 行数 | 主键 | 参考文件 |
| --- | --- | ---: | --- | --- |
| `news_sources` | 新闻来源登记 | 0 | `id` | [94_news_intelligence_foundation.sql](../../sql/94_news_intelligence_foundation.sql) |
| `news_source_policies` | 新闻来源策略 | 19 | `id` | [100_news_source_policies.sql](../../sql/100_news_source_policies.sql) |
| `news_ingestion_runs` | 新闻采集执行记录 | 0 | `id` | [94_news_intelligence_foundation.sql](../../sql/94_news_intelligence_foundation.sql) |
| `news_articles_raw` | 来源文章 | 0 | `id` | [94_news_intelligence_foundation.sql](../../sql/94_news_intelligence_foundation.sql) |
| `news_article_screenings` | 新闻筛选记录 | 0 | `id` | [99_news_ai_screening.sql](../../sql/99_news_ai_screening.sql) |
| `news_article_matches` | 新闻与比赛关联 | 0 | `article_id, match_id` | [94_news_intelligence_foundation.sql](../../sql/94_news_intelligence_foundation.sql) |
| `news_events` | 结构化新闻事件 | 0 | `id` | [95_news_intelligence_events.sql](../../sql/95_news_intelligence_events.sql) |
| `news_event_entities` | 新闻事件中的实体 | 0 | `id` | [95_news_intelligence_events.sql](../../sql/95_news_intelligence_events.sql) |
| `news_event_evidence` | 事件证据 | 0 | `id` | [95_news_intelligence_events.sql](../../sql/95_news_intelligence_events.sql) |
| `news_event_reviews` | 事件审核 | 0 | `id` | [95_news_intelligence_events.sql](../../sql/95_news_intelligence_events.sql) |
| `news_model_invocations` | 新闻模型调用 | 0 | `id` | [99_news_ai_screening.sql](../../sql/99_news_ai_screening.sql) |
| `match_news_snapshots` | 新闻情报快照 | 0 | `id` | [96_news_feature_snapshots.sql](../../sql/96_news_feature_snapshots.sql) |
| `match_news_features` | 比赛新闻派生特征 | 0 | `id` | [96_news_feature_snapshots.sql](../../sql/96_news_feature_snapshots.sql) |
| `news_shadow_predictions` | 新闻影子预测 | 0 | `id` | [97_news_shadow_model.sql](../../sql/97_news_shadow_model.sql) |
| `news_shadow_evaluations` | 新闻影子评估 | 0 | `id` | [97_news_shadow_model.sql](../../sql/97_news_shadow_model.sql) |
| `news_feature_release_settings` | 新闻特征发布设置 | 1 | `id` | [98_news_release_control.sql](../../sql/98_news_release_control.sql) |
| `news_feature_release_history` | 新闻特征发布历史 | 0 | `id` | [98_news_release_control.sql](../../sql/98_news_release_control.sql) |
| `upset_events` | 历史冷门事件 | 0 | `id` | [match_review.py](../../apps/backend/src/services/match_review.py) |
| `upset_factor_evidence` | 历史冷门因子证据 | 0 | `id` | [match_review.py](../../apps/backend/src/services/match_review.py) |
| `upset_market_signals` | 历史冷门市场信号 | 0 | `id` | [48_upset_intelligence_schema.sql](../../sql/48_upset_intelligence_schema.sql) |
| `upset_report_metrics` | 历史冷门指标 | 0 | `id` | [48_upset_intelligence_schema.sql](../../sql/48_upset_intelligence_schema.sql) |
| `upset_reviews` | 历史冷门复盘 | 0 | `id` | [48_upset_intelligence_schema.sql](../../sql/48_upset_intelligence_schema.sql) |
| `upset_rule_versions` | 历史冷门规则版本 | 2 | `id` | [48_upset_intelligence_schema.sql](../../sql/48_upset_intelligence_schema.sql) |

### 任务、Agent 与运维

22 张表，5 张非空。

| 表 | 用途 | 行数 | 主键 | 参考文件 |
| --- | --- | ---: | --- | --- |
| `ai_job_runs` | 调度及作业执行记录 | 33 | `id` | [agent_storage.py](../../scripts/agent_storage.py) |
| `agent_registry` | Agent 登记 | 11 | `id` | [agent_storage.py](../../scripts/agent_storage.py) |
| `agent_tasks` | Agent 任务 | 0 | `id` | [13_multi_agent_codex_schema.sql](../../sql/13_multi_agent_codex_schema.sql) |
| `agent_task_artifacts` | Agent 任务产物 | 0 | `id` | [13_multi_agent_codex_schema.sql](../../sql/13_multi_agent_codex_schema.sql) |
| `agent_audit_logs` | Agent 审计日志 | 0 | `id` | [13_multi_agent_codex_schema.sql](../../sql/13_multi_agent_codex_schema.sql) |
| `agent_human_review_gates` | 人工审核节点 | 0 | `id` | [13_multi_agent_codex_schema.sql](../../sql/13_multi_agent_codex_schema.sql) |
| `agent_workspace_tasks` | 工作区任务 | 0 | `id` | [agent_workspace_store.py](../../apps/backend/src/services/agent_workspace_store.py) |
| `agent_workspace_task_review_events` | 工作区任务审核事件 | 0 | `id` | [agent_workspace_store.py](../../apps/backend/src/services/agent_workspace_store.py) |
| `agent_workspace_comparisons` | 工作区对比批次 | 0 | `id` | [65_agent_workspace_comparison_batches.sql](../../sql/65_agent_workspace_comparison_batches.sql) |
| `codex_review_reports` | 代码审查报告 | 0 | `id` | [13_multi_agent_codex_schema.sql](../../sql/13_multi_agent_codex_schema.sql) |
| `llm_provider_configs` | 模型供应商配置 | 0 | `provider_code` | [model_provider_store.py](../../apps/backend/src/services/model_provider_store.py) |
| `llm_agent_bindings` | Agent 与模型供应商绑定 | 0 | `agent_code` | [model_provider_store.py](../../apps/backend/src/services/model_provider_store.py) |
| `llm_invocation_audits` | 大模型调用审计 | 0 | `id` | [model_invocation_audit.py](../../apps/backend/src/services/model_invocation_audit.py) |
| `audit_logs` | 通用审计记录 | 0 | `id` | [model_prediction_run_loader.py](../../scripts/model_prediction_run_loader.py) |
| `data_contamination_audit_logs` | 数据污染核查 | 0 | `id` | [ops_storage.py](../../scripts/ops_storage.py) |
| `evidence_chain_audit_logs` | 证据链核查 | 0 | `id` | [ops_storage.py](../../scripts/ops_storage.py) |
| `data_source_health` | 来源健康状态 | 3 | `id` | [official_storage.py](../../scripts/official_storage.py) |
| `operational_health_snapshots` | 运行健康快照 | 1 | `id` | [ops_storage.py](../../scripts/ops_storage.py) |
| `startup_recovery_sessions` | 启动恢复会话 | 0 | `id` | [recovery_storage.py](../../scripts/jobs/recovery_storage.py) |
| `startup_recovery_task_runs` | 启动恢复任务回执 | 0 | `id` | [recovery_storage.py](../../scripts/jobs/recovery_storage.py) |
| `backup_logs` | 备份记录 | 0 | `id` | [ops_storage.py](../../scripts/ops_storage.py) |
| `local_schema_migrations` | 本机迁移账本 | 145 | `filename` | [apply_local_migrations.sh](../../ops/local/apply_local_migrations.sh) |

### 本机配置与模块登记

13 张表，1 张非空。

| 表 | 用途 | 行数 | 主键 | 参考文件 |
| --- | --- | ---: | --- | --- |
| `local_operator_profile` | 本机操作者配置 | 1 | `id` | [15_local_single_user_and_ui_schema.sql](../../sql/15_local_single_user_and_ui_schema.sql) |
| `local_app_settings` | 本机设置 | 0 | `id` | [15_local_single_user_and_ui_schema.sql](../../sql/15_local_single_user_and_ui_schema.sql) |
| `local_ui_theme_settings` | 主题偏好 | 0 | `id` | [15_local_single_user_and_ui_schema.sql](../../sql/15_local_single_user_and_ui_schema.sql) |
| `system_modules` | 系统模块登记 | 0 | `id` | [14_modular_feature_panel_schema.sql](../../sql/14_modular_feature_panel_schema.sql) |
| `frontend_panels` | 前端面板登记 | 0 | `id` | [14_modular_feature_panel_schema.sql](../../sql/14_modular_feature_panel_schema.sql) |
| `module_dependencies` | 模块依赖关系 | 0 | `id` | [14_modular_feature_panel_schema.sql](../../sql/14_modular_feature_panel_schema.sql) |
| `module_permissions` | 模块权限 | 0 | `id` | [14_modular_feature_panel_schema.sql](../../sql/14_modular_feature_panel_schema.sql) |
| `module_upgrade_logs` | 模块升级日志 | 0 | `id` | [14_modular_feature_panel_schema.sql](../../sql/14_modular_feature_panel_schema.sql) |
| `module_change_log` | 模块变更日志 | 0 | `id` | [15_local_single_user_and_ui_schema.sql](../../sql/15_local_single_user_and_ui_schema.sql) |
| `plugin_registry` | 插件登记 | 0 | `id` | [14_modular_feature_panel_schema.sql](../../sql/14_modular_feature_panel_schema.sql) |
| `runtime_modules` | 运行时模块 | 0 | `id` | [15_local_single_user_and_ui_schema.sql](../../sql/15_local_single_user_and_ui_schema.sql) |
| `runtime_panels` | 运行时面板 | 0 | `id` | [15_local_single_user_and_ui_schema.sql](../../sql/15_local_single_user_and_ui_schema.sql) |
| `feature_flags` | 功能开关 | 0 | `id` | [14_modular_feature_panel_schema.sql](../../sql/14_modular_feature_panel_schema.sql) |

## 只读视图索引

以下 19 个普通视图独立于 178 张表。查历史走势时注意 `timeline_usable` 表示时间轴可解释，未证明当时能取得。查赛果事实时优先看 `football_fixture_model_result_facts` 的筛选条件。

- `competition_data_coverage`
- `event_match_catalog`
- `football_fixture_model_result_facts`
- `football_fixture_season_catalog`
- `football_history_available`
- `football_history_odds_timeline`
- `football_pool_fixture_catalog`
- `model_prediction_latest_rows`
- `player_affiliation_candidates`
- `player_registration_authority_current`
- `player_registration_eligibility_current`
- `upset_review_evidence`
- `v_dashboard_backtest_equity`
- `v_dashboard_model_performance`
- `v_dashboard_odds_movement`
- `v_dashboard_recommendation_summary`
- `v_dashboard_roi_daily`
- `v_dashboard_roi_period`
- `v_dashboard_today_summary`
