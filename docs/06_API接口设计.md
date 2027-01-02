# 06_API接口设计

本页列出部分业务接口。对照 [OpenAPI 契约](../api/openapi.yaml)、[应用注册](../apps/backend/src/app.py) 与 [契约测试](../tests/test_api/test_openapi_contract.py) 维护。下列兼容路径映射到同名的 `/api/` 处理器，登录要求见 [会话说明](67_登录模块设计.md)。路径存在只证明路由可达，鉴权、输入和实际数据另验。

## 核心接口

### 官方赛程
- GET /api/v1/official/matches?date=YYYY-MM-DD
- GET /api/v1/official/matches/{match_id}
- GET /api/v1/official/matches/{match_id}/odds-snapshots

### 模型预测
- POST /api/v1/models/predict/date/{date}
  日期须为北京时间当前业务日，按体彩业务归属执行已到排程时间的预测。
- GET /api/v1/models/predictions?match_id=xxx
- GET /api/v1/models/versions

### 推荐引擎
- POST /api/v1/recommendations/generate?date=YYYY-MM-DD。默认北京时间当前业务日，仅支持当前业务日。预测和推荐的 POST 请求默认 `dry_run=true`，只校验日期，传 `false` 才执行。
- GET /api/v1/recommendations/daily?date=YYYY-MM-DD。按预算日期查询已留存的票单，未关联预算的旧票单按北京时间创建日归档。省略日期则查询当天。
- POST /api/v1/recommendations/{ticket_id}/invalidate
- GET /api/v1/tickets?status=generated&limit=20&offset=0。该接口和每日推荐查询的 `total` 都是分页前的匹配总数，`limit=0` 只返回总数。

### 实票
- POST /api/v1/real-tickets/upload
- POST /api/v1/real-tickets/{id}/confirm
- GET /api/v1/real-tickets?date=YYYY-MM-DD
- POST /api/v1/real-tickets/{id}/settle

### 复盘
- GET /api/v1/reviews/daily?date=YYYY-MM-DD
- GET /api/v1/reviews/weekly?week_start=YYYY-MM-DD
- GET /api/v1/reviews/monthly?month=YYYY-MM

### 单场作战室
- GET /api/war-room?day=YYYY-MM-DD：按北京时间返回比赛目录；可用 `official` 或 `fixture` 精确定位，不能同时传入。
- GET /api/war-room/{fixture_id}：读取该比赛的单场看板。
- GET /api/war-room/assets/player/{player_id}：读取已核验的本地球员头像；未收录时返回404。

### 回测
- POST /api/v1/backtests
- GET /api/v1/backtests/{id}

### 传统足彩
- GET /api/v1/pool/issues
- POST /api/v1/pool/issues/{id}/generate-combinations

### 任务监控
- GET /api/v1/agent-summary
