# FQP macOS 原生运行手册

本页仅适用于 `ops/local/` 原生栈。它使用 Homebrew PostgreSQL 18、Redis 和 launchd，默认前端 8066、后端 8080。

## 使用规则

1. 首次安装在项目工作树内准备私密 `.env.local`，再使用下列入口。原因：脚本根据自身位置定位项目及环境文件。
2. 启动、重启和迁移前核对目标数据库及授权范围。原因：`manage_local_stack.sh start` 会执行增量迁移，并非只读操作。
3. 使用同一管理入口控制原生栈，避免另开重复 Scheduler/Worker。原因：`com.fqp.local-stack` 已监管四个应用进程。
4. 初始登录后修改公开默认密码 `admin123`。原因：默认密码只能用于首次配置。
5. 全量备份按显式需要调用 `scripts/jobs/verify_backup.py`，以 `BACKUP_DIR` 或默认 `./backups` 为准。原因：当前代码没有每日全量自动备份任务。

## 安装与启动

```bash
cp .env.local.example .env.local
./ops/local/setup_local_latest_macos.sh
./ops/local/manage_local_stack.sh start
```

## 独立交付

在仓库根目录执行。新版监管器在下次正常维护启动时接管组件控制。采集期间不要整栈重启。已登记的旧监管器通过 .runtime/frontend-builds/legacy.pid 过渡，只适用于本机默认端口，status 显示 legacy。控制命令校验监管器目录、父子关系和独立进程组，禁止重启采集和调度。控制套接字生效后优先使用新版，可移除过渡标记。

| 目的 | 命令 |
| --- | --- |
| 查看当前版本、端口和进程号 | `.venv/bin/python -m scripts.local.components status` |
| 按需开发，Ctrl+C 关闭 | `.venv/bin/python -m scripts.local.components dev` |
| 低优先级构建当前工作区，记下输出的 web- 目录名 | `.venv/bin/python -m scripts.local.components build` |
| 发布或回退到指定构建 | `.venv/bin/python -m scripts.local.components publish web-实际目录名` |
| 回退到开发模式并验证 Vite 客户端 | `.venv/bin/python -m scripts.local.components publish dev` |
| 仅重载当前工作区 API | `.venv/bin/python -m scripts.local.components api` |

稳定页使用 127.0.0.1:8066 和本机 Vite preview，读取 .runtime/frontend-builds 下选中的产物。开发页使用 127.0.0.1:8067，默认代理同一个 8080 API，写操作仍影响业务数据。自定义端口时给 dev 传入 FQP_BACKEND_PORT。两页都仅在本机使用。前端发布短暂重启页面服务，核对首页内容，失败尝试切回原版本。首次回退目标为开发模式。旧产物保留以供回退。

API 命令会短暂停止接口并检查 /health。先确认没有进行中的接口任务，代码和依赖可直接使用。它不切换代码快照，回退需恢复原 API 代码再重载。登录仍遵循后端版本校验。以上操作不执行迁移，不向采集或调度发送控制命令。发布后对照进程号和心跳，另行核查实际页面及业务接口。

## 管理

```bash
./ops/local/manage_local_stack.sh status
./ops/local/manage_local_stack.sh restart
./ops/local/manage_local_stack.sh stop
```

原生入口校验 PostgreSQL 为 `127.0.0.1:5432/fqp`、Redis 为 `127.0.0.1:6379/0`；这些是本入口的约束，不是其他环境的全局地址。

## 排查入口

应用日志：`.runtime/local-stack.launchd.err.log`、`.runtime/local-stack.launchd.out.log`。原生默认健康地址：`http://127.0.0.1:8080/health`，前端：`http://127.0.0.1:8066/`。

- 数据库或 Redis 不可用时先核对依赖状态和日志，再决定是否重启。原因：应用守护进程只能恢复应用子进程，不能修复数据库数据。
- 恢复操作使用已核实的备份和目标库。原因：归档校验与恢复验证是两个独立结果。
