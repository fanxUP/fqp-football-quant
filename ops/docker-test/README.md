# 可选 Docker 集成测试栈

普通页面开发使用[本机源码预览](../local/README_LOCAL_RUNTIME.md)，无需运行整套容器。本栈只在需要验证 Compose、服务间调用或容器内迁移时使用。

`compose.desktop-test.yml` 使用独立 PostgreSQL/Redis 卷和回环端口，并设置 `FQP_MODE=local_development`、关闭官方来源。它仍会启动 API、Scheduler 和 Worker，执行数据库初始化并占用较多资源；不要把它当作轻量预览或正式服务。

运行前检查 Compose 文件与私密 `.env`，确认连接地址和卷属于测试环境。镜像基线、GitHub 提交号和旧运行回执不固定在本手册内；当前服务和迁移行为以工作树中的 Compose、镜像构建文件及代码为准。

```bash
docker compose -p fqp-local-integration --env-file .env -f compose.desktop-test.yml up -d --build
docker compose -p fqp-local-integration --env-file .env -f compose.desktop-test.yml ps
docker compose -p fqp-local-integration --env-file .env -f compose.desktop-test.yml logs --tail=100
docker compose -p fqp-local-integration --env-file .env -f compose.desktop-test.yml down
```

默认前端为 `http://127.0.0.1:18066`，API 为 `http://127.0.0.1:18080`。普通 `down` 保留测试卷；只有明确需要删除隔离测试数据时才用 `down --volumes`。不要在日志或提交中暴露 `.env` 内容。
