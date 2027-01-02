# 本机开发与隔离验证

本电脑用于开发项目源码；正式运行环境将来部署到其他服务器。本手册只介绍源码预览和本机隔离测试，不描述当前采集计划、旧发布版本或备份状态。

## 源码预览

从仓库根目录执行：

```bash
./ops/local/run_local_dev.sh
```

打开 `http://127.0.0.1:5173/`。Vite 预览前端源码，API 监听 `127.0.0.1:8081` 并自动重载。脚本只启动开发 API、前端和 dev 沙箱，不启动 Scheduler、Worker 或采集任务。接口免登录，只能留在本机，不要转发到外网。按 `Ctrl+C` 关闭本次预览进程。

需要单独运行 API 时：

```bash
.venv/bin/python -m scripts.local.sandbox api dev
```

## 隔离开发与测试

按实际影响选择一项或几项，不需要为了局部源码改动启动正式服务或整套 CI。

```bash
# 前端：只运行指定测试文件
npm --prefix apps/frontend test -- src/features/war-room/RoomLink.test.tsx

# 不需要数据库的 Python 单测
.venv/bin/python -m scripts.local.sandbox unit test tests/test_local/test_local_dev_runtime.py

# 需要数据库行为的测试：只使用独立 test 沙箱
.venv/bin/python -m scripts.local.sandbox pytest test tests/test_local/test_sandbox.py
```

`unit` 将数据库连接指向不可达占位地址，并标记为无数据库测试。`pytest test` 使用独立的本机 PostgreSQL/Redis test 沙箱；按需应用仓库迁移并补入固定合成样本，不连接业务库。将测试文件放在参数前，可用 Pytest 的 `::test_name` 限定单项。

## 沙箱数据

dev 与 test 的 PostgreSQL 数据目录及 Redis socket 分别位于 `.runtime/sandbox/dev` 和 `.runtime/sandbox/test`。PostgreSQL 只监听本机 Unix socket；测试库名分别为 `fqp_dev`、`fqp_test`。样本定义在 [sample.sql](../../scripts/local/sample.sql)，固定覆盖 2026-10-05 至 2026-11-05 的合成比赛、挂牌状态和报价缺项。它不是生产副本，清理或重置前先确认没有需要保留的本机测试结果。

测试结束后按需停止沙箱服务：

```bash
.venv/bin/python -m scripts.local.sandbox stop dev
.venv/bin/python -m scripts.local.sandbox stop test
```

新增迁移后重启相关沙箱以加载迁移。不要编辑已登记迁移；测试库行为与服务器迁移发布是不同的验证范围。

## 其他测试和发布

Docker 测试见 [独立说明](../docker-test/README.md)；未来服务器发布见 [服务器手册](../server/README.md)。
