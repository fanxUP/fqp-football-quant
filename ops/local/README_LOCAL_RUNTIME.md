# FQP macOS 原生运行手册

本页仅适用于 `ops/local/` 原生栈。它使用 Homebrew PostgreSQL 18、Redis 和 launchd，默认前端 8066、后端 8080。

## 使用规则

1. 首次安装在项目工作树内准备私密 `.env.local`，再使用下列入口。原因：脚本根据自身位置定位项目及环境文件。
2. 启动、重启和迁移前核对目标数据库及授权范围。原因：`manage_local_stack.sh start` 会执行增量迁移，并非只读操作。
3. 使用同一管理入口控制原生栈，避免另开重复 Scheduler/Worker。原因：`com.fqp.local-stack` 已监管四个应用进程。
4. 初始登录后修改公开默认密码 `admin123`。原因：默认密码只能用于首次配置。
5. 本机已独立安装 [备份与恢复验证](#备份与恢复验证)。主栈不负责启动备份，不能用重启采集器的方式补跑。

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

稳定页使用 127.0.0.1:8066 和本机 Vite preview，读取 .runtime/frontend-builds 下选中的产物。独立开发页使用 5173 和 8081。表中的 publish dev 属于正式前端回退操作，仍连接正式 API，日常开发不要调用。前端发布短暂重启页面服务，核对首页内容，失败尝试切回原版本。首次回退目标为开发模式。旧产物保留以供回退。

API 命令会短暂停止接口并检查 /health。先确认没有进行中的接口任务，代码和依赖可直接使用。它不切换代码快照，回退需恢复原 API 代码再重载。登录仍遵循后端版本校验。以上操作不执行迁移，不向采集或调度发送控制命令。发布后对照进程号和心跳，另行核查实际页面及业务接口。

## 隔离开发与测试

在仓库根目录运行。需要本机 PostgreSQL 工具、Redis、Node 和已安装依赖。无需启动正式栈。两个终端分别启动开发 API 和前端。

```bash
.venv/bin/python -m scripts.local.sandbox api dev
.venv/bin/python -m scripts.local.components dev
```

打开 http://127.0.0.1:5173/ 。开发 API 只监听 127.0.0.1:8081，本机免登录。不要对外转发。开发命令不拉起采集、调度或 Worker。直接启动旧 API、单独跑业务脚本或调用发布命令仍可能使用正式配置。

定向测试示例使用 uv 的独立依赖环境，不向正式 .venv 安装测试包。已安装测试依赖的 Python 可直接从 python -m 开始执行。

```bash
uv run --no-project --with-requirements requirements.txt --with pytest==9.1.1 --with pytest-asyncio==1.4.0 python -m scripts.local.sandbox pytest test tests/test_local/test_sandbox.py
```

开发和测试各自在 .runtime/sandbox/dev 和 .runtime/sandbox/test 中保存独立的 PostgreSQL 数据目录、Redis 套接字及密码文件。PostgreSQL 分别使用 fqp_dev 和 fqp_test，套接字编号 55431 和 55432，均不监听 TCP。Redis 不持久化。首次启动按编号应用仓库 SQL，之后只加载新增文件。不要改写已应用的迁移。样本见 [sample.sql](../../scripts/local/sample.sql)，重复启动按主键补缺，不重置手动修改。固定比赛日期为 2026-10-05 至 2026-11-05，今日列表可能为空。负编号只用于样本。样本包含 8 队、32 场、24 场完赛、16 场挂牌、16 场未挂牌、两次赛前报价及缺价、缺停售时间情形。

关闭前端和 API 后按需停用对应服务，数据目录留待复用。

```bash
.venv/bin/python -m scripts.local.sandbox stop dev
.venv/bin/python -m scripts.local.sandbox stop test
```

## 备份与恢复验证

**切换前**　已安装的 local.fqp.backup-restore 仍只传 --scheduled，按原逻辑备份并恢复。修改仓库不会替换已注册的 plist。无参数手动调用会退出。

**切换后**　新生成的 plist 使用 --scheduled --daily。每天 05:22 检查，06:22 补检。需北京时间、用户已登录。最近 18 小时已有校验成功且归档和摘要仍在就跳过。采集心跳过期、赔率任务忙、近五分钟轮询异常或耗时达到两秒、前后 15 分钟有开球或空间不足 10 GiB 时不启动。两种方式共用互斥锁、低优先级和时间窗口。

- 每日只生成一次自定义归档，检查 SHA-256 和关键表目录。backup_logs.restore_test_passed 为空表示未演练。36 小时内成功且归档校验通过可满足每日健康检查。/api/ops/backups 的 archive_healthy 与更严格的 passes_stage8 分开，后者仍要求该条记录含成功恢复证据。
- 完整演练建议每月一次，单独选择空闲窗口以 --drill 手动执行。仅使用最近一条合格归档，重新校验后恢复到私有临时实例，不再次导出。独立回执 last-drill.json 记录文件名、摘要、时间和结果，不回写旧记录或增加备份次数。
- 本机目录为 ~/Library/Application Support/FQP/backups，不自动删除，无异机副本。替换计划时先确认没有任务运行，保存原 plist 以便回退，仅切换该独立标签。检查 launchctl list local.fqp.backup-restore 和 .runtime/backup-restore.err.log。进程正常退出也可能是安全跳过。

仅首次安装时在项目根目录运行以下命令。停用时只对该独立标签执行 `launchctl bootout "gui/$(id -u)/local.fqp.backup-restore"`，先确认无备份正在运行。

```bash
plist="$HOME/Library/LaunchAgents/local.fqp.backup-restore.plist"
.venv/bin/python -m scripts.local.backup_restore --write-plist "$plist" &&
  plutil -lint "$plist" && launchctl bootstrap "gui/$(id -u)" "$plist"
```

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

## 独立目录发布与回滚（待切换）

当前安装的服务沿用旧入口。以下流程只用于新宿主。宿主目录放在源码树外，路径宜短，避免 macOS Unix socket 长度限制。宿主使用单独的 Python 3.14 虚拟环境、受保护的 .env.local、data 和 .runtime。不要把源码目录或开发虚拟环境链接到宿主。发布只切代码，不迁移数据库、清空缓存、复制密钥或自动安装 LaunchAgent。

从源码目录用 python -m scripts.local.releases "$HOST" 调用下列子命令。

| 操作 | 行为 |
| --- | --- |
| `build` | 从已提交 HEAD 归档，独立 npm ci 和构建，输出版本名。保留上个版本目录 |
| `init --tag "$TAG"` | 新宿主仅执行一次，固定监管器、启动脚本与四个初始版本，不启动服务 |
| `status` | 读取已启动宿主的进程、端口和各组件的 [当前版本, 上一版本] |
| `publish backend --tag "$TAG"` | 只替换 API，确认数据库和 Redis 就绪后原子写入版本记录 |
| `rollback frontend` | 仅回到前端上一版本，验证首页与目标产物一致 |
| `publish scheduler --tag "$TAG"` | 仅替换调度进程，检查新 PID 和新心跳 |
| `rollback scheduler` | 回到上一调度版本，已启动的独立任务继续使用原代码 |

四个组件均支持 publish 和 rollback。worker 额外要求 --maintenance，须先人工核实无在途抓取和临近采集窗口。该参数不自动判断空闲。切换采用先停后启，目标组件短暂不可用。启动检查失败会重启旧版本，若恢复也失败，检查宿主日志和 status。健康检查不代表业务执行成功。代码回退无法撤销已写入的业务数据。Python 依赖文件变化需另备兼容环境，禁止原地覆盖共享依赖。

首次切换须另行安排。先在宿主 .venv 安装宿主 requirements.txt，准备正式配置、历史文件和所需额外依赖，核对数据路径与数据库兼容性。使用宿主内 scripts.local.local_stack_launch_agent 生成指向宿主的配置。先留存旧配置，避免新旧监管器或采集进程并行。旧版 manage_local_stack.sh、components publish/api 不用于新宿主。监管器自身的更新留到维护窗口。

独立计划任务换用宿主工作目录及其 .venv/bin/python -m scripts.local.pinned_job scripts.fixture_daily --due 等入口，保留原模块和参数，将日志和数据路径指向宿主，额外依赖装入宿主环境。每次启动读取当时 scheduler 的已验收版本。未替换的旧 plist 仍会读取开发目录。备份计划单独管理。

隔离自测可先启动 scripts.local.sandbox start dev，再用项目 Python 运行 -m scripts.local.release_smoke，结束后停止 dev 沙箱。自测使用两份工作区快照、临时宿主和随机本机端口，关闭对外采集，调度只运行心跳。测试版本不可用于正式宿主。
