# 草莓工业AI小工单 · 后端服务

FastAPI + SQLAlchemy 2.0(async) + MySQL 8 / SQLite 的分层实现，严格对齐
`docs/` 下的详细设计文档（架构、库表、接口、验收）与 `../prd/` 的需求条目。

## 目录结构

```
app/
├── main.py              # 应用装配：中间件、异常处理、路由挂载、统一信封
├── cli.py               # 运维命令：init-db / seed / reset
├── core/                # 与框架无关的内核
│   ├── config.py        # pydantic-settings 配置
│   ├── context.py       # RequestContext（tenant/user/device/traceId）
│   ├── errors.py        # AppError + 错误码字典
│   ├── security.py      # 口令哈希、JWT 签发/校验、脱敏
│   ├── middleware.py    # Trace / 访问日志 / 限流 / IP 策略
│   └── state_machine.py # 工单、任务、报工、单据的合法流转
├── infra/               # 基础设施
│   ├── db.py            # 异步引擎、会话、@transactional 事务边界、死锁重试
│   ├── redis.py         # 缓存（Redis / 进程内降级）、key 生成
│   ├── numbering.py     # 单号规则生成
│   └── logging.py       # JSON 结构化日志
├── models/              # 177 张表（SQLAlchemy 2.0 Mapped 风格）
├── repositories/        # 纯数据访问：不提交事务，只做查询/写库
├── schemas/             # 序列化与分页载荷
├── services/            # 业务规则：一个方法 = 一个事务
└── api/
    ├── deps.py          # 鉴权、权限校验、会话依赖（含开放平台的 open_ctx）
    ├── envelope.py      # {code,message,data,traceId} 统一信封
    ├── crud_router.py   # 基础资料通用 CRUD 工厂
    └── v1/              # 44 个路由模块
```

**分层约定**

- `api` 只做「取参 → 权限校验 → 调 service → 提交事务」，不放业务判断。
- `services` 承载全部业务规则，方法级事务由 `@transactional` 保证，内部不手写 `commit()`。
- `repositories` 只处理 SQL 与实体，永不开事务。
- 跨层唯一通道是 `services`；`api` 不直接触碰 `repositories`。

## 快速开始

```bash
pip install -e .            # 或按 pyproject 安装依赖

# 开发库用 SQLite 即可（生产用 MySQL 8：mysql+asyncmy://...）
export APP_DATABASE_URL="sqlite+aiosqlite:///./dev.db"

python -m app.cli init-db --drop     # 建表
python -m app.cli seed --demo        # 基础数据 + 演示工单
uvicorn app.main:app --reload --port 8000
```

- 接口文档：<http://127.0.0.1:8000/docs>
- 健康检查：`GET /health`、`GET /api/v1/open/health`

### 内置账号（`seed` 写入，租户 `F001`）

| 账号 | 口令 | 角色 |
| --- | --- | --- |
| `admin` | `Admin@123` | 厂长/管理员（全部权限） |
| `planner` | `Aa123456` | 生产主管 |
| `worker` | `Aa123456` | 车间工人 |
| `keeper` | `Aa123456` | 仓库管理员 |
| `qc` | `Aa123456` | 质检员 |
| `finance` | `Aa123456` | 财务 |

> **口令对不上 / 被锁**：`seed` 的 `ensure_user` 只在新建账号时写口令，老库里已有的
> 账号不会被改写（典型现象：`worker` 实际是 `Admin@123`，而文档写 `Aa123456`）。
> 用下面的工具对齐，不要删库重来：
>
> ```bash
> python -m tools.reset_password --dry-run        # 先看现状
> python -m tools.reset_password --demo           # 五个演示角色统一改回 Aa123456
> python -m tools.reset_password --account worker --unlock   # 只解锁（40105 连续失败 5 次锁 15 分钟）
> ```
>
> 重置会同时清零 `failed_count` / `locked_until`，并吊销该账号已签发的会话（旧 token 立即失效）。

## 数据库迁移

```bash
python -m alembic revision --autogenerate -m "描述"
python -m alembic upgrade head
python -m alembic downgrade -1
```

`alembic/env.py` 直接读取 `settings.database_url`，无需在 `alembic.ini` 里维护连接串。

> **所有迁移均为幂等**：项目运行时用 `create_all` 建表，存在「物理表已存在但
> `alembic_version` 落后」的库；因此 DDL 一律先探测表/列/索引再执行，重复运行
> 不会报错。当前 head 为 `c7a2e95f1b63`（第四批），空库 `upgrade head` 得到
> 178 张表，与 ORM 定义逐列逐索引一致。

## 测试

```bash
pytest -q
```

用例使用临时 SQLite 库并在会话开始时建表 + 播种，覆盖：
工单主链路、报工与审批、库存移动加权台账、权限与鉴权、统一响应契约。

当前基线：**8134 passed / 8 deselected**（约 94 s）。第四批新增 `test_62`~`test_66`
共 48 条（图纸 / 排产 / 安灯 / 售后与语音 / 开放平台与标签·扫码）。

## 需求交付批次

| 批次 | 范围 | 验收报告 |
|---|---|---|
| 第一批 | P0 闭环（工单、报工、库存、基础数据） | `docs/11_验收报告_第一批P0闭环.md` |
| 第二批 | 钱与料（应收应付、订单成本毛利、MRP） | `docs/12_验收报告_第二批.md` |
| 第三批 | 报价链 / 质检卡点 / 智能选批 / 工程变更 | `docs/13_验收报告_第三批.md` |
| 第四批 | 图纸 / 排产甘特 / 安灯 / 售后 / 语音报工 / 开放平台与标签·PDA | `docs/14_验收报告_第四批.md` |

## 统一响应

```json
{ "code": 0, "message": "ok", "data": {}, "traceId": "6f1c…" }
```

- 业务失败同样返回 4xx/5xx，`code` 为业务错误码（见 `app/core/errors.py`），
  `detail` 放入 `data`，字段校验失败放入 `errors[]`。
- 每个响应都带 `X-Trace-Id`、`X-Response-Time` 头，与日志中的 `traceId` 一致。
