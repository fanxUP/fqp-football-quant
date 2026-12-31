# FQP 足球量化研究系统

以足球比赛为研究对象，跨赛事追踪球队表现。目标是每场给出赛前判断并复盘，单独对照市场。个人购买范围仅限体彩官方在售选项。支持虚拟模拟和个人实票记录，不提供购票、收款或出票。

**继续开发先读[当前交接](docs/02_分阶段实施总计划.md#当前交接)。** [本机历史核验记录](PROJECT_MANIFEST.md)保留带时间的运行证据，不能代替当前回执。首页的预测数包含市场基线，不能直接当作独立模型覆盖数。

## 在已有的 macOS 原生环境查看系统

```bash
./ops/local/manage_local_stack.sh status
curl -fsS http://127.0.0.1:8080/health/ready
```

打开 [前端](http://127.0.0.1:8066/)，使用本机管理员会话登录。先在 [比赛列表](http://127.0.0.1:8066/#/matches) 查看一场比赛，再看 [系统监控](http://127.0.0.1:8066/#/data-health) 的采集和任务状态。服务就绪只能证明依赖可用，比赛和模型覆盖要另查。

首次安装、启动和重启见 [原生手册](ops/local/README_LOCAL_RUNTIME.md)。启动会应用增量迁移，操作前核对目标库。容器测试、原生运行和服务器发布的配置与数据各自独立，见 [运行环境](docs/54_本机运行与DockerDesktop弃用说明.md)。登录与改密见 [会话说明](docs/67_登录模块设计.md)，不要在文档、日志或提交中保存凭据。

## 项目目录

| 路径 | 职责 |
| --- | --- |
| [docs](docs/README.md) | 按业务查阅开发说明。只有页首交接安排开发 |
| [apps](apps) · [packages](packages) · [api](api) | 应用、共享模块与接口相关文件 |
| [scripts](scripts) · [configs](configs) · [sql](sql) | 采集与计算、配置和数据库脚本 |
| [tests](tests) · [ops](ops) · [templates](templates) | 验证、运行维护与任务模板 |
| [research](research) · notebooks · spreadsheets | 研究和分析材料 |
| data · personal_run · .runtime | 本地数据及运行相关目录，整理文档时不移动 |

## 开发入口

日常开发先核对 [仓库规则](AGENTS.md)、本页、[本机历史核验记录](PROJECT_MANIFEST.md)、[文档索引](docs/README.md) 和 [当前交接](docs/02_分阶段实施总计划.md#当前交接)。`.vibe/`、`.superpowers/`、历史验收和本机取证只供追溯。变更文档后运行 `python3 scripts/check_handoff.py`。

| 想弄清什么 | 去哪里 |
| --- | --- |
| 产品为谁解决什么问题 | [产品边界](docs/00_项目总览与边界.md) · [用户流程和验收场景](docs/01_PRD_产品需求文档.md) |
| 一场比赛如何从采集走到复盘 | [实现与数据流](docs/03_系统架构设计.md) · [数据契约](docs/04_官方数据采集与数据治理.md) |
| 哪些改动有用，哪些已经停止 | [12 月 26 日改动复核](docs/local-data-20261226/changes.md) |
| 如何核验数据和修改实现 | [只读查询](docs/05_数据库详细设计.md) · [开发工作流](docs/31_Codex开发工作流与提示词模板.md) · [文档索引](docs/README.md) |

只在已有 `main` 工作树顺序开发，保留未提交修改，详见 [AGENTS.md](AGENTS.md)。源码版本看 [VERSION](VERSION) 和 Git 提交，运行版本另核对。计划、测试和本机运行各自记录，发布需单独确认目标与授权。
