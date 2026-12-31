# 体彩多赛季历史保留

[保留窗口](../scripts/official_season_retention.py)决定可接受的日期范围。[赛事赛季身份](../scripts/football_season_identity.py)与[比赛绑定](football-fixture-identity.md)另行核对。已有六场历史导入的本机查证见[改动复核](local-data-20261226/changes.md)，不要重复初始化。

2026-10-30 服务器验收曾应用 124、125、126 号迁移，修复应用角色读取窗口的权限。当时核对了 76 个窗口和范围外拒绝写入，不证明当前库的窗口数量或五季完整性。126 对保留表授予 SELECT、INSERT、UPDATE。重新核实时需按实际角色验证。

## 两种配置

`official_event_season_targets`继续存每个赛事最近选中的一个窗口，供日常当前赛季选择使用。新增124迁移中的`official_event_season_retention`存所有获准保留的窗口，主键为赛事名、赛季名、起止日期。第一次迁移复制已有目标，不修改任何比赛、赛果、票据、足彩引用或已发布历史批次。原32迁移保持不变。

日常`reconcile_event_seasons`刷新当前选择，同时追加保留窗口。更换当前赛季不会取消旧季；同一赛季边界有修订时保留独立窗口，不把最早开始和最晚结束连成大范围，也不因较窄的新窗口收缩原配置。相同窗口重复写入幂等，较旧`as_of_date`不覆盖较新证据/当前选择。配置保存`official_league_refs`、边界来源、URL、核验日期及原始材料；真实五季仍需逐赛事核实，不按年份自动生成。

窗口按赛事名称和 `business_date` 闭区间核对。开球日、业务日和实际赛季归属可能不同。改期和传统足彩独有比赛另核来源与成员关系。

## 写入、核验与日常运行

- `official_storage.store_matches`和数据库触发器均使用保留集合，命中任一窗口即可；窗口间隙和未知赛事不能自动获准。空配置延续新库首次启动语义；迁移缺失会报错，不静默绕过保护。
- `audit_official_history`按同一集合筛选保留的竞彩材料，不能用当前季覆盖历史季。`verified_against_official_artifacts`只说明提供的材料已入库，不代表官方全部历史或传统足彩均已收齐。
- 日常校准只更新配置、报告`matches_outside_retention`、`retained_window_count`与`unresolved_stored_leagues`，`matches_deleted`固定为0。取消原逐表清理和全表ANALYZE；没有自动删除/收缩入口。未出现在此次选择中的旧赛事配置与比赛继续保留。
- `dry_run`在真实事务中预演后回滚；其窗口/范围外计数是预演状态，不是已应用状态。异常也回滚当前选择与保留集合，不能部分提交。
- 历史保留、页面当前选择、模型训练样本分别管理。本批不改变模型的训练范围与封存预测，也不把保留的多个赛季自动混在一起训练。

传统足彩可以有独立于竞彩的比赛。四玩法目录和组合分析的区别见[传统足彩](football-pool.md)。

## 迁移与验证

124 建立保留窗口并替换触发器函数，不批量更新比赛。已有历史窗口时应防止回退到自动删除或只保留单一赛季的旧逻辑。发布和恢复走[迁移规则](41_模块化数据库迁移与兼容策略.md)与[发布流程](33_自动测试代码审查与部署交付流程.md)。

固定样本回归位于`tests/test_scripts/test_official_storage.py`、`tests/test_scripts/test_audit_official_history.py`、`tests/test_jobs/test_reconcile_event_seasons.py`。隔离PG回归位于`tests/test_computation/test_event_season_retention_postgres.py`，仅接受显式`FQP_HISTORY_TEST_DSN`、127.0.0.1与`fqp_history_test_*`库，创建/清理独立schema，不使用项目业务库；CI复用已有测试库，并要求该模块不得跳过。覆盖多季、间隙、跨年/自然年、末日/午夜、换季保留、幂等、旧ID/引用、迁移重入、回滚、过期刷新与空库启动。

## 历史目录取证与日期精度

旧赛季不在当前三季下拉目录中时，可由已知竞彩来源ID查询官方`getMatchHeadV1.qry?source=web&sportteryMatchId=...`，核对返回的`seasonId`、`seasonName`、`uniformLeagueId`、`sportteryTournamentId`和比赛ID。再用该赛季ID查询边界；不枚举数字ID，不把本地`season=2024`视为2024/25。

2026-10-30的英超样板已取得2021/22至2025/26五个官方赛季ID、对应计划边界及50个连续月份的竞彩响应。只有2024/25、2025/26联赛接口返回完整380场成员；旧三个赛季仅返回边界，逐场详情能补证个别成员，不能把空列表当成无比赛或五季已齐。详情中的历史排名等字段未证明是赛前快照，不用于重建历史赛前特征。

`official_history_importer`不得把结果接口仅有的`matchDate`补成午夜开球。没有明确时刻时保留原赛果材料，但不创建或更新赛程；已存在的精确身份仍可接收赛果，新身份报告`unresolved`并留待补时间。明确提供的`00:00`仍是有效时刻。来源保存、身份关联、赛果补缺和训练准入分开，单项未知不妨碍其他已核实事实的保存或展示。

同一真实比赛可能因延期产生旧退款ID与新完赛ID。保留两条竞彩销售记录及状态，退款不补比分、不当作正常完赛样本；第三方与官方相差数分钟的开球记录保留各自原值，先核实计划/实际开球语义，再决定身份关联。传统足彩公告按玩法、期号和修订分别保存；名称加日期仅产生候选，不自动跨源合并。
