# 赛事中心：联赛资料

竞彩与联赛资料共享赛事中心和 PostgreSQL。英超、英冠六个赛季批次的构建见[发布脚本](../scripts/english_league_reference.py)，读取见[联赛接口](../apps/backend/src/routers/league_data.py)。单个赛季的来源快照导入另见[球探接入](titan007-data-source.md#英超共享数据接入)。

玩法、积分和时间口径可作为数据合同参考；批次数量、页面状态、素材覆盖和测试结果均为记录当时的快照。核对当前覆盖时读取现有接口和数据库，不从旧本机或 Docker 计数推断。

## 英超、英冠常规赛积分榜

本地 2024–2025 至 2026–2027 赛季使用已发布的球探历史批次（含已核实的体彩补充比分）。读取赛季时按同一批次计算榜单，不写回数据库。下文旧 Docker 批次的来源榜单规则仅适用于原有快照。

- 总榜、主场榜、客场榜分别统计对应比赛，近况榜只统计最近 5 场。每榜战绩从左到右由早至晚，不足 5 场按实际场数展示。只计已完赛常规赛，英冠升级附加赛仍可在赛程赛果中查看。赛程覆盖数包含附加赛，概览不含。
- 胜 3 分、平 1 分、负 0 分。依次比较积分、净胜球、进球数，全部相同则并列。总榜先减已核实扣分再排序，允许负分。主客场和近况不扣分。不模拟官方额外决胜规则。
- 赛季 API 默认使用 `dataset=reference`，可传带时区的 `before`。核实竞彩归属的 `dataset=verified` 不支持该参数，具体限制见[赛季筛选](football-fixture-identity.md#赛事中心赛季筛选)。页面按北京时间输入，切换榜单保留，切换栏目或赛季清除。未指定时使用本批次全部完场赛果。普通场次以开球加 3 小时估算完场。存在时间差时取较晚开球，补录场次还需达到补录可用时点，详见文末 A 核查。该时间是估算值，不能证明当时已公布赛果，也无法还原后续改判前的比分。禁止作为严格时点回测依据。
- 赛前未踢的球队保留零场记录。常规赛主客对阵缺失或重复时停止生成榜单。未接入该历史批次的赛季继续按原有来源展示。

### 扣分来源与回看边界

球探 totalScore 的下标 16 为净积分，17、18 为累计扣分和说明，保存在 league_standings 的 points、deduction、deduction_reason。缺字段保留空值。旧缓存要重新采集才有扣分明细。核对公式为净积分加累计扣分等于胜场乘三加平场。

球探未给逐次时间。scripts/english_standings.py 的 SANCTIONS 按英冠赛季和球探球队 ID 记录已核实事件，经对应批次比赛映射到本地球队。新处罚须核对公告后更新，不自动将累计数回填历史。赛季初按该联赛首场开球计入。即时处罚只核实到英国日期，为防止提前使用，回看从英国次日零点计入，处罚当天可能滞后。以下为北京时间计入点，并非公告时刻。

| 赛季 | 球队与依据 | 扣分 | 回看计入点 |
|---|---|---:|---|
| 24/25 | [谢菲尔德联](https://www.efl.com/news/2024/april/11/efl-statement--sheffield-united-football-club/) | 2，另两分缓期未计 | 2024-08-10 03:00 |
| 25/26 | [谢菲尔德星期三进入管理](https://www.efl.com/news/2025/october/24/efl-statement--sheffield-wednesday-football-club/) | 12 | 2025-10-25 07:00 |
| 25/26 | [谢菲尔德星期三违反付款义务](https://www.swfc.co.uk/news/2025/december/01/club-statement/) | 6 | 2025-12-02 08:00 |
| 25/26 | [莱切斯特城](https://www.premierleague.com/en/news/4581043/premier-league-statement-leicester-city-05-february-2026) | 6 | 2026-02-06 08:00 |
| 25/26 | [西布罗姆维奇](https://www.itv.com/news/central/2026-04-24/west-bromwich-albion-immediately-deducted-points-for-financial-breaches) | 2 | 2026-04-25 07:00 |
| 26/27 | [南安普敦](https://www.skysports.com/football/news/13544383/southamptons-appeal-against-championship-play-off-final-explusion-dismissed-after-spygate-scandal) | 4 | 2026-08-15 03:00 |

## 页面能力与覆盖快照

- `#/events`：默认仍为竞彩比赛，沿用官方编号、分页与单场详情。
- `#/events?view=league` 读取已发布的赛季、球队和榜单，无批次时显示待接入。2026-12-27 原生库为英超、英冠各三季。10 月容器单赛季的覆盖量只适用于当时的环境。
- 页面已实现赛季概览、总/主/客/近况积分榜、轮次和状态筛选、20 场分页、球队列表和本赛季球队子页。
- 当前 20 支英超球队使用经逐图核对的球探本地队徽；共享注册表统一中文、英文和繁体别名，页面不向外站请求图片。素材更新方法见 [离线队徽同步](titan007-data-source.md#离线队徽同步)。其他联赛的旧素材尚未逐一核查。
- 来源、批次、数据截止（北京时间）、覆盖和过期分别展示。缺失值不当作 0；真实 0、扣分后的负积分保留。
- 主客/近况没有覆盖时不借用总榜。非完整榜单不发布为排名；后续适配器应提供上一完整批次，不能拼接逐队最新行。
- 同赛季手动刷新失败保留上次成功数据；切换赛季或筛选后清除旧结果，迟到响应不能覆盖新结果。目录、赛季、赛程各自显示读取失败并允许重试。
- 仅 `officialMatch.verification=verified` 且官方 ID 为正安全整数的参考赛程，才提供已有 `#/matches/:id` 入口。参考 ID 本身不用于单场分析。

球员榜、xG/xPts、赔率复制、模型接线和赛季情景模拟不在本批实现。页面浏览不会触发采集、外部网站请求、供应商调用、轮询、模型训练或业务写入。

## 实现与后续接数边界

代码入口：`apps/frontend/src/pages/EventsPage.tsx`；联赛功能位于 `apps/frontend/src/features/league-center/`。

- [数据源类型](../apps/frontend/src/features/league-center/types.ts)定义 `catalog(dataset?)`、`season(competitionSeasonId, dataset?, before?)` 和 `fixtures(query)`，对应 `/api/league-data/catalog`、`/api/league-data/seasons/{id}`、`/api/league-data/seasons/{id}/fixtures`。
- `dataSource.ts` 的默认来源为 `sharedLeagueSource`，复用既有 `apiClient`。`disconnectedLeagueSource` 仅用于明确的空态测试。运行时不使用示例球队、虚构榜单，也不把竞彩子集冒充完整联赛。
- `LeagueCenter.tsx` 接受可替换的 `source`；赛程查询携带赛季资料的 `batchId`，并拒绝不同批次响应。浏览器不抓外站或直接读取 SQLite。
- `state.ts` 负责校验/恢复 hash 参数；已配置的唯一当前赛季可以作为默认，不按浏览器年份猜赛季。显式指定但不存在的赛季/球队不静默替换。选择赛季、标签、范围、轮次、状态、页码和球队可刷新恢复，浏览器返回/前进会恢复同路由状态。

当前读取与后续扩展遵循：

1. 赛事/赛季/球队 ID 使用 FQP 规范身份，跨年赛季、升降级与同名队显式区分。未核实的参考赛程保持独立命名空间，不能产生官方编号、停售或结算事实。
2. 每个积分榜范围来自完整同批次，注明来源、截止、阶段规则。扣分、判罚采用真实来源值；近况限定所选联赛和赛季，按由早到晚记录实际场数，最多 5 场，不填造缺场。
3. `overview` 由去重、状态和最终比分合格的比赛聚合。部分覆盖显示“样本统计”，覆盖分母未知时返回 `null`，不能仅凭批次完整声称赛季赛程全量。
4. `asOf`、`kickoff` 使用带时区时间。数据截止与浏览器读取时间分开；来源取得时间和更正历史按实际证据核对，未知时不能由页面推断。
5. `fixtures(query)` 在共享后端按赛季、轮次、状态、可选球队筛选并稳定排序、分页，`total` 是精确筛选总数，不是当页行数。`upcoming` 只包含未开赛，延期独立分类；轮次 ID 使用 1–64 位字母/数字/下划线/连字符的稳定标识。
6. 后端继续使用现有鉴权、请求去重和超时。第 118 号增量迁移、英超参考批次导入与读取已在隔离 PostgreSQL 验证，并在已有本机 Docker 测试库启用；该旧测试栈同时补齐了现行 107–117 迁移。本轮没有新增依赖，浏览页面不会消耗来源请求预算。

示例链接（ID 仅解释格式，实际必须来自已接入目录）：

```text
#/events?view=league&competition_season_id=<canonical_id>&tab=fixtures&round=<round_id>&page=2
#/events?view=league&competition_season_id=<canonical_id>&tab=teams&team_id=<canonical_team_id>
```

## 本地验证

固定数据仅在 `LeagueCenter.test.tsx` 内用于组件验证，不进入运行目录或数据库。关联测试覆盖空态无网络、未知与0、扣分、缺失范围、批次不完整/过期、分页与筛选、未核实映射、错误与重试、错误赛季/球队、迟到响应、同路由恢复。

```bash
cd apps/frontend
npm test -- --run src/pages/EventsPage.test.tsx src/features/league-center/state.test.ts src/features/league-center/LeagueCenter.test.tsx
npm run typecheck
npm run build
```

组件和隔离 PostgreSQL 验证覆盖读取契约、真实缓存导入与 HTTP。后续本机启用还通过 25 项真实 HTTP 检查、黑红/极地 × 桌面/手机四组浏览器检查；浏览器没有页面错误、业务写入或外域尝试。这些结果不代表模型效果或生产发布通过。随后修正了旧脚本跨来源套用 ID 导致的当前英超队徽错图：8 项脚本回归、30 项相关前端用例、20 图真实 HTTP 摘要及四组浏览器复核通过。

## A 跨来源核查与时间边界（2026-12-27）

在已注入本机数据库连接的环境运行 `python -m scripts.audit_english_reference <补充修复球探逐队比对.csv>`。使用第四阶段保存的同批球探逐队数据，脚本以只读可重复读事务调用联赛服务。输出批次、内容摘要、时间差（球探减官方，秒）、严格时间排除清单、补录及名次差异（联赛、赛季、范围、球探球队 ID、系统名次、球探名次）。新批次需配套更新比对输入。统计、近况、身份或比分不符会中断，名次及时间差需单独复核。脚本不发布数据。

历史批次 3 对应联赛批次 13–18。2,806 场去重，直接关联官方 1,345 场比分一致。批次 15 内 3004014、3004017 由已核实的官方比赛 16、17 补入 1–1、1–2。原球探状态保留。北京时间 16:58:29.569658 前一秒与入库时分别计入英超 165、167 场，交锋查询也在边界切换。交锋另要求官方记录已更新。普通完赛仍按开球加三小时估算，无法追溯全部历史更正。八场时间差见[逐场清单](../PROJECT_MANIFEST.md#跨表复核与可重复口径)，原因未核准，严格回测排除。榜单及交锋回看按较晚开球估算完赛，目标比赛截断取较早时间。八场在估算完赛前一秒和到点各复核一次，计数均增加一场。

总榜 132 条完全匹配。主客 264 条统计及近五一致，主场 33、客场 35 条名次不同。67 条涉及来源排名与积分高低逆序，例如 2024–25 英超主场纽卡斯尔联 38 分来源第 3，切尔西 41 分来源第 5。保留积分、净胜球、进球排序，不猜测来源内部规则。前端刷新重读已发布批次，不触发采集。发布脚本仍针对已审定的六赛季快照校验数量，不能直接当作自动滚动发布作业。
