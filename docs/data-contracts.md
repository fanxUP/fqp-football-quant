# 数据目录与状态词汇

本页只解释代码中的公共词汇与目录用途。比赛、球队与时间的业务规则见[数据治理](04_官方数据采集与数据治理.md)，模型可用性见[特征构建](feature-pipeline.md)和[输入版本](prediction-input-revisions.md)。

| 问题 | 实现与边界 |
| --- | --- |
| 定义了哪些状态和用途 | [公共类型](../scripts/data_contracts.py)定义实体、事实、采集、解析状态和用途，`to_utc` 要求无时区时间显式指定来源时区 |
| 来源和用途在哪里查 | [目录](../configs/data_catalog.yaml)与[读取函数](../scripts/data_catalog.py)。`implementation=existing` 表示有实现，不能证明运行启用、账号权益或数据覆盖 |
| 来源身份如何判断 | [球队映射](../scripts/team_registry.py)按命名空间解析。目录代码 `api_football`、旧别名 `apifootball` 和历史来源标签 `api-football` 不可随意互换。当前映射不能证明过去某刻已知 |
| 来源配额如何控制 | [请求治理](request-governance.md)说明实际接入的客户端。目录登记不会开启发送 |

## 值、状态和单位

事实状态和采集状态是两个维度：

| 状态 | 定义 |
|---|---|
| value | 有可引用值；0/false 都是合法值，不能通过真假判断变成缺失 |
| confirmed_absent | 有覆盖/完整查询证据确认无记录，不是媒体没报道 |
| unknown / not_published / not_covered / not_applicable | 未知 / 未公布 / 来源不覆盖 / 不适用分别保留 |
| conflict / stale | 冲突 / 超过该信号有效期；不能隐瞒原值/证据 |
| not_requested / success / unavailable / quota_exhausted / forbidden / failed | 只说明采集过程，不直接证明有值或“无伤停” |

这些枚举不能自动解释历史空值。概率取 0–1，覆盖分取 0–100。金额需核对币种和估值日期，旧概率代理不能按真实金额重解释。特征列次序与版本查[特征定义](../scripts/feature_schema.py)。

## 用途和读写矩阵

| 数据域 | 写入责任 | 可声明用途/限制 |
|---|---|---|
| 官方比赛/市场/赛果 | 现有官方存储 | 研究/预测/展示/结算/运维，第三方不能覆盖官方身份/结算 |
| 外部观测/特征/球员 | 已登记来源/构建任务 | 模型/模块共享获准事实，按截止/来源/版本读 |
| 新闻 | 旧流程已退役 | 保留历史记录，不作当前输入 |
| 模型输出/工件 | 已登记训练/推理任务 | 按活动/影子与用途读，不因 active 就获准正式 |
| 资金/票据 | 原资金/票据事务 | 仅对应授权业务读取，通用模型/LLM 不可取得原始账本 |
| provider 凭据/会话 | 原 provider store | 仅凭据管理内部路径，不进入共享返回 |

`get_data_product(purpose=...)` 校验元数据声明。服务端授权、数据库实际权限、训练样本资格还需分别检查。结构变更见[迁移规则](41_模块化数据库迁移与兼容策略.md)。
