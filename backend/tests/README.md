# 后端测试指南（`backend/tests`）

本目录是后端自动化测试的唯一入口。测试用 **session 级临时 SQLite**（`/tmp/blacklake-test-*/test.db`），
**同一轮里所有用例共享同一个库**，因此「自清理」不是风格问题，而是硬约束。

- 全量用例清单与分层说明见 [`../docs/09_测试方案与用例清单.md`](../docs/09_测试方案与用例清单.md)
- 补测台账、缺陷台账（D-xx）与未执行项见
  [`../docs/25_测试缺口与补测台账.md`](../docs/25_测试缺口与补测台账.md)
- 全量回归方案与报告见 `../docs/15_*.md`、`../docs/16_*.md`

---

## 1. 运行

```bash
cd backend

python3 -m pytest -q                  # 全量（addopts 默认排除 slow）
python3 -m pytest -m slow -q          # 性能与并发子集
python3 -m pytest -m contract -q      # 只跑契约层
python3 -m pytest tests/test_110_error_contract.py -q
python3 -m pytest tests/test_105_mobile_kiosk_behavior.py -q --runxfail   # 看 xfail 的真实失败原因
```

`pyproject.toml` 中 `[tool.pytest.ini_options]` 固定了 `testpaths=["tests"]` 与
`addopts="-m 'not slow'"`；不加 `-m slow` 时并发/性能用例会被 **deselect**（不是 pass）。

新增用例请沿用现有写法：**同步 `def test_*`** 内部 `async def _case()` + `run(_case())`
（环境未安装 `pytest-asyncio`）。

## 2. 公共设施

| 模块 | 用途 |
| --- | --- |
| `conftest.py` | 建库/迁移/种子（`seeded`、`second_tenant`）、`api_of()`、`make_client()`、`run()`、`ROLE_ACCOUNTS`、`STAFF_PASSWORD` |
| `support/api.py` | `Api` 客户端：`call/get/post/put/delete/ok/fail/fail_any/raw/with_token/with_device/headers`；`assert_envelope()` 校验 `{code,message,data,traceId}` 且 `traceId == X-Trace-Id` |
| `support/db.py` | `scalar()` / `rows()` / `fixture_write()`：直接读写测试库，用于构造夹具状态与跨表校验 |
| `support/open_platform.py` | 开放平台应用创建、token/HMAC 签发（避免各处复制密钥逻辑） |
| `factories.py` | `uniq()`、`make_client` 相关与常用单据构造 |

约定：

- `code // 100 == HTTP status`；业务明细在 `data.detail`（`error_detail()` 取）。
- `make_client()` 用 `httpx.ASGITransport(app=app)`，**不**设置 `raise_app_exceptions`。
  需要断言 500 信封时，就地建裸客户端：
  `httpx.ASGITransport(app=fastapi_app, raise_app_exceptions=False)`（见 `test_110`）。
- 分页 `pageSize` 硬上限 **200**；用户表是 `sys_user`；员工编码列 `employee_no`。

## 3. 自清理规则（重要）

用例按**文件名顺序**执行（`test_110_*` 早于 `test_28_*`），共享库里的残留会被后续用例看见。
必须满足：

1. 用例造的业务对象在结尾删掉（`DELETE` 掉自己建的单据/用户/角色/看板/字段定义）。
   推荐写成 `try/finally` 或显式 `_drop_xxx()` 助手，异常路径也清理。
2. 追加型审计表用**水位线**清理：开头读 `max(id)`，结尾 `DELETE ... WHERE id > 水位线`。
3. 临时的租户/账号按其 `uid` 级联清理；不要硬编码表名清单，用 `PRAGMA table_info` 发现外键列。
4. 定制资产会影响 `/api/v1/health` 的**定制健康度**，超过 60 分后 `POST /api/v1/packs/export`
   会被 `40014` 拒绝（`test_28` 依赖这一点）。新增看板、自定义字段、手工 DDL、付款方案等
   资产时，务必在用例内删除，否则会把 `test_28` 打红。
5. 已知缺陷用 `@pytest.mark.xfail(strict=True, reason="D-xx：…")` 钉住，**不修改产品代码**；
   必须用 `--runxfail` 确认失败原因与 reason 一致（否则 strict xfail 可能掩盖夹具错误）。

## 4. 标记（marker）

`smoke / contract / auth / permission / boundary / state / flow / invariant / idem / precision /
files / reports / gap / slow`。`slow` 用例默认不跑，包含并发与性能断言，需要显式 `-m slow`。

注意：全量 `-m 'not slow'` 与 `-m slow` 是**互斥**的两半，两者都绿才算完整执行。

## 5. 工具

```bash
python3 -m tools.cov_report        # 覆盖率 + 路由深覆盖 + 错误码可达性（红测时非零退出）
python3 -m tools.api_scan          # 遍历路由，报告 401/5xx/非信封响应
python3 -m tools.chain_gate        # 业务流程链路门
python3 -m tools.release_gate      # 一键跑全部门禁（G01~G08，含前端类型/构建/E2E）
```

`release_gate` 的结果只有 PASS / FAIL / **SKIP** 三种；SKIP 表示环境不具备（如无 Node），
**不计入通过**，会在结论行单独列出。产物 `backend/var/release-gate.json`。

产物写入 `backend/var/`，`docs/25` 记录了这些产物的口径与已知局限。

## 6. 前端 E2E

前端真实浏览器用例在 `web/e2e/`（Playwright），入口见 `web/README.md` 与 `docs/25`。
E2E 使用独立数据库 `/tmp/blacklake-e2e.db` 与独立端口（后端 8031 / Vite 5399），
**不触碰** `backend/dev.db`。
