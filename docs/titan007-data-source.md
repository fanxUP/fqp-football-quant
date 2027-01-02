# 足球补充数据：球探采集方法与 FQP 接入

本文记录采集实现边界、命令参考和历史批次。日期、已发布状态及批次数字是当时快照，不能当作当前服务状态。命令可能发起网络请求或写入目标库，只有在明确核对目标、范围和授权后才执行。网页抓取保留单次运行预算、请求节奏、缓存和失败冷却，不设跨运行每日请求总量上限；原收费 API 免费额度对应的每日 100 次规则已取消，详情见下文。

[采集入口](../scripts/titan007_data.py)使用[来源模块](../scripts/sources/titan007/)和本地缓存。两份采集器原文仅供核对字段。实际操作先确认环境、批次和用途。

| 需求 | 使用的入口和限制 |
| --- | --- |
| 查看英超、英冠三季联赛与历史战绩 | [联赛中心](league-center.md)读取已发布批次，[近况服务](../apps/backend/src/services/english_form.py)按时间截断。刷新页面不会发布数据 |
| 复核原生库的 2,806 场比赛 | [跨来源核查](../scripts/audit_english_reference.py)和对应批次的逐队对照材料。已有批次只读 |
| 了解联赛批次的生成 | [英格兰联赛脚本](../scripts/english_league_reference.py)有特定批次校验。不要对现有库重跑初始化 |
| 查看原始缓存和旧单赛季适配 | 下文的采集、历史导入和单赛季刷新分别有独立入口。10 月容器测试的数字不能代表 12 月原生库 |

## 历史明细回填（2026-10-29）

离线工具 `scripts.titan007_history` 清洗来源库中的比赛、技术统计、事件、实际/预计阵容、历史伤停、转会、球员统计、派生出场分钟和第三方赔率。迁移 `119_football_history_backfill.sql` 在同一个共享 PostgreSQL 建立历史批次、来源比赛与分类明细；不另建业务数据库。结构与实际生产启用、逐域数量以本次回填回执为准。

原采集时间缺失不阻止历史事实保存，未知字段保留为空，服务端记录真实入库时间。来源旧脚本会从 `updated_at` 派生 `first_fetched_at`、从替补事件和默认 90 分钟推算出场时间、从 `updated_at` 复制预计阵容的 `announced_at`，也会按伤停原因关键词生成 `kind` 分类；这些字段保留来源解释，不能升级为真实发布时间、采集时间、直接报告的出场分钟或额外的伤停证据。

两份比赛目录中的球队、开球时间或完场比分冲突会隔离该来源比赛及其相关记录。技术统计规范数值和百分比，并区分半场与加时；未完成比赛的赛后明细不回填。实际阵容保存名单完整性；预计阵容始终为预测资料，伤停不自动成为当前缺阵，转会不等于注册资格已核实。赔率全部为第三方市场资料，原字段 `live` 不单独证明滚球状态；缺少年份的变化时间保留原文，`timeline_usable=false`。

### 赔率变化年份补全

迁移 `120_football_history_odds_timeline.sql` 提供共享读取视图 `football_history_odds_timeline`，不修改119号迁移、已发布批次或原始 `value_json`。该视图的独立列 `change_at`、`time_basis`、`time_resolution_reason` 和 `timeline_usable` 是补全结果；原 JSON 内同名字段仍是回填时的原始质量标记，消费者应明确读取视图列。

需同时应用 `121_football_history_odds_parallel_safety.sql`：日期合法性校验包含异常处理，须禁用该查询的并行执行，避免全量读取时发生子事务错误。该修正只调整函数属性，保留已应用的120号迁移摘要。

- `MM-DD HH:mm` 按站点北京时间，枚举开球年份的前一年、当年、后一年；只有开球前180天至后12小时内的唯一有效日历时间可推定。跨年和闰日使用真实日历校验，无法推定的记录继续可查，不阻塞其他数据。
- 以批次、来源比赛、公司、赔率类型及采集来源共同分组，按原 `seq` 校验。允许正序、倒序及相同时间；检查会跨过缺失时间记录。已解析时间出现来回倒序，或序号缺失/重复时，整组不提供可用时间轴，不强行调年份使其顺序成立。
- `time_basis=inferred_year` 表示推定年份，`source_full` 表示来源已有完整日期，`unresolved` 表示未解决。时区假设另由 `change_timezone_basis` 说明。`timeline_usable=true` 只表示通过上述规则，可用于带标识的参考走势；不证明来源当时已发布、模型当时已获取或属于赛前盘，也不允许直接冒充无泄漏回测样本。
- 120/121的基础规则版本为 `titan007-odds-year/v1`。按 `batch_id`、`source_match_id` 查询单场，避免页面请求每次全表扫描；比赛详情的新增参考读取见下文，原有赔率走势页与模型输入仍未切换。

#### 来源年份与延期赛程修正（v2）

在120/121之后应用 `122_football_history_odds_evidence.sql`。v2增加同一共享库内的稀疏证据表 `football_history_odds_time_evidence`，只为已核验的原记录保存时间依据，不复制整套历史事实。证据关联批次、原记录键和精确原值，逐条保留来源URL、响应摘要、实际核验时间与身份信息；证据本身也不可覆盖、删除或清空，应用账户只读。

- 来源已有完整日期，或重新核验到明确年份时，保留为 `source_full`。开球前180天窗口只用于普通缺年推定，不能据此拒用已经明确年份的早期开盘。原始第8字段年份在采集解析时合入 `change_time`，经现有SQLite文本列保存；旧格式仍保留月日原文，非法明确日期继续交由日历检查拒用，不能换年掩盖错误。
- 有官网与相同来源比赛身份共同支持的延期赛程，以独立 `effective_kickoff_at` 提供新参考时间，`kickoff_at` 保留原始回填值，`kickoff_time_basis` 说明依据。同一批次同场不允许矛盾参考时间。不能由赔率最后变化时间反推真实开球，也不能把所有赔率都标为赛前。
- 2022世界杯这一批早盘仅在已核验赛事范围、同组已有窗口内锚点和连续顺序支持下添加逐条证据，仍为 `inferred_year`，原因 `event_sequence_evidence`；没有全局扩大缺年窗口。来源明确年份证据的原因是 `source_year_evidence`。
- 整组顺序检查继续覆盖补正后的时间；证据存在也不能绕过重复序号或来回倒序检查。核验日期不等于原始采集日期，走势可用不等于可进行无泄漏赛前回放。

`scripts.titan007_odds_evidence` 离线核对已冻结响应的摘要、比赛/球队身份、序号和赔率原值后生成证据包，不发送网络请求。导入调用 `import_package` 默认回滚；正式导入前核对已发布批次摘要，冲突原值或既有证据不同会回滚，不静默覆盖。迁移、证据导入和迁移账本可以在同一事务内验证后提交。

```bash
.venv/bin/python -m scripts.titan007_odds_evidence \
  --verification /absolute/evidence/verification.json \
  --batch-content-sha256 <published-batch-sha256> \
  --official-schedules /absolute/evidence/official-schedules.json \
  --output /absolute/evidence/time-evidence-package.json
```

```sql
SELECT source_record_key, value_json->>'change_time' AS original_time,
       change_at, time_basis, time_resolution_reason, group_direction,
       timeline_usable, change_timezone_basis,
       effective_kickoff_at, kickoff_time_basis, time_evidence_url
FROM football_history_odds_timeline
WHERE batch_id = 1 AND source_match_id = 2389577
ORDER BY change_at NULLS LAST, source_record_key;
```

```bash
# 只读来源并生成有摘要的清洗传输包；不连接数据库、不抓取网页。
.venv/bin/python -m scripts.titan007_history --export /absolute/new/package-directory

# 目标库启用 119 后，使用有历史导入权限的账户执行。
# DATABASE_URL 必须明确指定本机回环地址；默认演练并回滚。
.venv/bin/python -m scripts.titan007_history --import-package /absolute/package-directory
.venv/bin/python -m scripts.titan007_history --import-package /absolute/package-directory --apply
```

导入验证压缩文件及解压内容摘要、记录数量、数据库约束后原子发布。重复相同包返回 `unchanged`；失败回滚整个事务，已发布批次不可修改、删除、追加或清空。普通应用账户仅有历史表读取权限，显式导入账户负责写入。未知规范球队、球员和官方比赛身份保留为带命名空间的来源身份，不能按同名强行合并。

后续导出在同源比赛身份、开球和已知赛事一致时，从 `league_results` 保留赛季，元数据注明 `season_source_table`；旧缓存 `matches.season` 可能是短年份或派生值，不能直接视为联赛赛季。两个目录的已知赛事冲突时隔离，不借用另一个赛事的赛季。此修复不改写已发布批次，旧批次缺失的赛季仍为空，不能因此重新全量导入。

历史导入CLI要求显式回环 `DATABASE_URL`，同时拒绝外部 `hostaddr`、service和 `PGHOSTADDR` / `PGSERVICE` / `PGSERVICEFILE` 环境路由；连接时固定数字回环地址，避免DNS或libpq默认路由把写入转向其他主机。通过SSH在目标服务器本机运行同样适用；不会据此连接其他数据库。

迁移 `123_football_history_odds_invalid_timezone.sql` 在122之后加固日期函数：非法时区偏移（如 `+25:00`）返回 `unresolved` / `invalid_timezone_offset`，不让单条坏数据中断其他赔率读取。保留正常候选、视图列和并行禁用属性；119—122已应用摘要保持不变。123已随2026-10-30服务器发布应用，提交`7562775`；未重导原批次。

GitHub CI在隔离集群创建专用 `fqp_history_test_ci`，设置 `FQP_HISTORY_TEST_DSN` 后运行本文件对应回归；JUnit校验要求该模块存在且零跳过。手动测试也必须使用 `127.0.0.1` 上以 `fqp_history_test_` 开头的一次性数据库；缺少DSN时本地数据库用例会跳过，不构成发布验证。

模块可查询 `football_history_available` 视图，按明确的 `batch_id` 与 `domain` 读取，避免多批重复计数。视图只展示已发布批次，并提供已核实的规范球队与官方比赛链接。当前官方结算、旧阵容投影和预测输入链路不自动读取这批历史明细；接入训练/特征时应单独验证字段用途。同场赛后数据不得成为同场赛前特征，但可以在核实后用于后续比赛的历史分析。

### 比赛详情历史参考读取（2026-10-30发布）

现有比赛详情页新增“历史参考”，从共享PostgreSQL读取技术统计、事件、实际阵容、预计阵容、历史伤停和第三方赔率变化。后端共用入口为`scripts.football_history_storage.match_history_reference`；浏览不读取SQLite、不触发采集。该接线已随`6bf375e`发布到服务器，并通过两主题、桌面与手机四组浏览器核验；它只供资料查看，不代表模型已经消费历史数据。

会话保护的`GET /api/matches/{official_match_id}/history-reference`接受`domain`（默认`match_stats`）、`batch_id`、`limit`（1—100，默认50）和`offset`（0—10000）。首次仅从已发布的`titan007`批次、已核实的`official_match_id`链接选取最新批次，同批多个来源身份返回`ambiguous`而不任选；没有映射返回`unmatched`，所选批次没有该比赛则404。页面拿到首个批次后将它固定到分类切换和分页请求，避免新发布过程中混批。

返回来源比赛、批次及内容摘要、该场分类数量、分页记录。每条包含原始`value`与独立`timeline`；赔率采用视图的`change_at/time_basis/time_resolution_reason/timeline_usable`，组内完整顺序校验先于分页。读取限定单场/批次，事务只读且语句上限5秒；结构未就绪或超时返回可重试503。不要对每次页面读取运行全库统计。

入库时间不等于来源发布时间，赛季未知保持未知，真实0保留，预计首发和名单不完整状态独立显示，历史伤停不冒充当前健康信息。`player_transfers`、派生出场分钟与模型训练接线不在此入口内。该页面消费仅供查看核对，不自动改变模型概率或官方结算。

历史训练清单、来源比分拟合、诊断和前瞻实验已退役。旧实验仅用于研究，未用于发布正式模型。原始历史批次与比赛详情查询保留。

## 当前可以做什么

- 一致复制已有 SQLite 数据库和图片；使用 SQLite 在线复制 API 读取已提交状态，包含 WAL 中已提交的数据，不直接复制正在使用的数据库文件。目标已存在时拒绝覆盖，失败清除临时副本。完成后保留内容摘要和校验清单。系统临时盘空间足够时，在同一顺序读取中计算摘要并生成临时校验副本，避免 NAS 上的逐页随机校验；校验副本随后清除，不作为运行数据库。
- 在 FQP 内抓取比分、历史赛果、比赛统计、事件、阵容、联赛赛程/积分榜/射手榜、球队资料、教练、转会、第三方赔率及变化史、伤停报告和图片。具体覆盖取决于来源；接口存在不等于每场都有数据。
- 使用 `inspect_cache`、`open_source` 和 `iter_source_rows` 共用同一份原始缓存。读取只读，不触发采集；缺失库不会被静默创建为空库。
- 每批默认至多 40 次请求，处理上限默认 20 个对象，历史日期每批至多 31 天。请求至少间隔 3 秒，默认再加随机间隔和阶段暂停；同一缓存只允许一个采集/复制进程。
- 遇到 401/403/429 立即停止整个批次，保存冷却记录，后续批次在冷却结束前不发请求。默认限流冷却至少一小时，访问拒绝至少六小时；不自动重试；仅跟随相同已登记域名内至多 3 次重定向，禁止 HTTPS 降级，重定向请求也计入预算。没有后台常驻循环。
- 每次采集保存运行回执，包括时间、请求次数、响应状态、路径和字节数；失败或被限流不会报告为成功。
- 历史每日 100 次上限用于保护当时收费 API 的免费日调用额度；当前 Titan 资料链主要抓取网页，不应让网页请求消耗 API 免费额度，因此已取消跨运行每日固定请求上限。每次运行仍按入口给出的 `max_requests` 和采集时限独立限界；请求与重定向在发送前计入本次预算，失败尝试也占用本次预算。来源返回 401/403/429 时按冷却策略停止，来源锁仍防止同一缓存并发采集。其他收费 API 的独立配额策略不受此项修改影响。
- `scripts.titan007_refresh` 可有界更新已核实的英超赛程/榜单，先冻结和核验，再选择发布；数据库发布失败可按原 `run_id` 重试，不再次访问网站。默认只准备数据，没有自动定时任务。

SQLite 保存来源缓存，PostgreSQL 保存可供应用读取的批次和映射。旧单季参考快照与英超、英冠历史批次必须分别核对来源和截止时间。

## 数据和代码的位置

| 内容 | 路径（相对项目根目录） | 是否提交 Git |
| --- | --- | --- |
| 采集/解析实现 | `scripts/sources/titan007/` | 是 |
| FQP 统一入口、快照与只读读取 | `scripts/titan007_data.py` | 是 |
| 分类与别名初始配置 | `configs/titan007/` | 是 |
| 已核实的全局球队来源身份链接 | `configs/titan007/verified_team_links.json` | 是，来源 ID 到规范球队代码及证据 |
| 来源目录声明 | `configs/data_catalog.yaml` 的 `titan007` | 是，仅元数据 |
| 离线赛季预览、映射演练、事务导入 | `scripts/titan007_import.py`、`scripts/league_reference_storage.py` | 是 |
| 有界更新、冻结回执、发布重试 | `scripts/titan007_refresh.py` | 是 |
| 英超身份、赛季窗口和赛制配置 | `configs/titan007/league_import.json` | 是 |
| PostgreSQL 参考批次结构 | `sql/118_league_reference_data.sql` | 是，运行库启用时迁移 |
| 原始数据库 | `data/sources/titan007/titan007.db` | 否 |
| 队徽和头像 | `data/sources/titan007/images/` | 否 |
| 运行配置、映射待核对表 | `data/sources/titan007/config/` | 否 |
| 复制清单 | `data/sources/titan007/SOURCE_SNAPSHOT.json` | 否 |
| 请求回执、冻结数据、冷却/间隔 | `data/sources/titan007/runs/`、`cooldown.json`、`refresh-state.json` | 否 |

可以通过 `FQP_TITAN007_DATA_DIR` 或入口的 `--data-dir` 指定原始缓存位置。原始数据库是可替换、可重新导入的来源材料；模型和页面的正式数据应发布到 FQP 已有的 PostgreSQL，不能各自长期维护另一套业务库。现有 SQLite 不是新的业务事实库。

核心解析使用项目已有的 httpx、BeautifulSoup 和 Python 内置 HTML 解析器。原采集器所需的 requests/lxml 没有作为新的核心依赖引入。访问原 `zq/vip/info` 接口可安装可选传输依赖：

```bash
# 使用项目自己的 Python 环境。此依赖不加入服务器默认 requirements.txt。
uv pip install --python .venv/bin/python -r requirements-titan007.txt
```

## 常用操作

从 FQP 代码根目录执行。下列日期与 ID 是本次资料库的明确来源示例；以后应先查来源目录与赛季，不根据当前年份猜赛季，也不把外部 ID 当 FQP 内部 ID。

```bash
# 首次复制已有数据；目标已存在时不会覆盖。
.venv/bin/python -m scripts.titan007_data snapshot --source /Volumes/Nas/足球数据

# 只读统计；不调用网站、付费 API 或生产数据库。
.venv/bin/python -m scripts.titan007_data inspect --tables matches league_results lineups

# 获取一次当天比分快照。
.venv/bin/python -m scripts.titan007_data collect --max-requests 1 -- live

# 按日增量回填，已有比赛按来源 ID 更新。
.venv/bin/python -m scripts.titan007_data collect --max-requests 4 -- history --start 2026-10-28 --end 2026-10-29

# 当前库核实：英超的球探 ID 是 36；25 是日本职业联赛 J1。
.venv/bin/python -m scripts.titan007_data collect --max-requests 8 -- league --league-id 36 --season 2026-2027

# 按缓存已有比赛补统计/阵容，限制采集对象。
.venv/bin/python -m scripts.titan007_data collect --max-requests 6 -- details --date 2026-10-28 --only-missing --limit 3

# 一次获取当天赔率快照，避免逐场逐公司全部抓取。
.venv/bin/python -m scripts.titan007_data collect --max-requests 1 -- odds --feed

# 查看原采集器全部命令；-- 后的参数由采集器解析。
.venv/bin/python -m scripts.titan007_data collect -- --help
```

不通过 `live --loop` 或无限 `watch` 建第二套常驻调度。若要观察一次赔率异动，使用 `watch --once`。来源仍在冷却时由回执说明原因；不能靠重复重启脚本绕开限流。自动采集挂到既有 Scheduler/Worker，复用来源治理、单次运行预算和运行记录，避免旧采集器与 FQP 重复轮询。网页抓取不使用已退役的每日 100 次总上限。

## 方法保留在哪里

采集链是“请求公开页面/JS/XML → 按来源格式解析 → 保存原始字段与来源 ID → 离线核对/派生 → 规范身份与事实导入 → FQP 共同读取”。JS 数组使用受限字面量解析，不执行网页 JavaScript。

| 数据 | 主要来源/方式 | 对应实现 |
| --- | --- | --- |
| 当天比分/增量 | `live.titan007.com/vbsxml/bfdata_ut.js`、`change2_ut.xml` | `parsers.py`、`cli.py` |
| 逐日历史赛果 | `bf.titan007.com/football/Over_YYYYMMDD.htm`，显式处理 GBK 和跨午夜日期 | `parsers.py` |
| 统计/事件/实际阵容 | `live.titan007.com/detail/{id}cn.htm`，部分指标为嵌入式 JS | `parsers.py`、`store.py` |
| 联赛/杯赛/积分榜/射手榜 | `zq.titan007.com/jsData/matchResult/…` 及相应资料页 | `leagues.py`、`cli.py` |
| 欧赔、亚盘、大小球与历史 | 当天聚合 feed 优先，单场/公司变化仅补重点 | `odds.py`、`monitor.py` |
| 球队/教练/转会 | `info.titan007.com/jsData/…` | `teams.py`、`roster.py` |
| 伤停、近期战绩与简报 | 比赛分析页；原始报告与推断分开使用 | `analysis.py`、`derive.py` |
| 图片 | 已知来源图片路径，按来源实体 ID 保存 | `assets.py` |

来源代码复制时的提交标记与逐文件摘要见 [复制来源记录](data-sources/titan007/ORIGIN.json)；摘要针对实际读到的文件，不将原 Git 提交标记当作完整工作树证明。

原方法与字段参考：[采集方法原文](data-sources/titan007/titan007_爬虫方法文档.md)、[字段原文](data-sources/titan007/titan007_数据字段清单.md)。原文中的安装方式、示例 ID、默认路径、频率及覆盖陈述可能与当前 FQP 不同，以本页、实际代码和真实数据盘点为准。

## 英超共享数据接入

本节描述[单季导入器](../scripts/titan007_import.py)，复用赛事、赛季、球队和来源别名。原生库六个赛季的榜单由[积分计算](../scripts/english_standings.py)按批次生成。`league_reference_standings` 为空时仍可能有计算榜单。

现行 P104 观测流的 `match_id` 外键绑定官方比赛，不能容纳没有竞彩身份的全联赛赛程。因此本次在同库保存来源参考批次，沿用共享实体，不为接入观测流伪造官方比赛 ID。

| 表 | 用途 |
| --- | --- |
| `football_team_source_links` | 来源 + 联赛球队 ID 体系 + 外部 ID 到规范球队的明确链接与核实依据 |
| `league_reference_batches` | 不可变赛季修订，保存来源声称的更新时间、独立采集时间（旧副本未知）、实际导入时间、内容摘要、质量报告和原始字段 |
| `league_reference_fixtures` | 同批次赛程/赛果，外部比赛使用独立命名空间，关联共享球队 |
| `league_reference_standings` | 同批次总/主/客全场榜单；半场表不作为全场表 |

导入只读取所选赛季的赛程与榜单来确定参赛队；不会把整个联赛历年球队目录当当季阵容。球队身份先复用全局已核实的来源链接，再复用本赛季显式映射或已核实别名；赛季配置与全局链接指向不同规范球队时停止导入。已有同名但未核实的球队隔离，不模糊合并、不重复新建。多个赛事/赛季规范候选要求先消除配置歧义。确实没有已有候选时，在共享球队表创建带来源代码的实体；该身份不等同官方竞彩匹配已核实。全局链接只定义球队身份，不会自动采集或生成赛季比赛资料。

每次导入在同一个事务中发布。相同来源内容和身份映射重跑返回 `unchanged`，更正建立新批次，旧批次保持可读；并发导入串行领取同一来源事务锁。失败和映射演练回滚本次全部新增行。独立采到时间不改变内容键：来源事实相同时保留原批次，后续采到时间留在新运行回执，不改写旧批次。已发布批次和子记录由数据库禁止修改、删除和追加；归档清理由后续留存策略处理，不能直接覆盖历史。

参考比赛不写入官方比赛、官方赛果、停售或票单表，也不写旧模型正在消费的积分榜投影。三个共享 GET 为 `/api/league-data/catalog`、`/api/league-data/seasons/{id}`、`/api/league-data/seasons/{id}/fixtures`，沿用会话鉴权、同源客户端、请求去重与超时。浏览页面只读 PostgreSQL，不访问 SQLite 或触发抓取。赛程分页携带赛季读取时的 `batch_id`，导入期间也不会混批次。

总/主/客榜各自校验队数、排名及基本统计一致性；积分采用来源值，保留零分、负积分与未知。新批次某范围不完整时，取同赛季、相同规范球队集合的上一份完整榜，注明其独立时间和批次；从未完整的范围显示缺口，不发布部分排名。旧来源更新时间不会盖过较新版本。近况仅取同赛季、同范围、同一榜单批次内已完场且开球时间已知的比赛，最多五场。

离线缓存没有可靠的逐赛季采集时刻，`source_acquired_at` 保持 `null`；`source_as_of` 只表示原资料的 `last_update`，不是采集或入库时间。缺来源截止时间时仍可显示参考资料，同时标明未知/过期，不能据此作为严格历史时点的模型输入。赛程中同一主客组合出现冲突外部 ID 时，两条一起隔离，不任意合并或重复计入概览。

### 使用范围与旧环境记录

- 单季导入器默认预览缓存。`--check-mapping` 在事务内预演后回滚，序列值可能前进。`--apply` 会发布，不能用作只读检查。数据库结构统一走[迁移执行器](41_模块化数据库迁移与兼容策略.md)。
- 2026-10-29 的容器测试读取了英超 2026–2027 单季 380 场、20 队。批次 2 有 70 场完场，批次 5 有 80 场完场。原容器名、映像和临时挂载参数已从操作说明移除。环境区别见[运行说明](54_本机运行与DockerDesktop弃用说明.md)。

## 有界更新与发布重试

更新入口固定使用已核实的英超 `36`、`2026-2027` 配置，不自动猜下一赛季。它按赛季取得完整赛程和总/主/客榜单，不逐场请求、不请求射手榜。发布的是完整参考修订；内容没变则不新增业务批次。

每次最多 8 次请求（包含重定向），间隔至少 3 秒，沿用 900 秒采集软时限、同缓存锁和访问拒绝冷却。两次新采集至少相隔 6 小时。完整性要求为配置中的队伍、主客双循环赛程及三类榜单；来源截止和真实采到时间均需已知，且不能过期或明显位于未来。校验失败时页面继续读取现行批次，不用半份资料替换。临时 SQLite 只是一次性解析适配器，随采集结束移除；原 6GB 历史副本不被改写。

```bash
# 真实采集并准备数据；不连接业务库。
.venv/bin/python -m scripts.titan007_refresh

# 用前一条命令返回的 run_id 核验已冻结数据；不再次请求网站。
.venv/bin/python -m scripts.titan007_refresh --resume '<run_id>'

# 已明确配置正确的本机 DATABASE_URL 后，发布同一份数据。
.venv/bin/python -m scripts.titan007_refresh --resume '<run_id>' --apply
```

回执位于 `runs/refresh-{run_id}.json`，完整冻结数据为相邻 `.payload.json`。回执记录源摘要、真实采到时间、HTTP 状态及预算、质量和发布批次；`requests` 是原采集次数，`requests_this_attempt` 是当前尝试的次数，resume 为 0。冻结文件和回执摘要或配置不匹配时拒绝发布。全量冻结数据总量接近 64MiB 时停止新采集，需核实并归档后再继续，不自动删除审计材料。失败不绕过间隔或冷却，发布失败重试也不重新下载。当前工作树尚未发布到运行镜像，CLI 应从这份代码运行；不要在旧 API 容器里直接执行尚不存在的新模块。

## 离线队徽同步

旧脚本曾把体彩原始球队 ID 直接用于 500.com 图片地址。不同来源的数字 ID 不能互换；现在只接受该供应商目录中核实的名称映射，未映射项明确报告，不猜 ID。

`configs/titan007/team_crests.json` 保存当前英超 20 队经目视核对的来源 ID、别名、图片来源和 SHA256。只将约 224 KB 已核对原图复制为前端静态素材，原始缓存仍被 Git 忽略。共享注册表用于联赛、比赛及其他既有 `TeamLogo` 消费者，不限于某一页面。

```bash
# 完全离线，不连接 PostgreSQL，不下载图片，也不触发模型。
.venv/bin/python scripts/jobs/build_team_icon_library.py \
  --sync-cached-crests data/sources/titan007
```

命令先核验全部来源图摘要、格式签名、别名唯一归属和路径范围，再更新本地素材及生成注册表；重复执行不改变输出。未知图片或摘要不符会中止，不自动采用尚未核实的图。保留其他队伍现有条目；原有同图重复别名不会被误判为跨队归属冲突。完整在线生成命令同样保留已核验的球探队徽，不再采用其他来源的数值 ID。

本次 8 项脚本回归、30 项前端相关用例、目标 Ruff/mypy、前端类型和构建检查通过。本机只重建 Web：20 图 HTTP 响应与摘要一致，黑红/极地 × 桌面/手机四组浏览器复核正常。API、Scheduler、Worker、PostgreSQL、Redis 容器 ID 不变，没有数据库迁移、数据导入或服务器发布。后续原图变化需重新核对并更新清单，不能以本次核验代替其他球队的素材审查。

## 2026-10-29 只读盘点结论

本次数据库约 6.11 GB（十进制），48 张业务/辅助表。数据库文件不含两份旧备份和单独图片目录的体积。

| 原表 | 实测记录数 | 使用价值与限制 |
| --- | ---: | --- |
| `league_results` | 90,731 | 260 个赛事、17 种赛季标识；包含未来赛程。已完场且有比分 68,951 条，不能把全表当训练样本 |
| `matches` | 18,348 | 86 个赛事的详情入口，比赛日期 2022-01-01 至 2027-03-07；18,326 条标记完场 |
| `lineups` | 725,194 | 覆盖 17,554 场；先核验实际/预计名单、来源球员 ID 和采到时间 |
| `match_stats` / `events` | 386,800 / 246,050 | 比赛内容与实际事件，适合赛后统计及赛前历史聚合 |
| `odds_history` | 6,671,800 | 赔率历史行，最需要有界增量与按范围读取 |
| `match_injuries` | 254,338 | 覆盖 16,866 场，但伤停发生日/预计回归字段均为空，不代表已知伤停全时间线 |
| `player_transfers` | 38,893 | 归属变化候选事实，需要球员身份和生效区间核对 |
| `player_appearances` | 725,147 | 现有脚本按首发/换人推算的分钟，不能作为官方出场分钟 |
| `player_stats` | 885 | 实际球员单场技术行明显少于推算出场表，不能混称完整球员技术库 |
| `league_standings` / `scorers` | 41,011 / 32,417 | 最新榜单/赛季资料；不是已经保存好的历史时点快照 |

`matches` 和 `league_results` 有 10,034 个来源比赛 ID 重叠，不能直接相加。队伍映射中有 180 条歧义、123 条未匹配，另外 122 条以模糊方法标记成功；即使写着 mapped，也不能直接升级为 FQP 已核实身份。详细比赛的 `source_published_at` 全为空；`first_fetched_at` 最早在 2026-10-24，不能证明这些事实在 2022 年赛前就被系统知道。原 `data_counts` 缓存有过期数字，盘点使用实际 SQL 计数。

球员资料和逐场阵容使用不同 ID 体系，目录还有 `50_000_000` 偏移生成的内部展示 ID。来源标准键至少包含“来源 + 实体类型 + ID 体系 + 外部 ID”；不能把数值相同或姓名相似视为同一人。球队所属也必须带日期与赛事范围。

## 消费边界

第三方赛程保留独立身份，不创建竞彩编号、销售或结算资格。参考资料用于显示与核查，训练和市场对照分别检查[历史资格](12_回测中心与模型评估.md)。赛后统计不能进入同场赛前特征，当前榜单和阵容不能覆盖旧赛季。杯赛须区分常规时间、加时与点球。缺来源发布时间或可用时间的后补事实不能冒充当时已知。

## 2026-10-29 采集样本

2026-10-29 在项目内的独立忽略缓存进行了少量公开接口检查：一次比分请求返回 296 场比赛、118 条来源联赛记录，目录实际落库 117 行；英超 2026-2027 资料使用 6 次请求（包含 2 次同域跳转），写入 380 条赛程、120 行积分榜、428 条射手榜记录。两批均成功，没有使用付费 API。已修复移植时重复 Referer 导致的 HTTP 400，并为请求头与受控跳转添加回归。其他采集命令已移入并按现有固定样本验证，不代表所有实时接口和所有赛事都已经实测覆盖。

## 验证与回退

针对快照/WAL、原目录保护、失败清理、只读入口、请求限额、冷却、重定向、数据目录、老库兼容及原解析/派生固定样本进行本地回归。公共来源的少量实际请求另存运行回执，不把离线通过当作长期接口可用证明。

```bash
.venv/bin/python -m pytest tests/test_data_sources/titan007 tests/test_scripts/test_data_catalog.py
.venv/bin/python -m pytest tests/test_api/test_league_data.py
# 真实 PostgreSQL 测试要求显式隔离库与数据库标记，未配置时跳过：
# tests/test_computation/test_league_reference_postgres.py
.venv/bin/python -m ruff check scripts/sources scripts/titan007_data.py tests/test_data_sources/titan007 tests/test_scripts/test_data_catalog.py
```

本批源码可以独立回退；原目录一直保留，来源缓存也可保留研究和重新导入。不要通过删除已有票据、官方数据或生产数据来回退采集器。
