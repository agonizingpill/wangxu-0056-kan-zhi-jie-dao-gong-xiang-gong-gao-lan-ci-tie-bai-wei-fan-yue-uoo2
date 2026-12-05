# 刊值 · 街道共享公告栏磁贴摆位翻阅计量

文苑街角由四位社区人员轮管共享公告栏。常规活动贴和服务贴争抢视平位置，手工翻阅登记需要考虑进出客流，审批换人后容易倒置贴出顺序或压住应急磁槽。系统保存许可、物理槽宽、翻阅计量及回收凭据，用计数模型预估版位表现，签贴仍受次序、有效窗、槽位和实物冲突约束。数据为合成演示。

| 角色 | 职责 |
|---|---|
| operator | 开展示计划、估计、实物回收与计数 |
| admin | 登许可、参考计数、审签实物挂条 |
| viewer | 查看许可、版位模型和回收记录 |

1. 08:30 查看 `WY-STREET` 四条磁轨，`RAIL-911` 留应急。
2. 08:35 核对 `NOTE-A11` 与 `NOTE-A12` 的许可到点。
3. 08:40 按 160 位经过者建立展示计划。
4. 08:43 计算视平、中位及边缘位置的预期翻阅。
5. 08:45 对照早贴顺序先签 A11，普通贴不得占预留架。
6. 10:00 回收 A11 的实物、160 人和 32 次计数。
7. 10:03 更新 A12 模型后择可用宽槽，保留其新数据摘要和签号。
8. 11:00 回写 A12 的回收时钟和计数。

## 启动与使用

```sh
cp .env.example .env
docker compose config --quiet
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
```

查 `docker compose port gateway 80`、 `GET /health` 和 `GET /openapi.json`。 `POST /auth/login` 接受 `username`、`password`，之后用 Bearer Token。演示 `admin`、`operator`、`viewer` 的密码分别为 `admin-wangxu-demo`、`operator-wangxu-demo`、`viewer-wangxu-demo`。

从 `GET /street-boards/WY-STREET` 读许可和槽。使用 `POST /placement-plans` 建档，在该档的 `/count-forecast` 下提交作业，`GET /jobs/{id}` 查询。管理员调用 `/mounting` 领实物批准，值班 `/returns` 登回收，`GET /placement-plans/{code}` 回读完整记录。

| 技术 | 作用 |
|---|---|
| Python 3.12 / FastAPI | 许可、物理槽、挂条和计数 |
| SciPy / NumPy | NB2 极大似然 |
| PostgreSQL | 持久版位、计数和回收 |
| Redis / Nginx | 心跳和 API 代理 |
| Docker Compose | 五服务 |

三端口、数据库、JWT 与 demo 开关见 `.env.example`。初次可覆写 `DEMO_ADMIN_PASSWORD`、`DEMO_OPERATOR_PASSWORD`、`DEMO_VIEWER_PASSWORD`。本机进入 `backend/` 安装依赖，用 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET`、`PROJECT_ID` 运行 `uvicorn main:app` 和 `python -m core.queue_worker`。

## 模型

拟合负二项 NB2，偏置项取经过人数除以 100 的对数，自变量为槽高、告示类别与雨天。离散系数与回归值使用加轻量正则的极大似然，保留历史摘要、样本数与系数。一次完好并按时回收的计数补进新一轮拟合。迟收事实保留但排除训练。签帖须使用当前训练集。枚举 `Category`、`Visibility` 见 `backend/domain/contracts.py` 与迁移 010。MIT License，见 [LICENSE](LICENSE)。
